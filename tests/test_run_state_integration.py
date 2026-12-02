from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent as agent_mod
import sessions
import tools as tools_mod
from agent_runtime import tools as runtime_tools
from agent_runtime.run_store import RunConflict, RunStore


class _FinalLLM:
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


class _ToolThenFinalLLM(_FinalLLM):
    def __init__(self, tool="read_file", argument="path: a.py"):
        super().__init__()
        self.calls = 0
        self.tool = tool
        self.argument = argument

    def chat(self, messages, stream=True, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return iter(f"Action: {self.tool}\nAction Input: {self.argument}")
        return iter("Final Answer: tool complete")


class _SequenceLLM(_FinalLLM):
    def __init__(self, replies):
        super().__init__()
        self.replies = replies
        self.calls = 0

    def chat(self, messages, stream=True, **kwargs):
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return iter(reply)


class RunStateIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dm_run_int_")
        self.store = RunStore(Path(self.tmp.name) / "runs.sqlite3")
        tools_mod.clear_bridge_writes()

    def tearDown(self):
        tools_mod.clear_bridge_writes()
        self.tmp.cleanup()

    def _agent(self, llm, registry=None):
        return agent_mod.Agent(
            llm=llm, session_id="session-1", project_id="project-1",
            tool_registry=registry or {},
        )

    def _write_auth(self, agent, **overrides):
        auth = {
            "auth_depth": agent.depth,
            "auth_lease": dict(agent.capability_lease or {}),
            "auth_allowlist": (None if agent.tool_allowlist is None
                               else list(agent.tool_allowlist)),
            "auth_tools": {
                name: entry.func for name, entry in agent.tools.items()
                if callable(entry.func)
            },
            "auth_specs": dict(agent.tools),
            "dispatch_generation": 0,
        }
        auth.update(overrides)
        return auth

    def test_session_reload_preserves_run_id_on_next_save(self):
        with patch.object(sessions, "SESSIONS_DIR", str(Path(self.tmp.name) / "sessions")):
            sessions.save("session-1", [{"user": "old", "assistant": "answer",
                                         "run_id": "run-old"}])
            agent = self._agent(_FinalLLM())
            self.assertEqual(agent.history[0]["run_id"], "run-old")
            sessions.save("session-1", agent.history + [{"user": "new", "assistant": "next"}])
            turns = sessions.history("session-1")
        self.assertEqual(turns[0]["run_id"], "run-old")

    def test_successful_run_reaches_succeeded_with_event_cursor(self):
        agent = self._agent(_FinalLLM())
        with patch.object(agent_mod, "RunStore", lambda: self.store):
            events = list(agent.run("hello", stream=True))
        self.assertTrue(any(event.get("type") == "final" for event in events))
        run_id = agent.history[-1]["run_id"]
        run = self.store.get_run(run_id)
        self.assertEqual(run["status"], "succeeded")
        types = [event["type"] for event in self.store.list_events(run_id)]
        self.assertIn("run.created", types)
        self.assertIn("run.started", types)
        self.assertIn("llm.started", types)
        self.assertIn("checkpoint.saved", types)
        self.assertIn("llm.completed", types)
        self.assertIn("turn.finalized", types)
        self.assertEqual(self.store.list_events(run_id, after=run["last_event_seq"]), [])

    def test_tool_lifecycle_is_recorded_without_raw_arguments(self):
        registry = {"read_file": {"description": "read", "func": lambda _arg: "file body"}}
        agent = self._agent(_ToolThenFinalLLM(), registry)
        with patch.object(agent_mod, "RunStore", lambda: self.store):
            list(agent.run("read a", stream=True))
        run_id = agent.history[-1]["run_id"]
        events = self.store.list_events(run_id)
        types = [event["type"] for event in events]
        for expected in ("tool.proposed", "policy.decided", "tool.claimed",
                         "tool.started", "tool.completed"):
            self.assertIn(expected, types)
        self.assertNotIn("file body", str(events))
        self.assertNotIn("path: a.py", str(events))

    def test_shell_open_run_refuses_succeeded_resume(self):
        run_id = "run-done"
        self.store.create_run(run_id=run_id, request_id="turn-done",
                              project_id="project-1", session_id="session-1")
        self.store.append_event(run_id, "turn.finalized", {"outcome": "completed"})
        agent = self._agent(_FinalLLM())
        shell = SimpleNamespace(journal_state={"run_id": run_id},
                                turn=SimpleNamespace(turn_id="turn-new"),
                                checkpoint_id="cp-done", question="again")
        with patch.object(agent_mod, "RunStore", lambda: self.store), self.assertRaises(RunConflict):
            agent._shell_open_run(shell)

    def test_mutating_tool_executes_once_with_new_claim(self):
        called = []
        registry = {"apply_edit": {"description": "write",
                                   "func": lambda arg: called.append(arg) or "ok"}}
        agent = self._agent(_ToolThenFinalLLM("apply_edit", "path: a.py\nnew_text: x"), registry)
        with patch.object(agent_mod, "RunStore", lambda: self.store):
            list(agent.run("write a", stream=True))
        self.assertEqual(called, ["path: a.py\nnew_text: x"])
        run_id = agent.history[-1]["run_id"]
        self.assertEqual(self.store.get_run(run_id)["status"], "failed")
        event_types = [event["type"] for event in self.store.list_events(run_id)]
        self.assertIn("tool.claimed", event_types)
        self.assertIn("tool.completed", event_types)

    def test_existing_running_or_completed_claim_never_executes_twice(self):
        agent = self._agent(_FinalLLM())
        run_id = "run-claim"
        self.store.create_run(run_id=run_id, request_id="turn-claim",
                              project_id="project-1", session_id="session-1")
        agent._active_run_store = self.store
        agent._active_run_id = run_id
        spec = agent_mod.coerce_tool_spec("apply_edit", {
            "description": "write", "func": lambda _arg: "ok"})
        claim_key = agent._run_tool_claimed("apply_edit", "x", side_effect=spec.side_effect,
                                            channel="sequential", spec=spec)
        with self.assertRaises(RunConflict):
            agent._run_tool_claimed("apply_edit", "x", side_effect=spec.side_effect,
                                    channel="ptc", spec=spec)
        agent._run_tool_finished("apply_edit", "x", claim_key=claim_key, ok=True,
                                 channel="sequential")
        with self.assertRaises(RunConflict):
            agent._run_tool_claimed("apply_edit", "x", side_effect=spec.side_effect,
                                    channel="sequential", spec=spec)

    def test_capability_only_mutation_still_claims_dispatch(self):
        agent = self._agent(_FinalLLM())
        run_id = "run-capability"
        self.store.create_run(run_id=run_id, request_id="turn-capability",
                              project_id="project-1", session_id="session-1")
        agent._active_run_store = self.store
        agent._active_run_id = run_id
        spec = agent_mod.coerce_tool_spec("custom_write", {
            "description": "write", "capability": "write_local",
            "side_effect": "pure", "func": lambda _arg: "ok"})
        claim_key = agent._run_tool_claimed("custom_write", "x", side_effect=spec.side_effect,
                                            channel="sequential", spec=spec)
        self.assertTrue(claim_key)

    def test_ambiguous_tool_result_marks_external_claim_unknown(self):
        agent = self._agent(_FinalLLM())
        run_id = "run-ambiguous"
        self.store.create_run(run_id=run_id, request_id="turn-ambiguous",
                              project_id="project-1", session_id="session-1")
        claim = self.store.claim_dispatch(run_id, node_id="turn-ambiguous",
                                          tool="apply_edit", argument_hash="abc")
        agent._active_run_store = self.store
        agent._active_run_id = run_id
        agent._run_tool_finished(
            "apply_edit", "path: a.py", claim_key=claim["claim_key"], ok=False,
            error_kind="idempotency_in_doubt", channel="sequential",
        )
        self.assertEqual(self.store.get_run(run_id)["status"], "unknown")
        with self.assertRaises(RunConflict):
            self.store.complete_dispatch(run_id, claim["claim_key"], ok=True)

    def test_resumed_active_turn_is_not_finalized_by_old_pending(self):
        agent = self._agent(_FinalLLM(), {
            "apply_edit": {"description": "write", "func": lambda _arg: "ok"}})
        run_id = "run-resumed"
        self.store.create_run(run_id=run_id, request_id="turn-1",
                              project_id="project-1", session_id="session-1")
        self.store.append_event(run_id, "turn.started", {"turn_id": "turn-1"})
        self.store.append_event(run_id, "turn.finalized", {"turn_id": "turn-1",
                                                           "outcome": "waiting_approval"})
        self.store.append_event(run_id, "run.resume_requested")
        self.store.append_event(run_id, "run.started", {"resumed": True})
        self.store.append_event(run_id, "turn.started", {"turn_id": "turn-2"})
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", "path: old.py\nnew_text: x", 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-1", project_id="project-1",
            code_root=self.tmp.name, memory_scope=agent.memory_scope, memory_agent=agent.agent_id,
            read_store=agent._read_store, memory_user_text="test",
            **self._write_auth(agent))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = agent.ptc_bridge_write_confirm(pid, "session-1")
        self.assertTrue(ok, message)
        self.assertEqual(self.store.turn_generation(run_id)[0], "turn-2")
        self.assertEqual(self.store.get_run(run_id)["status"], "running")

        self.store.append_event(run_id, "turn.finalized", {"turn_id": "turn-2",
                                                           "outcome": "waiting_approval"})
        second, _ = tools_mod.stage_bridge_write(
            "apply_edit", "path: new.py\nnew_text: x", 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-2", project_id="project-1",
            code_root=self.tmp.name, memory_scope=agent.memory_scope, memory_agent=agent.agent_id,
            read_store=agent._read_store, memory_user_text="test",
            **self._write_auth(agent))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = agent.ptc_bridge_write_confirm(second, "session-1")
        self.assertTrue(ok, message)
        self.assertEqual(self.store.get_run(run_id)["status"], "succeeded")
        self.assertTrue(any(event["event_id"] == f"{run_id}:turn-2:bridge-final"
                            for event in self.store.list_events(run_id)))

    def test_edit_confirm_mode_rejects_bridge_confirmation(self):
        called = []
        agent = self._agent(_FinalLLM(), {
            "apply_edit": {"description": "write", "func": lambda _arg: called.append(1) or "ok"}})
        run_id = "run-edit-confirm"
        self.store.create_run(run_id=run_id, request_id="turn-edit",
                              project_id="project-1", session_id="session-1")
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", "path: a.py\nnew_text: x", 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-edit", project_id="project-1",
            code_root=self.tmp.name, memory_scope=agent.memory_scope, memory_agent=agent.agent_id,
            read_store=agent._read_store, memory_user_text="test",
            **self._write_auth(agent))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_edit_confirm_on", return_value=True):
            ok, message = agent.ptc_bridge_write_confirm(pid, "session-1")
        self.assertFalse(ok)
        self.assertIn("EDIT_CONFIRM", message)
        self.assertEqual(called, [])
        self.assertIsNotNone(tools_mod.bridge_write_context(pid, "session-1", "project-1"))

    def test_confirm_restores_frozen_execution_scope(self):
        seen = {}

        def write(_arg):
            seen["root"] = tools_mod._get_code_root()
            seen["stage"] = tools_mod.stage_execution_active()
            seen["origin"] = runtime_tools.stage_origin_root()
            seen["memory"] = agent_mod._memory.current_scope()[0]
            seen["memory_user"] = agent_mod._memory.current_scope()[1]
            seen["agent"] = agent_mod._memory.current_agent()
            seen["read_store"] = tools_mod._read_store() is agent._read_store
            seen["journal_turn"] = agent_mod._write_journal.current_turn()
            return "ok"

        agent = self._agent(_FinalLLM(), {
            "apply_edit": {"description": "write", "func": write}})
        run_id = "run-scoped"
        self.store.create_run(run_id=run_id, request_id="turn-scoped",
                              project_id="project-1", session_id="session-1")
        frozen_root = str(Path(self.tmp.name) / "frozen")
        Path(frozen_root).mkdir()
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", "path: a.py\nnew_text: x", 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-scoped", project_id="project-1",
            code_root=frozen_root, stage_active=True, stage_origin=self.tmp.name,
            memory_scope="frozen-scope", memory_agent="child-agent",
            read_store=agent._read_store, memory_user_text="frozen-user-text",
            **self._write_auth(agent))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = agent.ptc_bridge_write_confirm(pid, "session-1")
        self.assertTrue(ok, message)
        self.assertEqual(seen["root"], frozen_root)
        self.assertTrue(seen["stage"])
        self.assertEqual(seen["origin"], self.tmp.name)
        self.assertEqual(seen["memory"], "frozen-scope")
        self.assertEqual(seen["memory_user"], "frozen-user-text")
        self.assertEqual(seen["agent"], "child-agent")
        self.assertTrue(seen["read_store"])
        self.assertEqual(seen["journal_turn"], "turn-scoped")

    def test_confirm_uses_frozen_source_authorization_not_current_agent(self):
        source_calls = []
        current_calls = []
        source = agent_mod.Agent(
            llm=None, session_id="session-1", project_id="project-1", depth=1,
            tool_allowlist=["apply_edit"],
            tool_registry={"apply_edit": {
                "description": "source write",
                "func": lambda arg: source_calls.append(arg) or "source",
            }},
        )
        source.capability_lease = {
            "id": "source-read-only", "capabilities": ["read_local"],
            "status": "active", "expires_at_epoch": 9e9,
        }
        current = self._agent(_FinalLLM(), {
            "apply_edit": {
                "description": "current write",
                "func": lambda arg: current_calls.append(arg) or "current",
            },
        })
        current.capability_lease = {
            "id": "current-broad", "capabilities": ["write_local", "read_local"],
            "status": "active", "expires_at_epoch": 9e9,
        }
        run_id = "run-frozen-auth"
        self.store.create_run(run_id=run_id, request_id="turn-frozen-auth",
                              project_id="project-1", session_id="session-1")
        arg = "path: frozen-auth.py\nnew_text: x"
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", arg, 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-frozen-auth", project_id="project-1",
            code_root=self.tmp.name, memory_scope=source.memory_scope,
            memory_agent=source.agent_id, read_store=source._read_store,
            memory_user_text="test", **self._write_auth(source))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = current.ptc_bridge_write_confirm(pid, "session-1")
        self.assertFalse(ok, message)
        self.assertIn("策略拦截", message)
        self.assertEqual(source_calls, [])
        self.assertEqual(current_calls, [])

    def test_ptc_confirm_rejects_delegated_mutation_without_source_lease(self):
        source_calls = []
        current_calls = []
        source = agent_mod.Agent(
            llm=None, session_id="session-1", project_id="project-1", depth=1,
            tool_allowlist=["dev_plan"],
            tool_registry={"dev_plan": {
                "description": "source plan mutation",
                "capability": "admin", "side_effect": "mutating",
                "func": lambda arg: source_calls.append(arg) or "source",
            }},
        )
        current = self._agent(_FinalLLM(), {
            "dev_plan": {
                "description": "current plan mutation",
                "capability": "admin", "side_effect": "mutating",
                "func": lambda arg: current_calls.append(arg) or "current",
            },
        })
        current.capability_lease = {
            "id": "current-broad", "capabilities": ["admin"],
            "status": "active", "expires_at_epoch": 9e9,
        }
        run_id = "run-ptc-no-lease"
        self.store.create_run(run_id=run_id, request_id="turn-ptc-no-lease",
                              project_id="project-1", session_id="session-1")
        arg = "action: status"
        pid, _ = tools_mod.stage_bridge_write(
            "dev_plan", arg, 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-ptc-no-lease", project_id="project-1",
            code_root=self.tmp.name, memory_scope=source.memory_scope,
            memory_agent=source.agent_id, read_store=source._read_store,
            memory_user_text="test", **self._write_auth(source))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = current.ptc_bridge_write_confirm(pid, "session-1")
        self.assertFalse(ok, message)
        self.assertIn("策略拦截", message)
        self.assertEqual(source_calls, [])
        self.assertEqual(current_calls, [])

    def test_ptc_confirm_uses_frozen_source_tool_spec_for_policy(self):
        source_calls = []
        current_calls = []
        source = agent_mod.Agent(
            llm=None, session_id="session-1", project_id="project-1", depth=1,
            tool_allowlist=["dev_plan"],
            tool_registry={"dev_plan": {
                "description": "source admin mutation",
                "capability": "admin", "side_effect": "mutating",
                "func": lambda arg: source_calls.append(arg) or "source",
            }},
        )
        source.capability_lease = {
            "id": "source-write-only", "capabilities": ["write_local"],
            "status": "active", "expires_at_epoch": 9e9,
        }
        current = self._agent(_FinalLLM(), {
            "dev_plan": {
                "description": "current write mutation",
                "capability": "write_local", "side_effect": "mutating",
                "func": lambda arg: current_calls.append(arg) or "current",
            },
        })
        current.capability_lease = {
            "id": "current-write-only", "capabilities": ["write_local"],
            "status": "active", "expires_at_epoch": 9e9,
        }
        run_id = "run-ptc-spec-drift"
        self.store.create_run(run_id=run_id, request_id="turn-ptc-spec-drift",
                              project_id="project-1", session_id="session-1")
        arg = "action: status"
        pid, _ = tools_mod.stage_bridge_write(
            "dev_plan", arg, 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-ptc-spec-drift", project_id="project-1",
            code_root=self.tmp.name, memory_scope=source.memory_scope,
            memory_agent=source.agent_id, read_store=source._read_store,
            memory_user_text="test", **self._write_auth(source))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = current.ptc_bridge_write_confirm(pid, "session-1")
        self.assertFalse(ok, message)
        self.assertIn("策略拦截", message)
        self.assertEqual(source_calls, [])
        self.assertEqual(current_calls, [])

    def test_confirm_executes_frozen_source_tool_not_current_registry(self):
        source_calls = []
        current_calls = []
        source = self._agent(_FinalLLM(), {
            "apply_edit": {
                "description": "source write",
                "func": lambda arg: source_calls.append(arg) or "source",
            },
        })
        current = self._agent(_FinalLLM(), {
            "apply_edit": {
                "description": "current write",
                "func": lambda arg: current_calls.append(arg) or "current",
            },
        })
        run_id = "run-frozen-tool"
        self.store.create_run(run_id=run_id, request_id="turn-frozen-tool",
                              project_id="project-1", session_id="session-1")
        arg = "path: frozen-tool.py\nnew_text: x"
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", arg, 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-frozen-tool", project_id="project-1",
            code_root=self.tmp.name, memory_scope=source.memory_scope,
            memory_agent=source.agent_id, read_store=source._read_store,
            memory_user_text="test", **self._write_auth(source))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = current.ptc_bridge_write_confirm(pid, "session-1")
        self.assertTrue(ok, message)
        self.assertEqual(source_calls, [arg])
        self.assertEqual(current_calls, [])

    def test_delegated_mutating_tools_require_parent_capability_lease(self):
        cases = (
            ("python_exec", "exec", "print(1)"),
            ("run_command", "exec", "echo ok"),
            ("dev_commit", "admin", "message: test"),
            ("dev_plan", "admin", "action: status"),
        )
        for action, capability, argument in cases:
            for lease_case in ("missing", "wrong-capability"):
                with self.subTest(action=action, lease=lease_case):
                    calls = []
                    child = agent_mod.Agent(
                        llm=_SequenceLLM([
                            f"Action: {action}\nAction Input: {argument}",
                            "Final Answer: done",
                        ]),
                        session_id="session-1", project_id="project-1", depth=1,
                        tool_allowlist=[action],
                        tool_registry={action: {
                            "description": "delegated mutation",
                            "capability": capability,
                            "side_effect": "mutating",
                            "func": lambda arg: calls.append(arg) or "ok",
                        }},
                    )
                    if lease_case == "wrong-capability":
                        child.capability_lease = {
                            "id": "write-only", "capabilities": ["write_local"],
                            "status": "active", "expires_at_epoch": 9e9,
                        }
                    with patch.object(agent_mod, "RunStore", lambda: self.store):
                        events = list(child.run("run delegated action", stream=True))
                    self.assertEqual(calls, [])
                    approvals = [event for event in events
                                 if event.get("type") == "needs_confirmation"]
                    self.assertEqual([event.get("action") for event in approvals], [action])

    def test_same_test_command_can_run_again_after_a_write(self):
        command_calls = []
        registry = {
            "run_command": {
                "description": "run tests",
                "capability": "exec",
                "side_effect": "mutating",
                "func": lambda arg: command_calls.append(arg) or "ok",
            },
            "apply_edit": {
                "description": "write file",
                "capability": "write_local",
                "side_effect": "mutating",
                "func": lambda _arg: "ok",
            },
        }
        command = "echo ok"
        edit = "path: a.py\nnew_text: x"
        agent = self._agent(_SequenceLLM([
            f"Action: run_command\nAction Input: {command}",
            f"Action: apply_edit\nAction Input: {edit}",
            f"Action: run_command\nAction Input: {command}",
            "Final Answer: done",
        ]), registry)
        with patch.object(agent_mod, "RunStore", lambda: self.store):
            list(agent.run("change and retest", stream=True))
        self.assertEqual(command_calls, [command, command])
        run_id = agent.history[-1]["run_id"]
        groups = [event["payload"]["attempt_group"]
                  for event in self.store.list_events(run_id)
                  if event["type"] == "tool.claimed"
                  and event["payload"].get("tool") == "run_command"]
        self.assertEqual(groups, ["0", "1"])

    def test_verbatim_success_is_recorded_as_succeeded(self):
        agent = self._agent(_ToolThenFinalLLM("calculate", "1+1"), {
            "calculate": {"description": "calculate", "func": lambda _arg: "2",
                          "verbatim": True},
        })
        with patch.object(agent_mod, "RunStore", lambda: self.store):
            events = list(agent.run("calculate", stream=True))
        self.assertTrue(any(event.get("type") == "final" for event in events))
        run_id = agent.history[-1]["run_id"]
        self.assertEqual(self.store.get_run(run_id)["status"], "succeeded")

    def test_run_waits_for_all_pending_writes_before_finalizing(self):
        agent = self._agent(_FinalLLM(), {
            "apply_edit": {"description": "write", "func": lambda _arg: "ok"}})
        run_id = "run-multi-pending"
        self.store.create_run(run_id=run_id, request_id="turn-ptc",
                              project_id="project-1", session_id="session-1")
        self.store.append_event(run_id, "turn.started", {"turn_id": "turn-ptc"})
        self.store.append_event(run_id, "turn.finalized", {"outcome": "waiting_approval",
                                                           "turn_id": "turn-ptc"})
        pids = []
        for index in range(2):
            pid, _ = tools_mod.stage_bridge_write(
                "apply_edit", f"path: a{index}.py\nnew_text: x", 1, "test",
                session_id="session-1", run_id=run_id, turn_id="turn-ptc",
                project_id="project-1", code_root=self.tmp.name,
                memory_scope=agent.memory_scope, memory_agent=agent.agent_id,
                read_store=agent._read_store, memory_user_text="test",
            **self._write_auth(agent))
            pids.append(pid)
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            first_ok, first_message = agent.ptc_bridge_write_confirm(pids[0], "session-1")
            self.assertTrue(first_ok, first_message)
            self.assertEqual(self.store.get_run(run_id)["status"], "running")
            second_ok, second_message = agent.ptc_bridge_write_confirm(pids[1], "session-1")
            self.assertTrue(second_ok, second_message)
        self.assertEqual(self.store.get_run(run_id)["status"], "succeeded")

    def test_out_of_band_confirm_finalizes_waiting_run(self):
        agent = self._agent(_FinalLLM(), {
            "apply_edit": {"description": "write", "func": lambda _arg: "ok"}})
        run_id = "run-ptc-waiting"
        self.store.create_run(run_id=run_id, request_id="turn-ptc",
                              project_id="project-1", session_id="session-1")
        self.store.append_event(run_id, "turn.started", {"turn_id": "turn-ptc"})
        self.store.append_event(run_id, "turn.finalized", {"outcome": "waiting_approval",
                                                           "turn_id": "turn-ptc"})
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", "path: a.py\nnew_text: x", 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-ptc", project_id="project-1",
            code_root=self.tmp.name, memory_scope=agent.memory_scope, memory_agent=agent.agent_id,
            read_store=agent._read_store, memory_user_text="test",
            **self._write_auth(agent))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, message = agent.ptc_bridge_write_confirm(pid, "session-1")
        self.assertTrue(ok, message)
        self.assertEqual(self.store.get_run(run_id)["status"], "succeeded")

    def test_out_of_band_confirm_uses_source_run_after_turn_cleared(self):
        called = []
        agent = self._agent(_FinalLLM(), {
            "apply_edit": {"description": "write", "func": lambda _arg: called.append(1) or
                           (_ for _ in ()).throw(RuntimeError("boom"))}})
        run_id = "run-ptc-confirm"
        self.store.create_run(run_id=run_id, request_id="turn-ptc",
                              project_id="project-1", session_id="session-1")
        self.store.append_event(run_id, "llm.failed", {"error": "verification_incomplete"})
        pid, _ = tools_mod.stage_bridge_write(
            "apply_edit", "path: a.py\nnew_text: x", 1, "test", session_id="session-1",
            run_id=run_id, turn_id="turn-ptc", project_id="project-1",
            code_root=self.tmp.name, memory_scope=agent.memory_scope, memory_agent=agent.agent_id,
            read_store=agent._read_store, memory_user_text="test",
            **self._write_auth(agent))
        with patch.object(agent_mod, "RunStore", lambda: self.store), \
                patch.object(tools_mod, "_ptc_bridge_write_enabled", return_value=True), \
                patch.object(tools_mod, "_ptc_bridge_write_tier", return_value=(1, "test", None)):
            ok, _message = agent.ptc_bridge_write_confirm(pid, "session-1")
        self.assertFalse(ok, _message)
        self.assertEqual(called, [1])
        self.assertEqual(self.store.get_run(run_id)["status"], "unknown")
        event_types = [event["type"] for event in self.store.list_events(run_id)]
        self.assertIn("tool.claimed", event_types)
        self.assertIn("tool.failed", event_types)

    def test_tool_exception_marks_external_claim_unknown(self):
        agent = self._agent(_FinalLLM())
        run_id = "run-exception"
        self.store.create_run(run_id=run_id, request_id="turn-exception",
                              project_id="project-1", session_id="session-1")
        claim = self.store.claim_dispatch(run_id, node_id="turn-exception",
                                          tool="apply_edit", argument_hash="abc")
        agent._active_run_store = self.store
        agent._active_run_id = run_id
        agent._run_tool_finished("apply_edit", "x", claim_key=claim["claim_key"], ok=False,
                                 error_kind="exception", channel="sequential")
        self.assertEqual(self.store.get_run(run_id)["status"], "unknown")

    def test_failed_run_can_resume_same_external_run(self):
        class _FailLLM(_FinalLLM):
            def chat(self, messages, stream=True, **kwargs):
                raise RuntimeError("boom")

        first = self._agent(_FailLLM())
        with patch.object(agent_mod, "RunStore", lambda: self.store), self.assertRaises(RuntimeError):
            list(first.run("resume me", stream=True))
        run_id = first.history[-1]["run_id"]
        self.assertEqual(self.store.get_run(run_id)["status"], "failed")

        second = self._agent(_FinalLLM("Final Answer: recovered"))
        with patch.object(agent_mod, "RunStore", lambda: self.store):
            list(second.run("resume me", stream=True, resume="latest"))
        self.assertEqual(second.history[-1]["run_id"], run_id)
        self.assertEqual(self.store.get_run(run_id)["status"], "succeeded")
        types = [event["type"] for event in self.store.list_events(run_id)]
        self.assertIn("run.resume_requested", types)
        self.assertGreaterEqual(types.count("run.started"), 2)


if __name__ == "__main__":
    unittest.main()
