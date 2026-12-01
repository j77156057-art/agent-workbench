import json
import tempfile
import unittest
from pathlib import Path

from agent_runtime import video_event_history as history


def result(f1=1.0, status="passed", dataset_id="dataset-v1", gate_failed=False):
    case_status = "passed" if gate_failed else status
    inconclusive = case_status == "inconclusive"
    tp = 0 if inconclusive else int(round(f1 * 100))
    fp = 0 if inconclusive else 100 - tp
    case_metrics = (
        {}
        if inconclusive
        else {
            "precision": f1,
            "recall": f1,
            "f1": f1,
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fp,
        }
    )
    counts = {
        "passed": int(case_status == "passed"),
        "failed": int(case_status == "failed"),
        "inconclusive": int(inconclusive),
    }
    metric_ok = not inconclusive and f1 >= 0.8
    checks = {
        "all_cases_executed": True,
        "min_precision": metric_ok,
        "min_recall": metric_ok,
        "min_f1": metric_ok,
        "max_inconclusive": not inconclusive,
    }
    return {
        "schema_version": history.RESULT_SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "dataset_version": "1",
        "dataset_hash": "a" * 64,
        "status": status,
        "passed": status == "passed",
        "counts": counts,
        "checks": checks,
        "baseline_diff": {"passed": False} if gate_failed and metric_ok else None,
        "metrics": {
            "micro": {
                "precision": None if inconclusive else f1,
                "recall": None if inconclusive else f1,
                "f1": None if inconclusive else f1,
                "true_positives": tp,
                "false_positives": fp,
                "false_negatives": fp,
            },
            "macro": {
                "precision": None if inconclusive else f1,
                "recall": None if inconclusive else f1,
                "f1": None if inconclusive else f1,
            },
        },
        "thresholds": {
            "min_precision": 0.8,
            "min_recall": 0.8,
            "min_f1": 0.8,
            "max_inconclusive": 0,
        },
        "cases": [
            {
                "case_id": "case-1",
                "status": case_status,
                "passed": case_status == "passed",
                "metrics": case_metrics,
            }
        ],
    }


class VideoEventHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-history-")
        self.path = Path(self.tmp.name) / "history.jsonl"
        self.addCleanup(self.tmp.cleanup)

    def test_append_and_load_roundtrip(self):
        first = history.append_history(self.path, result())
        second = history.append_history(self.path, result(f1=0.9))
        loaded = history.load_history(self.path)
        self.assertEqual(loaded["total"], 2)
        self.assertEqual(
            [row["recorded_at"] for row in loaded["entries"]],
            [first["recorded_at"], second["recorded_at"]],
        )
        self.assertNotIn("cases", loaded["entries"][0])
        self.assertEqual(loaded["invalid_lines"], [])

    def test_annotation_quality_roundtrip_and_forgery_rejection(self):
        value = result()
        value["cases"][0]["annotation_review"] = {
            "status": "approved",
            "annotation_kind": "human",
            "reviewer_id": "reviewer-1",
            "reviewed_at": "2026-11-29T12:00:00Z",
            "review_notes": "",
            "content_sha256": "a" * 64,
            "reviewed_content_sha256": "a" * 64,
            "valid": True,
            "gold_eligible": True,
        }
        value["annotation_quality"] = {
            "gold_eligible": True,
            "gold_eligible_cases": 1,
            "model_assisted_cases": 0,
            "reviewed_cases": 1,
            "evaluated_cases": 1,
            "dataset_cases": 1,
            "all_cases_evaluated": True,
        }
        record = history.append_history(self.path, value)
        self.assertTrue(record["annotation_quality"]["reported_gold_eligible"])
        self.assertFalse(record["annotation_quality"]["verified"])
        loaded = history.load_history(self.path)
        self.assertTrue(
            loaded["entries"][0]["annotation_quality"]["reported_gold_eligible"]
        )
        value["annotation_quality"]["gold_eligible_cases"] = 0
        with self.assertRaises(history.HistoryError):
            history.append_history(self.path, value)
        self.assertEqual(history.load_history(self.path)["total"], 1)
        value["annotation_quality"]["gold_eligible_cases"] = 1
        del value["cases"][0]["annotation_review"]["reviewer_id"]
        with self.assertRaises(history.HistoryError):
            history.append_history(self.path, value)

    def test_legacy_quality_history_replays_without_claiming_gold(self):
        value = result()
        value["cases"][0]["annotation_review"] = {
            "status": "approved",
            "annotation_kind": "human",
            "reviewer_id": "reviewer-1",
            "reviewed_at": "2026-11-29T12:00:00Z",
            "review_notes": "",
            "content_sha256": "a" * 64,
            "reviewed_content_sha256": "a" * 64,
            "valid": True,
            "gold_eligible": True,
        }
        value["annotation_quality"] = {
            "gold_eligible": True,
            "gold_eligible_cases": 1,
            "model_assisted_cases": 0,
            "reviewed_cases": 1,
            "evaluated_cases": 1,
            "dataset_cases": 1,
            "all_cases_evaluated": True,
        }
        history.append_history(self.path, value)
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        raw.pop("annotation_quality_contract")
        raw["annotation_quality"] = {
            "gold_eligible": True,
            "gold_eligible_cases": 1,
            "model_assisted_cases": 0,
            "total_cases": 1,
        }
        for key in ("reviewer_id", "reviewed_at", "review_notes"):
            raw["case_metrics"][0]["annotation_review"].pop(key)
        self.path.write_text(json.dumps(raw), encoding="utf-8")
        loaded = history.load_history(self.path)
        self.assertEqual(loaded["total"], 1)
        self.assertEqual(loaded["invalid_lines"], [])
        self.assertIsNone(loaded["entries"][0]["annotation_quality"])
        self.assertEqual(loaded["entries"][0]["annotation_quality_contract"], 0)

    def test_history_replay_rejects_non_object_case_rows(self):
        history.append_history(self.path, result())
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        raw["case_metrics"].append(1)
        with self.assertRaises(history.HistoryError):
            history._validate_record(raw)

    def test_dataset_filter_and_limit(self):
        history.append_history(self.path, result())
        history.append_history(self.path, result(dataset_id="other"))
        history.append_history(self.path, result(f1=0.8))
        loaded = history.load_history(self.path, dataset_id="dataset-v1", limit=1)
        self.assertEqual(loaded["total"], 2)
        self.assertEqual(len(loaded["entries"]), 1)
        self.assertEqual(loaded["entries"][0]["metrics"]["micro"]["f1"], 0.8)

    def test_corrupt_lines_are_reported_not_silently_dropped(self):
        history.append_history(self.path, result())
        with open(self.path, "ab") as handle:
            handle.write(b"{bad json}\n")
        loaded = history.load_history(self.path)
        self.assertEqual(loaded["total"], 1)
        self.assertEqual(loaded["invalid_lines"][0]["line"], 2)

    def test_missing_final_newline_does_not_merge_records(self):
        history.append_history(self.path, result())
        self.path.write_bytes(self.path.read_bytes().rstrip(b"\n"))
        history.append_history(self.path, result(f1=0.9))
        self.assertEqual(history.load_history(self.path)["total"], 2)

    def test_non_json_result_is_rejected_without_writing(self):
        value = result()
        value["path"] = Path("not-json")
        with self.assertRaises(history.HistoryError):
            history.append_history(self.path, value)
        self.assertFalse(self.path.exists())

    def test_invalid_limit_is_rejected(self):
        for value in (0, 101, True):
            with self.subTest(value=value), self.assertRaises(history.HistoryError):
                history.load_history(self.path, limit=value)

    def test_trend_metrics_and_render(self):
        entries = [
            history.summarize_result(result()),
            history.summarize_result(result(f1=0.9)),
            history.summarize_result(result(f1=0.85)),
        ]
        trends = history.trend_metrics(entries)
        self.assertEqual(trends["deltas"]["micro_f1"], -0.05)
        self.assertEqual(trends["regression_streaks"]["micro_f1"], 2)
        text = history.render_trend(entries)
        self.assertIn("连续回退", text)
        self.assertIn("micro_f1 2 次", text)

    def test_failed_case_and_incomplete_run_roundtrip(self):
        failed = history.append_history(self.path, result(status="failed"))
        self.assertFalse(failed["case_metrics"][0]["passed"])
        self.assertEqual(history.load_history(self.path)["total"], 1)
        incomplete = result(status="failed")
        incomplete["checks"]["all_cases_executed"] = False
        record = history.append_history(self.path, incomplete)
        self.assertFalse(record["checks"]["all_cases_executed"])
        self.assertEqual(history.load_history(self.path)["total"], 2)

    def test_gate_failure_with_all_cases_passed_is_recorded(self):
        value = result(status="failed", gate_failed=True)
        record = history.append_history(self.path, value)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(
            history.load_history(self.path)["entries"][0]["status"], "failed"
        )

    def test_oversized_and_deeply_nested_lines_are_bounded_and_reported(self):
        history.append_history(self.path, result())
        with open(self.path, "ab") as handle:
            handle.write(b"x" * (history.MAX_HISTORY_LINE_BYTES + 100) + b"\n")
            handle.write(b"[" * 2000 + b"]" * 2000 + b"\n")
        history.append_history(self.path, result(f1=0.9))
        loaded = history.load_history(self.path)
        self.assertEqual(loaded["total"], 2)
        self.assertEqual([row["line"] for row in loaded["invalid_lines"]], [2, 3])

    def test_limit_does_not_truncate_regression_streak(self):
        entries = [
            history.summarize_result(
                result(
                    f1=value,
                    status="passed" if value >= 0.8 else "failed",
                    gate_failed=value < 0.8,
                )
            )
            for value in (1.0, 0.95, 0.9, 0.85, 0.8, 0.75)
        ]
        text = history.render_trend(entries, display_limit=2)
        self.assertIn("micro_f1 5 次", text)
        displayed = [
            line
            for line in text.splitlines()
            if "｜passed｜" in line or "｜failed｜" in line
        ]
        self.assertEqual(len(displayed), 2)

    def test_record_status_counts_metrics_and_timestamp_are_consistent(self):
        value = result()
        value["counts"]["failed"] = 1
        with self.assertRaises(history.HistoryError):
            history.summarize_result(value)
        value = result()
        value["metrics"]["micro"]["f1"] = 0.5
        with self.assertRaisesRegex(history.HistoryError, "不一致"):
            history.summarize_result(value)
        value = result()
        value["metrics"]["macro"]["f1"] = 0.1
        with self.assertRaisesRegex(history.HistoryError, "不一致"):
            history.summarize_result(value)
        value = result(f1=0.7, status="failed")
        value["checks"]["min_precision"] = True
        with self.assertRaisesRegex(history.HistoryError, "checks.min_precision"):
            history.summarize_result(value)
        record = history.summarize_result(result())
        record["recorded_at"] = "2026-11-29T10:00:00"
        with self.assertRaisesRegex(history.HistoryError, "时区"):
            history._validate_record(record)

    def test_null_metrics_are_preserved(self):
        value = result(status="inconclusive")
        value["metrics"]["micro"]["f1"] = None
        value["metrics"]["macro"]["f1"] = None
        record = history.summarize_result(value)
        self.assertIsNone(record["metrics"]["micro"]["f1"])
        self.assertIn("无", history.render_trend([record]))


if __name__ == "__main__":
    unittest.main()
