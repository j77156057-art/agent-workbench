from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

import api
from agent_runtime.eval_protocol import EvalStore, tool_registry_hash
from agent_runtime.policy_gateway import policy_pack_hash


class EvalApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dm_eval_api_")
        self.store = EvalStore(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def _client(self):
        return patch.object(api, "EvalStore", lambda: self.store), TestClient(api.app)

    def test_create_get_list_and_event_cursor(self):
        flag, client = self._client()
        record = {
            "id": "G1", "question": "定位入口", "final": "player.gd:12",
            "actions": ["search_code(query: player)"],
            "expect": {"must_include": ["player.gd:12"]},
        }
        with flag, client as c:
            created = c.post("/api/evals", json={"subject_type": "golden", "record": record,
                                                 "case_id": "G1", "policy_pack_hash": "forged",
                                                 "tool_registry_hash": "forged"})
            self.assertEqual(created.status_code, 200)
            result = created.json()["result"]
            self.assertEqual(result["status"], "passed")
            environment = result["request"]["environment"]
            self.assertEqual(environment["policy_pack_hash"], policy_pack_hash())
            self.assertEqual(environment["tool_registry_hash"], tool_registry_hash())
            eval_id = result["eval_id"]
            listed = c.get("/api/evals").json()
            self.assertEqual(listed["items"][0]["eval_id"], eval_id)
            fetched = c.get(f"/api/evals/{eval_id}").json()
            self.assertEqual(fetched["result"]["case_id"], "G1")
            events = c.get(f"/api/evals/{eval_id}/events?after=1").json()
            self.assertTrue(all(event["seq"] > 1 for event in events["events"]))

    def test_dataset_and_baseline_discovery(self):
        flag, client = self._client()
        with flag, client as c:
            datasets = c.get("/api/evals/datasets").json()
            baselines = c.get("/api/evals/baselines").json()
        self.assertTrue(any(item["id"] == "golden-v2" for item in datasets["datasets"]))
        self.assertTrue(any(item["id"] == "docmind-game-workflows" for item in baselines["baselines"]))

    def test_workflow_eval_enforces_project_ownership(self):
        flag, client = self._client()
        state = {"workflow_id": "wf-other", "project_id": "p-other",
                 "project_root": str(Path(self.tmp.name) / "other"), "status": "completed"}
        with flag, client as c, \
                patch.object(api, "_request_project_id", return_value="p-current"), \
                patch.object(api, "_project_root_or_error", return_value=self.tmp.name), \
                patch.object(api.WORKFLOWS, "get", return_value=state):
            response = c.post("/api/evals", json={"subject_type": "workflow",
                                                  "subject_ref": "wf-other"})
        self.assertEqual(response.status_code, 404)

    def test_eval_reads_are_project_scoped(self):
        flag, client = self._client()
        record = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        with flag, client as c, \
                patch.object(api, "_request_project_id", return_value="p-a"), \
                patch.object(api, "_project_root_or_error", return_value=self.tmp.name):
            created = c.post("/api/evals", json={"subject_type": "golden", "record": record})
            eval_id = created.json()["result"]["eval_id"]
        with flag, client as c, patch.object(api, "_request_project_id", return_value="p-b"):
            self.assertEqual(c.get("/api/evals").json()["items"], [])
            self.assertEqual(c.get(f"/api/evals/{eval_id}").status_code, 404)
            self.assertEqual(c.get(f"/api/evals/{eval_id}/events").status_code, 404)

    def test_judge_requires_workbench_surface(self):
        flag, client = self._client()
        record = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        with flag, client as c:
            denied = c.post("/api/evals", json={"subject_type": "golden", "record": record,
                                                "use_judge": True})
            self.assertEqual(denied.status_code, 403)
            allowed = c.post("/api/evals", json={"subject_type": "golden", "record": record,
                                                 "use_judge": True},
                             headers={"X-DocMind-Surface": "workbench"})
            self.assertEqual(allowed.status_code, 200)

    def test_threshold_participates_in_verdict(self):
        flag, client = self._client()
        record = {"id": "G1", "final": "answer", "elapsed_s": 2.0,
                  "expect": {"must_include": ["answer"]}}
        with flag, client as c:
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": record,
                "thresholds": {"max_elapsed_s": 1.0},
            })
        self.assertEqual(created.status_code, 200)
        result = created.json()["result"]
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any(check["reason_code"] == "threshold_not_met"
                            for check in result["checks"]))

    def test_missing_baseline_is_inconclusive(self):
        flag, client = self._client()
        record = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        with flag, client as c:
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": record,
                "baseline_ref": "eval-missing",
            })
        self.assertEqual(created.json()["result"]["status"], "inconclusive")

    def test_cross_project_baseline_is_not_used(self):
        flag, client = self._client()
        passed = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        current = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        with flag, client as c, patch.object(api, "_request_project_id", return_value="p-a"):
            baseline_id = c.post("/api/evals", json={
                "subject_type": "golden", "record": passed,
            }).json()["result"]["eval_id"]
        with flag, client as c, patch.object(api, "_request_project_id", return_value="p-b"):
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": current,
                "baseline_ref": baseline_id,
            })
        result = created.json()["result"]
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(any(check["reason_code"] == "baseline_project_mismatch"
                            for check in result["checks"]))

    def test_same_project_baseline_regression_is_returned(self):
        flag, client = self._client()
        passed = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        failed = {"id": "G1", "final": "wrong", "expect": {"must_include": ["answer"]}}
        with flag, client as c, patch.object(api, "_request_project_id", return_value="p-a"):
            baseline_id = c.post("/api/evals", json={
                "subject_type": "golden", "record": passed, "dataset_id": "golden-v2",
            }).json()["result"]["eval_id"]
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": failed, "dataset_id": "golden-v2",
                "baseline_ref": baseline_id,
            })
        result = created.json()["result"]
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["baseline_diff"]["regressed"])

    def test_missing_dataset_is_not_silently_matched(self):
        flag, client = self._client()
        record = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        with flag, client as c, patch.object(api, "_request_project_id", return_value="p-a"):
            baseline_id = c.post("/api/evals", json={
                "subject_type": "golden", "record": record, "dataset_id": "golden-v2",
            }).json()["result"]["eval_id"]
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": record,
                "baseline_ref": baseline_id,
            })
        result = created.json()["result"]
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(any(check["reason_code"] == "baseline_dataset_missing"
                            for check in result["checks"]))

    def test_case_mismatch_is_rejected_after_case_id_backfill(self):
        flag, client = self._client()
        baseline_record = {"id": "G2", "final": "answer",
                           "expect": {"must_include": ["answer"]}}
        current_record = {"id": "G1", "final": "answer",
                          "expect": {"must_include": ["answer"]}}
        with flag, client as c, patch.object(api, "_request_project_id", return_value="p-a"):
            baseline_id = c.post("/api/evals", json={
                "subject_type": "golden", "record": baseline_record,
                "dataset_id": "golden-v2",
            }).json()["result"]["eval_id"]
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": current_record,
                "dataset_id": "golden-v2", "baseline_ref": baseline_id,
            })
        result = created.json()["result"]
        self.assertEqual(result["status"], "inconclusive")
        self.assertTrue(any(check["reason_code"] == "baseline_case_mismatch"
                            for check in result["checks"]))

    def test_nonfinite_and_boolean_thresholds_return_inconclusive(self):
        flag, client = self._client()
        record = {"id": "G1", "final": "answer", "expect": {"must_include": ["answer"]}}
        with flag, client as c:
            created = c.post(
                "/api/evals",
                content='{"subject_type":"golden","record":{"id":"G1","final":"answer",'
                        '"expect":{"must_include":["answer"]}},"thresholds":{"min_score":1e309}}',
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(created.status_code, 200)
            self.assertEqual(created.json()["result"]["status"], "inconclusive")
            created = c.post("/api/evals", json={
                "subject_type": "golden", "record": record,
                "thresholds": {"min_score": True},
            })
            self.assertEqual(created.status_code, 200)
            self.assertEqual(created.json()["result"]["status"], "inconclusive")

    def test_missing_golden_record_is_rejected(self):
        flag, client = self._client()
        with flag, client as c:
            response = c.post("/api/evals", json={"subject_type": "golden"})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
