from __future__ import annotations

import unittest

from agent import Agent, _ptc_build_server, _ptc_build_write_executor
from agent_eval import score_record
from agent_runtime.policy_gateway import (
    PolicyContext,
    PolicyOutcome,
    ToolCall,
    evaluate_policy,
)
from agent_runtime.run_budget import RunBudget
from agent_runtime.tools import Capability, SideEffect, ToolSpec


class _LLM:
    provider = "mock"
    model = "mock"

    def __init__(self, reply="Final Answer: ok"):
        self.reply = reply
        self.last_usage = {}
        self.last_tool_calls = []

    def chat(self, messages, stream=True, **kwargs):
        if stream:
            return iter(self.reply)
        return self.reply

    def count_tokens(self, text):
        return max(1, len(str(text)) // 3)


def _spec(name, capability=Capability.READ_LOCAL,
          side_effect=SideEffect.PURE, group="code") -> ToolSpec:
    return ToolSpec(
        name=name,
        description=name,
        func=lambda _arg: "ok",
        capability=capability,
        side_effect=side_effect,
        parallel_safe=side_effect is SideEffect.PURE,
        group=group,
    )


class AgentPolicyContractTests(unittest.TestCase):
    def test_top_level_write_and_child_approval_keep_legacy_semantics(self):
        top = Agent(llm=_LLM(), tool_registry={
            "apply_edit": {"description": "write", "func": lambda _arg: "ok"},
        })
        top.question = "修改文件"
        self.assertTrue(top._policy_decide("apply_edit", "x").allowed)

        child = Agent(llm=_LLM(), tool_registry={
            "apply_edit": {"description": "write", "func": lambda _arg: "ok"},
        }, depth=1, tool_allowlist=["apply_edit"])
        child.question = "coder"
        decision = child._policy_decide("apply_edit", "x", channel="batch")
        self.assertEqual(decision.outcome, PolicyOutcome.NEEDS_APPROVAL)
        child.capability_lease = {
            "id": "lease-test",
            "capabilities": ["write_local", "read_local", "read_external"],
            "status": "active", "expires_at_epoch": 9e9, "source": "test",
        }
        self.assertTrue(child._policy_decide("apply_edit", "x", channel="ptc").allowed)
        approval = child._write_approval_event("apply_edit")
        self.assertEqual(approval["type"], "needs_confirmation")
        self.assertEqual(approval["ask"]["kind"], "permission")
        self.assertTrue(approval["ask"]["options"])

    def test_out_of_band_confirm_does_not_require_turn_question(self):
        agent = Agent(llm=_LLM(), tool_registry={})
        agent.tools = {"apply_edit": {"func": lambda _arg: "ok"}}
        decision = agent._policy_decide("apply_edit", "path: a.py\nnew_text: x",
                                        channel="ptc_confirm")
        self.assertTrue(decision.allowed)

    def test_web_allowlist_and_lease_denials_match_legacy(self):
        agent = Agent(llm=_LLM(), tool_registry={
            "web_search": {"description": "web", "func": lambda _arg: "ok"},
        })
        agent.question = "query"
        self.assertEqual(agent._policy_decide("web_search", "q").reason_code, "web_disabled")
        agent.web_enabled = True
        agent.tool_allowlist = ["read_file"]
        self.assertEqual(agent._policy_decide("web_search", "q").reason_code,
                         "tool_not_allowlisted")
        agent.tool_allowlist = None
        agent.capability_lease = {
            "status": "active",
            "capabilities": ["read_local"],
            "expires_at_epoch": 9e9,
        }
        self.assertEqual(agent._policy_decide("web_search", "q").reason_code,
                         "lease_blocked")

    def test_batch_policy_denial_prevents_side_effect(self):
        called = []
        agent = Agent(llm=_LLM(), tool_registry={
            "read_file": {"description": "read", "func": lambda arg: called.append(arg) or "ok"},
        }, run_budget=RunBudget(1))
        agent.run_budget.exhausted = True
        result = agent._run_batch([("read_file", "a.py")], None)[0]
        self.assertFalse(result[3])
        self.assertEqual(result[5], "policy_denied")
        self.assertEqual(called, [])

    def test_ptc_policy_denial_prevents_execute(self):
        called = []
        spec = _spec("read_file")
        denied = evaluate_policy(PolicyContext(tool_allowed=False),
                                 ToolCall(spec=spec, argument="a.py"))
        server = _ptc_build_server(
            tool_lookup=lambda _name: {"func": lambda arg: called.append(arg) or "ok"},
            spec_lookup=lambda _name: spec,
            execute_tool_fn=lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("must not execute")),
            is_failure=lambda _obs: False,
            evidence_fn=lambda *_args: None,
            turn=None,
            side_effect_default=SideEffect.PURE,
            policy_fn=lambda _name, _arg: denied,
        )
        ok, text = server("read_file", "a.py")
        self.assertFalse(ok)
        self.assertIn("策略拦截", text)
        self.assertEqual(called, [])

    def test_ptc_exception_marks_claimed_side_effect_uncertain(self):
        finishes = []
        spec = _spec("apply_edit", capability=Capability.WRITE_LOCAL,
                     side_effect=SideEffect.MUTATING)

        def execute(*_args, **_kwargs):
            raise RuntimeError("boom")

        def finish(name, arg, **kwargs):
            finishes.append((name, arg, kwargs))

        common = {
            "tool_lookup": lambda _name: {"func": lambda _arg: "ok"},
            "spec_lookup": lambda _name: spec,
            "execute_tool_fn": execute,
            "is_failure": lambda _obs: False,
            "dispatch_fn": lambda *_args, **_kwargs: "claim-1",
            "finish_fn": finish,
            "side_effect_default": SideEffect.PURE,
        }
        server = _ptc_build_server(evidence_fn=lambda *_args: None, turn=None, **common)
        self.assertFalse(server("apply_edit", "x")[0])
        executor = _ptc_build_write_executor(**common)
        self.assertFalse(executor("apply_edit", "x")[0])
        self.assertEqual([item[2]["error_kind"] for item in finishes],
                         ["idempotency_in_doubt", "idempotency_in_doubt"])

    def test_chat_sse_event_contract_has_no_policy_only_frame(self):
        events = list(Agent(llm=_LLM()).run("contract", stream=True))
        allowed = {
            "thought", "token", "action", "observation", "reflection", "final", "error",
            "needs_confirmation", "status", "usage", "artifact", "workflow",
        }
        unknown = sorted({str(event.get("type")) for event in events} - allowed)
        self.assertEqual(unknown, [])


class EvalContractTests(unittest.TestCase):
    def test_passed_and_score_remain_independent(self):
        record = {
            "id": "Q",
            "final": "player.gd:12",
            "actions": ["search_code(query: player)"],
            "expect": {
                "must_include": ["player.gd:12", "missing"],
                "must_call": ["search_code"],
            },
        }
        result = score_record(record)
        self.assertTrue(result["scored"])
        self.assertFalse(result["passed"])
        self.assertAlmostEqual(result["score"], 2 / 3)

    def test_unscored_is_not_passed(self):
        result = score_record({"id": "Q", "final": "answer", "actions": []})
        self.assertFalse(result["scored"])
        self.assertFalse(result["passed"])
        self.assertEqual(result["score"], 0.0)


if __name__ == "__main__":
    unittest.main()
