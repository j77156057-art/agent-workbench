from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

from agent_runtime.eval_protocol import (
    EvalRequest,
    EvalStore,
    aggregate_evaluations,
    compare_baseline,
    evaluate_legacy_record,
    evaluate_workflow_report,
    evaluate_workflow_state,
    resolve_baseline,
    tool_registry_hash,
)


class _Judge:
    def __init__(self, payload):
        self.payload = payload

    def chat(self, messages, **kwargs):
        return self.payload


class EvalProtocolTests(unittest.TestCase):
    def record(self):
        return {
            "id": "G1", "question": "定位入口", "final": "player.gd:12",
            "actions": ["search_code(query: player)"], "elapsed_s": 1.2,
            "expect": {"must_include": ["player.gd:12"], "must_call": ["search_code"],
                       "judge_criteria": "是否给出文件与行号"},
        }

    def test_legacy_rules_map_to_protocol(self):
        result = evaluate_legacy_record(self.record(), EvalRequest(case_id="G1"))
        self.assertEqual(result.status, "passed")
        self.assertTrue(result.passed)
        self.assertEqual(result.score, 1.0)
        self.assertEqual(result.events[-1]["type"], "eval.finalized")

    def test_judge_cannot_override_rule_failure(self):
        record = self.record()
        record["expect"]["must_include"] = ["missing"]
        result = evaluate_legacy_record(
            record, EvalRequest(case_id="G1"), llm=_Judge('{"pass": true, "reason": "ok"}'),
            use_judge=True)
        self.assertEqual(result.status, "failed")
        self.assertFalse(result.passed)
        self.assertEqual(result.judge["status"], "passed")

    def test_judge_failure_is_inconclusive_not_pass(self):
        result = evaluate_legacy_record(
            self.record(), EvalRequest(case_id="G1"), llm=_Judge("not json"), use_judge=True)
        self.assertEqual(result.status, "inconclusive")
        self.assertFalse(result.passed)
        self.assertEqual(result.judge["status"], "error")

    def test_unscored_stays_unscored(self):
        result = evaluate_legacy_record({"id": "G2", "final": "answer"},
                                        EvalRequest(case_id="G2"))
        self.assertEqual(result.status, "unscored")
        self.assertFalse(result.passed)

    def test_workflow_rules_use_same_schema(self):
        state = {
            "workflow_id": "wf-1", "status": "completed", "steps": 2, "replans": 0,
            "policy": {"max_steps": 24, "max_replans": 2},
            "results": {"results": {"t1": {"status": "ok"}}},
            "review": {"ok": True},
        }
        result = evaluate_workflow_state(state, EvalRequest(case_id="wf-1"))
        self.assertEqual(result.status, "passed")
        self.assertTrue(all(check.kind == "rule" for check in result.checks))
        self.assertEqual(result.metrics["task_count"], 1)

    def test_workflow_state_evaluates_rules_once(self):
        state = {"workflow_id": "wf-1", "status": "completed"}
        report = {"passed": True, "score": 1.0, "checks": [], "metrics": {}}
        with patch("agent_runtime.workflow_eval.evaluate_workflow", return_value=report) as evaluate:
            result = evaluate_workflow_state(state, EvalRequest(case_id="wf-1"))
        evaluate.assert_called_once_with(state)
        self.assertTrue(result.passed)

    def test_workflow_report_adapter_does_not_recompute_rules(self):
        report = {"passed": False, "score": 0.5,
                  "checks": [{"name": "review", "ok": False, "detail": "missing"}]}
        with patch("agent_runtime.workflow_eval.evaluate_workflow") as evaluate:
            result = evaluate_workflow_report(report, EvalRequest(case_id="wf-1"))
        evaluate.assert_not_called()
        self.assertEqual(result.checks[0].status, "failed")

    def test_threshold_can_fail_otherwise_passing_rules(self):
        record = self.record()
        record["elapsed_s"] = 2.0
        result = evaluate_legacy_record(
            record, EvalRequest(case_id="G1", thresholds={"max_elapsed_s": 1.0}))
        self.assertEqual(result.status, "failed")
        self.assertFalse(result.passed)
        self.assertEqual(result.checks[-1].id, "threshold:max_elapsed_s")
        self.assertEqual(result.checks[-1].reason_code, "threshold_not_met")

    def test_unknown_threshold_is_inconclusive(self):
        result = evaluate_legacy_record(
            self.record(), EvalRequest(case_id="G1", thresholds={"magic": 1}))
        self.assertEqual(result.status, "inconclusive")
        self.assertFalse(result.passed)
        self.assertEqual(result.checks[-1].reason_code, "threshold_unknown")

    def test_baseline_regression_is_recorded_for_failed_rules(self):
        baseline = {"eval_id": "eval-old", "case_id": "G1", "passed": True,
                    "status": "passed", "score": 1.0}
        failed = self.record()
        failed["expect"]["must_include"] = ["missing"]
        result = evaluate_legacy_record(
            failed, EvalRequest(case_id="G1", baseline_ref="eval-old"), baseline=baseline)
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.baseline_diff["regressed"])
        self.assertEqual(result.checks[-1].reason_code, "baseline_regressed")

    def test_missing_baseline_is_inconclusive(self):
        result = evaluate_legacy_record(
            self.record(), EvalRequest(case_id="G1", baseline_ref="eval-missing"),
            baseline_error="baseline_missing")
        self.assertEqual(result.status, "inconclusive")
        self.assertFalse(result.passed)
        self.assertEqual(result.checks[-1].reason_code, "baseline_missing")

    def test_baseline_resolution_rejects_cross_project_eval(self):
        with tempfile.TemporaryDirectory() as root:
            store = EvalStore(root)
            baseline = evaluate_legacy_record(
                self.record(), EvalRequest(case_id="G1", project_id="p-a"))
            store.save(baseline)
            resolved, error = resolve_baseline(
                EvalRequest(case_id="G1", project_id="p-b",
                            baseline_ref=baseline.eval_id), store)
        self.assertIsNone(resolved)
        self.assertEqual(error, "baseline_project_mismatch")

    def test_inconclusive_is_not_a_baseline_regression(self):
        baseline = {"eval_id": "eval-old", "case_id": "G1", "passed": True,
                    "status": "passed", "score": 1.0}
        result = evaluate_legacy_record(
            self.record(), EvalRequest(case_id="G1", baseline_ref="eval-old"),
            llm=_Judge("not json"), use_judge=True, baseline=baseline)
        self.assertEqual(result.status, "inconclusive")
        self.assertFalse(result.baseline_diff["regressed"])

    def test_boolean_and_nonfinite_thresholds_are_inconclusive(self):
        for value in (True, float("inf"), float("nan")):
            with self.subTest(value=value):
                result = evaluate_legacy_record(
                    self.record(), EvalRequest(case_id="G1", thresholds={"min_score": value}))
                self.assertEqual(result.status, "inconclusive")
                self.assertEqual(result.checks[-1].reason_code, "threshold_invalid")

    def test_known_dataset_baselines_resolve_by_case(self):
        golden, error = resolve_baseline(
            EvalRequest(case_id="G01", baseline_ref="golden-v2"))
        self.assertEqual(error, "")
        self.assertTrue(golden["case_id"] == "G01")
        workflow, error = resolve_baseline(
            EvalRequest(case_id="game-prototype-2d",
                        baseline_ref="docmind-game-workflows"))
        self.assertEqual(error, "")
        self.assertTrue(workflow["passed"])

    def test_workflow_threshold_can_fail_passed_report(self):
        result = evaluate_workflow_report(
            {"passed": True, "score": 0.5, "checks": [], "metrics": {}},
            EvalRequest(case_id="wf-1", thresholds={"min_score": 0.8}))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.checks[-1].reason_code, "threshold_not_met")

    def test_empty_project_baseline_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            store = EvalStore(root)
            baseline = evaluate_legacy_record(
                self.record(), EvalRequest(case_id="G1", project_id=""))
            store.save(baseline)
            resolved, error = resolve_baseline(
                EvalRequest(case_id="G1", project_id="",
                            baseline_ref=baseline.eval_id), store)
        self.assertIsNone(resolved)
        self.assertEqual(error, "baseline_project_missing")

    def test_tool_registry_hash_tracks_policy_relevant_specs(self):
        registry = {"read_file": {"description": "read", "func": lambda _arg: "ok"}}
        first = tool_registry_hash(registry)
        self.assertEqual(first, tool_registry_hash(registry))
        registry["read_file"]["capability"] = "write_local"
        changed = tool_registry_hash(registry)
        self.assertNotEqual(first, changed)
        registry["read_file"]["verbatim"] = True
        self.assertNotEqual(changed, tool_registry_hash(registry))

    def test_aggregate_and_baseline_compare(self):
        passed = evaluate_legacy_record(self.record(), EvalRequest(case_id="G1"))
        failed_record = self.record()
        failed_record["expect"]["must_include"] = ["missing"]
        failed = evaluate_legacy_record(failed_record, EvalRequest(case_id="G1"))
        report = aggregate_evaluations([passed, failed])
        self.assertEqual(report["scored"], 2)
        self.assertEqual(report["passed"], 1)
        self.assertEqual(report["failed"], 1)
        self.assertTrue(compare_baseline(failed, passed)["regressed"])

    def test_store_roundtrip_and_cursor(self):
        with tempfile.TemporaryDirectory() as root:
            store = EvalStore(root)
            result = evaluate_legacy_record(self.record(), EvalRequest(case_id="G1"))
            store.save(result)
            loaded = store.get(result.eval_id)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.to_dict(), result.to_dict())
            self.assertEqual(len(store.list()), 1)
            self.assertEqual([event["seq"] for event in loaded.events if event["seq"] > 1],
                             [event["seq"] for event in loaded.events[1:]])


if __name__ == "__main__":
    unittest.main()
