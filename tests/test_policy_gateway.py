from __future__ import annotations

import unittest
from unittest.mock import patch

from agent_runtime import policy_gateway
from agent_runtime.policy_gateway import (
    POLICY_PACK_VERSION,
    PolicyContext,
    PolicyOutcome,
    ToolCall,
    argument_hash,
    evaluate_policy,
    hash_tool_argument,
    policy_pack_hash,
)
from agent_runtime.tools import Capability, SideEffect, ToolSpec
from config import APPROVAL_TTL_SECONDS


def _spec(name="read_file", *, capability=Capability.READ_LOCAL,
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


class PolicyGatewayTests(unittest.TestCase):
    def setUp(self):
        self.call = ToolCall(spec=_spec(), argument="path: a.py",
                             normalized_argument="path: a.py")

    def test_default_allow_is_deterministic(self):
        context = PolicyContext(session_id="s", turn_id="t")
        first = evaluate_policy(context, self.call)
        second = evaluate_policy(context, self.call)
        self.assertEqual(first.outcome, PolicyOutcome.ALLOW)
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(first.policy_hash, second.policy_hash)
        self.assertIn(POLICY_PACK_VERSION, context.policy_pack_version)

    def test_argument_hash_binds_normalized_arguments_and_tool(self):
        same = ToolCall(spec=self.call.spec, argument="raw",
                        normalized_argument="path: a.py")
        other = ToolCall(spec=self.call.spec, argument="path: b.py",
                         normalized_argument="path: b.py")
        other_tool = ToolCall(spec=_spec("grep"), argument="path: a.py",
                              normalized_argument="path: a.py")
        self.assertEqual(argument_hash(self.call), argument_hash(same))
        self.assertNotEqual(argument_hash(self.call), argument_hash(other))
        self.assertNotEqual(argument_hash(self.call), argument_hash(other_tool))
        self.assertNotEqual(evaluate_policy(PolicyContext(), self.call).decision_id,
                            evaluate_policy(PolicyContext(), other_tool).decision_id)

    def test_hard_policy_denials(self):
        cases = [
            (PolicyContext(tool_allowed=False), "tool_not_allowlisted"),
            (PolicyContext(web_allowed=False), "web_disabled"),
            (PolicyContext(lease_allowed=False, lease_reason="expired"), "lease_blocked"),
            (PolicyContext(stage_allowed=False), "project_stage_blocked"),
            (PolicyContext(budget_ok=False), "budget_exhausted"),
            (PolicyContext(deadline_ok=False), "deadline_exceeded"),
        ]
        web_call = ToolCall(spec=_spec("web_search", capability=Capability.NETWORK,
                                       group="web"), argument="q")
        for context, reason in cases:
            with self.subTest(reason=reason):
                call = web_call if reason == "web_disabled" else self.call
                decision = evaluate_policy(context, call)
                self.assertEqual(decision.outcome, PolicyOutcome.DENY)
                self.assertEqual(decision.reason_code, reason)
                self.assertFalse(decision.allowed)

    def test_delegated_write_requires_approval(self):
        call = ToolCall(
            spec=_spec("apply_edit", capability=Capability.WRITE_LOCAL,
                       side_effect=SideEffect.MUTATING),
            argument="path: a.py\nold: x\nnew: y",
        )
        decision = evaluate_policy(PolicyContext(depth=1, write_intent="denied"), call)
        self.assertEqual(decision.outcome, PolicyOutcome.NEEDS_APPROVAL)
        self.assertTrue(decision.needs_approval)
        self.assertEqual(decision.approval_action, "apply_edit")
        self.assertEqual(decision.approval_ttl_seconds, APPROVAL_TTL_SECONDS)

    def test_top_level_write_default_remains_allowed(self):
        call = ToolCall(
            spec=_spec("apply_edit", capability=Capability.WRITE_LOCAL,
                       side_effect=SideEffect.MUTATING),
            argument="path: a.py\nold: x\nnew: y",
        )
        decision = evaluate_policy(PolicyContext(depth=0, write_intent="granted"), call)
        self.assertEqual(decision.outcome, PolicyOutcome.ALLOW)

    def test_shared_argument_hash_is_used_by_gateway(self):
        self.assertEqual(argument_hash(self.call),
                         hash_tool_argument("read_file", "path: a.py"))
        self.assertEqual(evaluate_policy(PolicyContext(), self.call).args_hash,
                         hash_tool_argument("read_file", "path: a.py"))

    def test_policy_hash_identifies_pack_not_the_matched_rule(self):
        allowed = evaluate_policy(PolicyContext(), self.call)
        denied = evaluate_policy(PolicyContext(tool_allowed=False), self.call)
        self.assertEqual(allowed.policy_hash, denied.policy_hash)
        self.assertEqual(allowed.policy_hash, policy_pack_hash())
        self.assertNotEqual(allowed.policy_hash,
                            policy_pack_hash("harness-policy-test"))
        with patch.object(policy_gateway, "CAPABILITY_LEASE_RENEW_MARGIN_S", 301):
            self.assertNotEqual(allowed.policy_hash, policy_pack_hash())


if __name__ == "__main__":
    unittest.main()
