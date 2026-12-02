from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_runtime import game_workflow, orchestration, plan_runner, process_runner
from agent_runtime.run_adapters import RunRecorder
from agent_runtime.run_store import RunStore


class _PlanLLM:
    provider = "stub"
    model = "stub"

    def chat(self, messages, stream=True, **kwargs):
        return iter(["Final Answer: ok"])

    def count_tokens(self, text):
        return 1


class RunAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dm_run_adapter_")
        self.store = RunStore(Path(self.tmp.name) / "runs.sqlite3")
        self.old_memory = os.environ.get("DOCMIND_MEMORY_DIR")
        os.environ["DOCMIND_MEMORY_DIR"] = str(Path(self.tmp.name) / "memory")

    def tearDown(self):
        if self.old_memory is None:
            os.environ.pop("DOCMIND_MEMORY_DIR", None)
        else:
            os.environ["DOCMIND_MEMORY_DIR"] = self.old_memory
        self.tmp.cleanup()

    def _recorder(self, run_id, **kwargs):
        kwargs.pop("store", None)
        return RunRecorder(run_id, store=self.store, **kwargs)

    def test_plan_interrupted_resume_keeps_identity_and_iteration(self):
        state = {
            "id": "plan-fixed", "project": "p", "session": "s", "goal": "goal",
            "status": "interrupted", "phase": "execute", "iteration": 7,
            "review_interval_minutes": 30, "max_iterations": 20,
            "user_stop": False, "stop_reason": "restart",
        }
        plan_runner._write("p", "s", state)
        with mock.patch.object(plan_runner, "RunRecorder", self._recorder), \
                mock.patch.object(plan_runner, "_launch") as launch:
            result = plan_runner.resume("p", "s", llm=_PlanLLM())
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"]["id"], "plan-fixed")
        self.assertEqual(result["state"]["iteration"], 7)
        self.assertEqual(launch.call_args.args[2]["id"], "plan-fixed")
        types = [event["type"] for event in self.store.list_events("plan-fixed")]
        self.assertIn("run.resume_requested", types)
        self.assertIn("run.started", types)

    def test_plan_start_does_not_silently_replace_running_state(self):
        state = {
            "id": "plan-old", "project": "p", "session": "s", "goal": "goal",
            "status": "running", "phase": "execute", "iteration": 2,
            "user_stop": False,
        }
        plan_runner._write("p", "s", state)
        result = plan_runner.start("p", "s", "new goal", llm=_PlanLLM())
        self.assertFalse(result["ok"])
        self.assertEqual(plan_runner._read("p", "s")["id"], "plan-old")

    def test_dag_node_events_are_projected_without_changing_resume_contract(self):
        plan_id = "plan-dag"
        record = {
            "plan_id": plan_id, "project_id": "p", "session_id": "s",
            "results": {}, "revision": 0,
        }
        orchestration._write(record)
        with mock.patch.object(orchestration, "RunRecorder", self._recorder):
            orchestration._event(plan_id, "wave", {"tasks": ["t1"]})
            self.assertEqual(orchestration.get(plan_id)["results"], {})
            orchestration._event(plan_id, "task_started", {"id": "t1"})
            self.assertEqual(orchestration.get(plan_id)["results"]["t1"]["status"], "running")
            orchestration._event(plan_id, "task", {
                "id": "t1", "result": {"status": "ok", "conclusion": "done", "steps": 1},
            })
        types = [event["type"] for event in self.store.list_events(plan_id)]
        self.assertIn("dag.node.started", types)
        self.assertIn("dag.node.completed", types)
        self.assertEqual(orchestration.get(plan_id)["results"]["t1"]["status"], "ok")

    def test_dag_terminal_event_matches_waiting_interrupted_and_completed(self):
        class _Agent:
            memory_session_id = "s"
            session_id = "s"
            project_id = "p"

            def __init__(self, result_status):
                self.result_status = result_status

            def _task_runner(self, _task, _context, turn=None):
                return {"status": self.result_status, "conclusion": "", "steps": 0,
                        "error": "test" if self.result_status != "ok" else ""}

        with mock.patch.object(orchestration, "_ROOT", Path(self.tmp.name) / "plans"), \
                mock.patch.object(orchestration, "RunRecorder", self._recorder):
            for result_status, expected in (
                    ("pending", "approval.requested"),
                    ("unknown", "run.interrupted"),
                    ("ok", "dag.completed")):
                with self.subTest(result_status=result_status):
                    saved = orchestration.run(
                        _Agent(result_status), "orchestrate",
                        [{"id": "t1", "task": "任务", "parallel_safe": False}],
                        {"synth": False, "replan": False, "max_parallel": 1})
                    types = [event["type"] for event in
                             self.store.list_events(saved["plan_id"])]
                    self.assertIn(expected, types)
                    if result_status != "ok":
                        self.assertNotIn("dag.completed", types)

    def test_workflow_events_and_checkpoints_share_external_run(self):
        manager = game_workflow.GameWorkflowManager(str(Path(self.tmp.name) / "workflows"))
        try:
            with mock.patch.object(game_workflow, "RunRecorder", self._recorder):
                state = manager.start("整理项目结构", project_id="p",
                                      project_root=self.tmp.name, llm_enabled=False)
            workflow_id = state["workflow_id"]
            run = self.store.get_run(workflow_id)
            self.assertIsNotNone(run)
            types = [event["type"] for event in self.store.list_events(workflow_id)]
            self.assertIn("workflow.phase.changed", types)
            self.assertIn("checkpoint.saved", types)
        finally:
            manager.close()

    def test_interrupted_workflow_emits_interrupted_not_completed(self):
        manager = game_workflow.GameWorkflowManager(str(Path(self.tmp.name) / "workflows"))
        try:
            with mock.patch.object(game_workflow, "RunRecorder", self._recorder):
                state = manager.start("整理项目结构", project_id="p",
                                      project_root=self.tmp.name, llm_enabled=False)
                internal = manager._load(state["workflow_id"])
                internal.status = "interrupted"
                internal.interrupt_reason = "test"
                manager._event(internal, "workflow_interrupted")
            types = [event["type"] for event in self.store.list_events(state["workflow_id"])]
            self.assertIn("workflow.interrupted", types)
            self.assertNotIn("workflow.completed", types)
        finally:
            manager.close()

    def test_job_restart_recovers_metadata_without_process(self):
        with mock.patch.object(process_runner, "RunRecorder", self._recorder), \
                mock.patch.object(process_runner, "RunStore", lambda: self.store):
            started = process_runner.start_job(
                [sys.executable, "-c", "print('done')"], cwd=self.tmp.name, timeout=10)
            self.assertTrue(started["ok"])
            job_id = started["job_id"]
            deadline = time.time() + 10
            while time.time() < deadline:
                detail = process_runner.job_logs(job_id)
                event_types = [event["type"] for event in self.store.list_events(job_id)]
                if detail.get("state") == "done" and "job.completed" in event_types:
                    break
                time.sleep(0.05)
            self.assertEqual(detail["state"], "done")
            self.assertIn("job.completed", event_types)
            self.assertLess(event_types.index("job.started"), event_types.index("job.completed"))
            with process_runner._LOCK:
                process_runner._JOBS.pop(job_id, None)
            recovered = process_runner.job_logs(job_id)
        self.assertTrue(recovered["ok"])
        self.assertTrue(recovered["recovered_only"])
        self.assertEqual(recovered["state"], "done")
        self.assertIn("未重新启动进程", recovered["error"])


if __name__ == "__main__":
    unittest.main()
