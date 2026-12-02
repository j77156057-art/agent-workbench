# -*- coding: utf-8 -*-
"""Plan 长跑：任务书门、用户停止、复盘状态、决策账本。"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import plan_log, plan_runner
from agent_runtime.memory import taskbook
from file_locks import CrossProcessFileLock
import tools


class _PlanLLM:
    provider = "stub"
    model = "stub"

    def __init__(self):
        self.messages = []

    def count_tokens(self, text):
        return max(1, len(str(text or "")) // 4)

    def chat(self, messages, stream=True, **kw):
        self.messages.append([dict(m) for m in messages])
        return iter(["Final Answer: 本轮继续执行，暂无新任务。"])


class _ApprovalAgent:
    runs = []
    after_confirmation = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def run(self, prompt, **kwargs):
        type(self).runs.append(str(prompt))
        if len(type(self).runs) == 1:
            yield {"type": "needs_confirmation", "action": "apply_edit",
                   "text": "需要批准修改 a.py",
                   "ask": {"kind": "permission", "question": "是否批准修改 a.py？"}}
            type(self).after_confirmation.append("apply_edit")
            yield {"type": "action", "text": "apply_edit(path: a.py)"}
        yield {"type": "final", "text": "Final Answer: 本轮结束"}


class PlanRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dm_plan_")
        self._old = os.environ.get("DOCMIND_MEMORY_DIR")
        os.environ["DOCMIND_MEMORY_DIR"] = self.tmp
        self.project = "prj-plan"
        self.session = "s-plan"

    def tearDown(self):
        plan_runner.stop(self.project, self.session, by="test")
        # runner 的每一轮都会提交异步固化任务；不排空会漂到下一个用例的存储里。
        from agent_runtime.memory import consolidate
        consolidate.drain()
        if self._old is None:
            os.environ.pop("DOCMIND_MEMORY_DIR", None)
        else:
            os.environ["DOCMIND_MEMORY_DIR"] = self._old

    def test_taskbook_gate_accepts_only_closed_items(self):
        taskbook.open_book(self.project, "长跑目标", ["第一步", "第二步"])
        self.assertFalse(plan_runner._closed(self.project))
        for item in taskbook.items(self.project):
            taskbook.complete(self.project, item["key"], user_override=True)
        self.assertTrue(plan_runner._closed(self.project))

    def test_start_status_and_user_stop(self):
        started = plan_runner.start(
            self.project, self.session, "把项目里的两个测试修好",
            llm=_PlanLLM(), review_interval_minutes=30, max_iterations=10)
        self.assertTrue(started.get("ok"))
        self.assertTrue(plan_runner.is_active(self.project, self.session))
        status = plan_runner.status(self.project, self.session)
        self.assertTrue(status["active"])
        self.assertEqual(status["state"]["goal"], "把项目里的两个测试修好")
        stopped = plan_runner.stop(self.project, self.session)
        self.assertTrue(stopped.get("ok"))
        self.assertTrue(stopped["state"]["user_stop"])
        self.assertFalse(plan_runner.is_active(self.project, self.session))
        rows = plan_log.rows(self.project, self.session, limit=20)
        self.assertIn("start", {row.get("kind") for row in rows})
        self.assertIn("stop", {row.get("kind") for row in rows})

    def test_plan_decision_tool_writes_log(self):
        tokens = plan_log.bind(self.project, self.session)
        try:
            result = tools.plan_decision(
                "decision: 先修空输入\ntask: 空输入\nrationale: 测试最先失败")
        finally:
            plan_log.reset(tokens)
        self.assertIn('"ok": true', result.lower())
        rows = plan_log.rows(self.project, self.session, limit=10)
        self.assertTrue(any(row.get("kind") == "decision" for row in rows))

    def test_stop_without_record_is_safe(self):
        result = plan_runner.stop("prj-missing", "s-missing")
        self.assertFalse(result.get("ok"))

    def test_drive_loop_runs_a_real_turn_and_books_it(self):
        """长跑不是「起了个线程」就算数：必须真的驱动一轮、把每轮不变量和
        「先建任务书」的要求送到模型面前，并把它记进决策账本。"""
        llm = _PlanLLM()
        started = plan_runner.start(self.project, self.session, "把两个测试修好",
                                    llm=llm, review_interval_minutes=30,
                                    max_iterations=50)
        self.assertTrue(started.get("ok"))
        turn = None
        deadline = time.time() + 120
        while turn is None and time.time() < deadline:
            turn = next((row for row in plan_log.rows(self.project, self.session, limit=50)
                         if row.get("kind") == "turn"), None)
            if turn is None:
                time.sleep(0.5)
        self.assertIsNotNone(turn, "runner 没有真正驱动一轮并记入账本")
        self.assertIn("本轮继续执行", turn["text"])
        self.assertEqual(turn["phase"], "execute")

        sent = "\n".join(str(m.get("content") or "") for m in llm.messages[0])
        self.assertIn("无人值守执行器", sent, "每轮的 system 不变量丢了")
        self.assertIn("dev_plan(action: open", sent,
                      "空任务书时首轮必须先建计划，否则门永远闭着")
        self.assertIn("只能由用户", sent, "要把「模型不能自关」讲明白")
        self.assertNotIn("先用 `Plan:` 开头输出", sent,
                         "不该复用 Agent.plan_mode：那是「先输出编号计划」，与长跑无关")

        status = plan_runner.status(self.project, self.session)
        self.assertGreaterEqual(status["state"]["iteration"], 1)

    def _wait_waiting(self):
        deadline = time.time() + 30
        while time.time() < deadline:
            status = plan_runner.status(self.project, self.session)
            if status["state"] and status["state"].get("status") == "waiting_approval":
                thread = plan_runner._ACTIVE.get(plan_runner._key(self.project, self.session))
                if thread is None or not thread.is_alive():
                    return status
            time.sleep(0.05)
        self.fail("Plan 没有进入 waiting_approval")

    def test_confirmation_pauses_until_user_decides(self):
        _ApprovalAgent.runs = []
        _ApprovalAgent.after_confirmation = []
        with patch("agent.Agent", _ApprovalAgent):
            started = plan_runner.start(
                self.project, self.session, "修改代码", llm=object(),
                review_interval_minutes=30, max_iterations=20)
            self.assertTrue(started.get("ok"), started)
            waiting = self._wait_waiting()
            self.assertTrue(waiting["active"])
            self.assertEqual(waiting["state"]["pending_confirmation"]["action"], "apply_edit")
            self.assertEqual(_ApprovalAgent.after_confirmation, [],
                             "审批事件后仍消费了后续工具动作")
            iteration = waiting["state"]["iteration"]
            time.sleep(1.2)
            self.assertEqual(plan_runner.status(self.project, self.session)["state"]["iteration"], iteration)
            decided = plan_runner.decide(self.project, self.session, approved=True)
            self.assertTrue(decided.get("ok"), decided)
            deadline = time.time() + 30
            while len(_ApprovalAgent.runs) < 2 and time.time() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(len(_ApprovalAgent.runs), 2)
            self.assertIn("已批准执行 apply_edit", _ApprovalAgent.runs[1])
            plan_runner.stop(self.project, self.session, by="test")

    def test_rejection_continues_with_user_answer(self):
        _ApprovalAgent.runs = []
        _ApprovalAgent.after_confirmation = []
        with patch("agent.Agent", _ApprovalAgent):
            started = plan_runner.start(
                self.project, self.session, "修改代码", llm=object(),
                review_interval_minutes=30, max_iterations=20)
            self.assertTrue(started.get("ok"), started)
            self._wait_waiting()
            decided = plan_runner.decide(
                self.project, self.session, approved=False,
                response="拒绝这次修改，先检查测试")
            self.assertTrue(decided.get("ok"), decided)
            deadline = time.time() + 30
            while len(_ApprovalAgent.runs) < 2 and time.time() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(len(_ApprovalAgent.runs), 2)
            self.assertIn("拒绝这次修改，先检查测试", _ApprovalAgent.runs[1])
            plan_runner.stop(self.project, self.session, by="test")
    def test_stop_during_confirmation_cannot_be_overwritten_by_old_runner(self):
        entered = threading.Event()
        release = threading.Event()
        real_run_turn = plan_runner._run_turn

        def paused_run_turn(*args, **kwargs):
            result = real_run_turn(*args, **kwargs)
            entered.set()
            release.wait(5)
            return result

        with patch("agent.Agent", _ApprovalAgent), \
                patch.object(plan_runner, "_run_turn", side_effect=paused_run_turn):
            started = plan_runner.start(
                self.project, self.session, "修改代码", llm=object(),
                review_interval_minutes=30, max_iterations=20)
            self.assertTrue(started.get("ok"), started)
            self.assertTrue(entered.wait(10))
            stopped = plan_runner.stop(self.project, self.session, by="test")
            self.assertEqual(stopped["state"]["status"], "stopped")
            second = plan_runner.start(self.project, self.session, "另一个计划", llm=object())
            self.assertFalse(second.get("ok"), "旧 runner 未退出时不应允许新 Plan")
            release.set()
            thread = plan_runner._ACTIVE.get(plan_runner._key(self.project, self.session))
            if thread is not None:
                thread.join(timeout=10)
        self.assertEqual(plan_runner.status(self.project, self.session)["state"]["status"], "stopped")

    def test_stop_between_state_read_and_write_wins(self):
        real_task_view = plan_runner._task_view
        stopped = threading.Event()

        def stop_during_view(project_id):
            thread = plan_runner._ACTIVE.get(plan_runner._key(self.project, self.session))
            if (not stopped.is_set() and thread is not None and thread.is_alive()
                    and plan_runner._read(self.project, self.session).get("status") == "running"):
                stopped.set()
                plan_runner.stop(self.project, self.session, by="test")
            return real_task_view(project_id)

        with patch("agent.Agent", _ApprovalAgent), \
                patch.object(plan_runner, "_task_view", side_effect=stop_during_view):
            started = plan_runner.start(
                self.project, self.session, "修改代码", llm=object(),
                review_interval_minutes=30, max_iterations=20)
            self.assertTrue(started.get("ok"), started)
            self.assertTrue(stopped.wait(10))
            thread = plan_runner._ACTIVE.get(plan_runner._key(self.project, self.session))
            if thread is not None:
                thread.join(timeout=10)
        self.assertEqual(plan_runner.status(self.project, self.session)["state"]["status"], "stopped")

    def test_launch_error_cannot_overwrite_stopped_state(self):
        state = {"id": "plan-stopped", "goal": "x", "status": "running",
                 "phase": "execute", "iteration": 0}
        plan_runner._write(self.project, self.session, state)
        plan_runner.stop(self.project, self.session, by="test")
        self.assertFalse(plan_runner._mark_launch_error(
            self.project, self.session, state, "run_store_unavailable"))
        stopped = plan_runner._read(self.project, self.session)
        self.assertEqual(stopped["status"], "stopped")
        self.assertTrue(stopped["user_stop"])

    def test_status_does_not_interrupt_remote_lease_holder(self):
        state = {"id": "plan-remote", "goal": "x", "status": "running",
                 "phase": "execute", "iteration": 1, "runner_id": "remote-runner"}
        plan_runner._write(self.project, self.session, state)
        lease_path = str(Path(self.tmp) / "session-lease")
        lease = CrossProcessFileLock(lease_path, timeout=0)
        lease.acquire()
        try:
            remote = plan_runner.status(
                self.project, self.session, session_lease_path=lease_path)
            self.assertTrue(remote["active"])
            self.assertEqual(remote["state"]["status"], "running")
            self.assertTrue(plan_runner.is_active(
                self.project, self.session, session_lease_path=lease_path))
        finally:
            lease.release()
        local = plan_runner.status(
            self.project, self.session, session_lease_path=lease_path)
        self.assertFalse(local["active"])
        self.assertEqual(local["state"]["status"], "interrupted")

    def test_launch_cannot_resurrect_stopped_state(self):
        state = {"id": "plan-stopped", "goal": "x", "status": "running",
                 "phase": "execute", "iteration": 0, "review_interval_minutes": 30,
                 "max_iterations": 10}
        plan_runner._write(self.project, self.session, state)
        plan_runner.stop(self.project, self.session, by="test")
        thread = plan_runner._launch(self.project, self.session, state, llm=object())
        self.assertIsNone(thread)
        self.assertEqual(plan_runner._read(self.project, self.session)["status"], "stopped")

    def test_state_paths_do_not_collide_for_distinct_session_ids(self):
        first = {"status": "stopped", "phase": "stopped", "goal": "first"}
        second = {"status": "stopped", "phase": "stopped", "goal": "second"}
        plan_runner._write("a/b", "s", first)
        plan_runner._write("a?b", "s", second)
        self.assertNotEqual(plan_runner._path("a/b", "s"), plan_runner._path("a?b", "s"))
        self.assertEqual(plan_runner._read("a/b", "s")["goal"], "first")
        self.assertEqual(plan_runner._read("a?b", "s")["goal"], "second")
        long_a = "x" * 161
        long_b = "x" * 160 + "y"
        plan_runner._write(long_a, "s", {"status": "stopped", "goal": "long-a"})
        plan_runner._write(long_b, "s", {"status": "stopped", "goal": "long-b"})
        self.assertNotEqual(plan_runner._path(long_a, "s"), plan_runner._path(long_b, "s"))
        self.assertEqual(plan_runner._read(long_a, "s")["goal"], "long-a")
        self.assertEqual(plan_runner._read(long_b, "s")["goal"], "long-b")
        long_component = plan_runner._component(long_a)
        plan_runner._write(long_component, "s", {"status": "stopped", "goal": "short-looking"})
        self.assertNotEqual(plan_runner._path(long_component, "s"), plan_runner._path(long_a, "s"))
        self.assertEqual(plan_runner._read(long_component, "s")["goal"], "short-looking")
        plan_runner._write("CaseSession", "s", {"status": "stopped", "goal": "upper"})
        plan_runner._write("casesession", "s", {"status": "stopped", "goal": "lower"})
        self.assertNotEqual(plan_runner._path("CaseSession", "s"),
                            plan_runner._path("casesession", "s"))
        self.assertEqual(plan_runner._read("CaseSession", "s")["goal"], "upper")
        self.assertEqual(plan_runner._read("casesession", "s")["goal"], "lower")


if __name__ == "__main__":
    unittest.main()
