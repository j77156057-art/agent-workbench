import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_annotation_review as review
from agent_runtime import video_event_benchmark as benchmark
from agent_runtime import video_events
from agent_runtime import video_review_agreement as agreement


def make_dataset(root, kind="model_assisted"):
    root.mkdir(parents=True, exist_ok=True)
    media = root / "clip.mp4"
    media.write_bytes(b"media")
    annotation = {
        "schema_version": "video-events-v1",
        "id": "annotation-1",
        "title": "测试标注",
        "annotation_kind": kind,
        "media_sha256": benchmark.sha256_file(media),
        "duration_s": 3.0,
        "events": [
            {"name": "start", "timestamp_s": 0.5, "tolerance_s": 0.25},
            {"name": "jump", "timestamp_s": 1.5, "tolerance_s": 0.5},
        ],
        "forbidden_events": ["error_dialog"],
    }
    annotation_path = root / "case.json"
    annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
    manifest = {
        "schema_version": benchmark.DATASET_SCHEMA_VERSION,
        "id": "agreement-dataset",
        "version": "1",
        "cases": [
            {
                "id": "case-1",
                "media": media.name,
                "annotation": annotation_path.name,
                "media_sha256": benchmark.sha256_file(media),
            }
        ],
    }
    (root / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")


def submission(root, reviewer, decisions, *, forbidden=None, decision="approve"):
    dataset = benchmark.load_dataset(root)
    case = dataset["cases"][0]
    rows = []
    for expected, action in zip(case["annotation"]["events"], decisions):
        row = {"name": expected["name"], "decision": action}
        if action == "correct":
            row["timestamp_s"] = expected["timestamp_s"] + 0.1
        rows.append(row)
    return {
        "schema_version": agreement.SUBMISSION_SCHEMA_VERSION,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "case_id": case["id"],
        "media_sha256": case["media_sha256"],
        "annotation_content_sha256": case["annotation"]["review"]["content_sha256"],
        "reviewer_id": reviewer,
        "submitted_at": "2026-11-30T12:00:00Z",
        "decision": decision,
        "events": rows,
        "forbidden_events": ["error_dialog"] if forbidden is None else forbidden,
        "notes": reviewer,
    }


class VideoReviewAgreementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-agreement-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_independent_submissions_and_unanimous_agreement(self):
        before = (self.root / "case.json").read_bytes()
        first = agreement.submit_review(
            self.root, "case-1", submission(self.root, "alice", ["confirm", "confirm"])
        )
        second = agreement.submit_review(
            self.root, "case-1", submission(self.root, "bob", ["confirm", "confirm"])
        )
        self.assertNotEqual(first["file"], second["file"])
        self.assertEqual((self.root / "case.json").read_bytes(), before)
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertTrue(report["passed"])
        self.assertEqual(report["reviewer_count"], 2)
        self.assertEqual(report["summary"]["unanimous_events"], 2)
        self.assertEqual(report["summary"]["average_pairwise_agreement"], 1.0)
        self.assertEqual(report["summary"]["macro_fleiss_kappa"], 1.0)
        self.assertEqual(report["summary"]["pooled_fleiss_kappa"], 1.0)
        self.assertEqual(report["summary"]["approve_rate_wilson_95"]["upper"], 1.0)
        self.assertEqual(report["events"][0]["fleiss_kappa"], 1.0)
        self.assertEqual(report["events"][0]["accept_rate_wilson_95"]["upper"], 1.0)

    def test_duplicate_reviewer_is_rejected(self):
        raw = submission(self.root, "alice", ["confirm", "confirm"])
        agreement.submit_review(self.root, "case-1", raw)
        with self.assertRaisesRegex(agreement.AgreementError, "已提交"):
            agreement.submit_review(self.root, "case-1", raw)

    def test_stale_content_hash_is_rejected(self):
        raw = submission(self.root, "alice", ["confirm", "confirm"])
        raw["annotation_content_sha256"] = "0" * 64
        with self.assertRaisesRegex(agreement.AgreementError, "内容哈希"):
            agreement.submit_review(self.root, "case-1", raw)

    def test_conflict_blocks_adjudication(self):
        agreement.submit_review(
            self.root, "case-1", submission(self.root, "alice", ["confirm", "confirm"])
        )
        agreement.submit_review(
            self.root, "case-1", submission(self.root, "bob", ["confirm", "reject"])
        )
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertFalse(report["passed"])
        self.assertEqual(report["events"][1]["status"], "conflict")
        with self.assertRaisesRegex(agreement.AgreementError, "门槛"):
            agreement.build_adjudication(self.root, "case-1")

    def test_majority_correction_is_adjudicated_and_applied(self):
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "correct"]),
            )
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertTrue(report["passed"])
        self.assertEqual(report["events"][1]["status"], "unanimous")
        self.assertAlmostEqual(report["events"][1]["adjudicated_timestamp_s"], 1.6)
        result = review.apply_adjudication(self.root, "case-1")
        self.assertTrue(result["gold_eligible"])
        dataset = benchmark.load_dataset(self.root)
        spec = dataset["cases"][0]["annotation"]
        self.assertEqual(spec["events"][1]["timestamp_s"], 1.6)
        self.assertEqual(spec["review"]["reviewer_id"], "adjudication")
        self.assertTrue(spec["review"]["gold_eligible"])

    def test_insufficient_reviewers_blocks_gold(self):
        agreement.submit_review(
            self.root, "case-1", submission(self.root, "alice", ["confirm", "confirm"])
        )
        report = agreement.compute_agreement(self.root, "case-1", min_reviewers=2)
        self.assertFalse(report["passed"])
        with self.assertRaises(agreement.AgreementError):
            review.apply_adjudication(self.root, "case-1")

    def test_forbidden_event_split_is_conflict(self):
        agreement.submit_review(
            self.root,
            "case-1",
            submission(
                self.root, "alice", ["confirm", "confirm"], forbidden=["error_dialog"]
            ),
        )
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "bob", ["confirm", "confirm"], forbidden=[]),
        )
        report = agreement.compute_agreement(self.root, "case-1", min_agreement=0.8)
        self.assertFalse(report["passed"])
        self.assertEqual(report["forbidden_events"][0]["status"], "conflict")

    def test_event_order_mismatch_is_rejected(self):
        raw = submission(self.root, "alice", ["confirm", "confirm"])
        raw["events"].reverse()
        with self.assertRaisesRegex(agreement.AgreementError, "顺序"):
            agreement.submit_review(self.root, "case-1", raw)

    def test_unanimous_rejection_removes_event_during_adjudication(self):
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "reject"]),
            )
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertTrue(report["passed"])
        self.assertEqual(report["events"][1]["status"], "rejected")
        result = review.apply_adjudication(self.root, "case-1")
        self.assertTrue(result["gold_eligible"])
        events = benchmark.load_dataset(self.root)["cases"][0]["annotation"]["events"]
        self.assertEqual([row["name"] for row in events], ["start"])

    def test_majority_acceptance_is_not_vetoed_by_minority_rejection(self):
        for reviewer, decision in (
            ("alice", "confirm"),
            ("bob", "confirm"),
            ("carol", "reject"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", decision]),
            )
        report = agreement.compute_agreement(self.root, "case-1", min_agreement=0.6)
        self.assertTrue(report["passed"])
        self.assertEqual(report["events"][1]["status"], "majority")

    def test_dry_run_detects_annotation_change_after_scoring(self):
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
            )
        original = agreement.compute_agreement

        def score_then_change(*args, **kwargs):
            report = original(*args, **kwargs)
            path = self.root / "case.json"
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["title"] = "算分后修改"
            path.write_text(json.dumps(raw), encoding="utf-8")
            return report

        with patch.object(
            agreement, "compute_agreement", side_effect=score_then_change
        ):
            with self.assertRaisesRegex(agreement.AgreementError, "发生变化"):
                agreement.build_adjudication(self.root, "case-1")

    def test_majority_rejection_adjudicates_without_unanimity(self):
        for reviewer, decision in (
            ("alice", "reject"),
            ("bob", "reject"),
            ("carol", "confirm"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", decision]),
            )
        report = agreement.compute_agreement(self.root, "case-1", min_agreement=0.6)
        self.assertTrue(report["passed"])
        self.assertEqual(report["events"][1]["status"], "rejected")
        review.apply_adjudication(self.root, "case-1", min_agreement=0.6)
        events = benchmark.load_dataset(self.root)["cases"][0]["annotation"]["events"]
        self.assertEqual([row["name"] for row in events], ["start"])

    def test_forbidden_tie_is_conflict_even_at_low_threshold(self):
        agreement.submit_review(
            self.root,
            "case-1",
            submission(
                self.root, "alice", ["confirm", "confirm"], forbidden=["error_dialog"]
            ),
        )
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "bob", ["confirm", "confirm"], forbidden=[]),
        )
        report = agreement.compute_agreement(self.root, "case-1", min_agreement=0.6)
        self.assertFalse(report["passed"])
        self.assertEqual(report["forbidden_events"][0]["status"], "conflict")

    def test_unrelated_case_change_does_not_invalidate_reviews(self):
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        media = self.root / "clip2.mp4"
        media.write_bytes(b"media-2")
        annotation = {
            "schema_version": "video-events-v1",
            "id": "annotation-2",
            "title": "第二用例",
            "annotation_kind": "model_assisted",
            "media_sha256": benchmark.sha256_file(media),
            "duration_s": 3.0,
            "events": [],
        }
        (self.root / "case2.json").write_text(json.dumps(annotation), encoding="utf-8")
        manifest["cases"].append(
            {
                "id": "case-2",
                "media": media.name,
                "annotation": "case2.json",
                "media_sha256": benchmark.sha256_file(media),
            }
        )
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
            )
        second_path = self.root / "case2.json"
        second = json.loads(second_path.read_text(encoding="utf-8"))
        second["title"] = "第二用例已修改"
        second_path.write_text(json.dumps(second), encoding="utf-8")
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertEqual(report["reviewer_count"], 2)
        self.assertTrue(report["passed"])

    def test_duplicate_normalized_names_keep_per_event_metadata(self):
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["events"] = [
            {
                "name": "Start Game",
                "timestamp_s": 0.5,
                "tolerance_s": 0.25,
                "required": True,
                "min_confidence": 0.9,
                "custom": "keep-me",
            },
            {
                "name": "start_game",
                "timestamp_s": 1.5,
                "tolerance_s": 0.5,
                "required": False,
                "min_confidence": 0.1,
            },
        ]
        raw["review"] = {
            "status": "unreviewed",
            "reviewer_id": "",
            "reviewed_at": "",
            "reviewed_content_sha256": "",
            "review_notes": "",
        }
        path.write_text(json.dumps(raw), encoding="utf-8")
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "correct"]),
            )
        candidate = agreement.build_adjudication(self.root, "case-1")
        self.assertTrue(candidate["report"]["passed"])
        self.assertEqual(candidate["candidate"]["review"]["status"], "approved")
        self.assertTrue(
            video_events.validate_annotation(candidate["candidate"])["review"][
                "gold_eligible"
            ]
        )
        self.assertEqual(candidate["events"][0]["required"], True)
        self.assertEqual(candidate["events"][0]["min_confidence"], 0.9)
        self.assertEqual(candidate["events"][1]["required"], False)
        self.assertEqual(candidate["events"][1]["min_confidence"], 0.1)
        self.assertEqual(candidate["events"][0]["custom"], "keep-me")
        review.apply_adjudication(self.root, "case-1")
        stored = json.loads((self.root / "case.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["events"][0]["name"], "Start Game")
        self.assertEqual(stored["events"][0]["custom"], "keep-me")
        self.assertEqual(stored["events"][1]["required"], False)

    def test_media_change_allows_same_reviewer_to_submit_new_round(self):
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
            )
        media = self.root / "clip.mp4"
        media.write_bytes(b"new-media")
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media_sha256"] = benchmark.sha256_file(media)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        annotation_path = self.root / "case.json"
        annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
        annotation["media_sha256"] = benchmark.sha256_file(media)
        annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "alice", ["confirm", "confirm"]),
        )
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertEqual(report["reviewer_count"], 1)

    def test_empty_event_case_adjudicates_without_crash(self):
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["events"] = []
        path.write_text(json.dumps(raw), encoding="utf-8")
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, []),
            )
        candidate = agreement.build_adjudication(self.root, "case-1")
        self.assertIn("n/a", candidate["notes"])
        self.assertEqual(candidate["events"], [])
        result = review.apply_adjudication(self.root, "case-1")
        self.assertTrue(result["gold_eligible"])

    def test_synthetic_adjudication_never_becomes_gold(self):
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["annotation_kind"] = "synthetic"
        path.write_text(json.dumps(raw), encoding="utf-8")
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
            )
        report = agreement.compute_agreement(self.root, "case-1")
        self.assertTrue(report["passed"])
        self.assertFalse(report["gold_eligible"])
        result = review.apply_adjudication(self.root, "case-1")
        self.assertTrue(result["agreement"]["passed"])
        self.assertFalse(result["gold_eligible"])

    def test_cli_submit_agreement_and_adjudicate_apply(self):
        raw = submission(self.root, "alice", ["confirm", "confirm"])
        input_path = Path(self.tmp.name) / "review.json"
        input_path.write_text(json.dumps(raw), encoding="utf-8")
        with patch("builtins.print"):
            self.assertEqual(
                review.main(
                    [
                        "--dataset",
                        str(self.root),
                        "submit",
                        "--case",
                        "case-1",
                        "--reviewer",
                        "alice",
                        "--input",
                        str(input_path),
                    ]
                ),
                0,
            )
        raw["reviewer_id"] = "bob"
        raw["submitted_at"] = "2026-11-30T12:01:00Z"
        input_path.write_text(json.dumps(raw), encoding="utf-8")
        with patch("builtins.print"):
            self.assertEqual(
                review.main(
                    [
                        "--dataset",
                        str(self.root),
                        "submit",
                        "--case",
                        "case-1",
                        "--reviewer",
                        "bob",
                        "--input",
                        str(input_path),
                    ]
                ),
                0,
            )
            self.assertEqual(
                review.main(
                    ["--dataset", str(self.root), "agreement", "--case", "case-1"]
                ),
                0,
            )
            self.assertEqual(
                review.main(
                    [
                        "--dataset",
                        str(self.root),
                        "adjudicate",
                        "--case",
                        "case-1",
                        "--apply",
                    ]
                ),
                0,
            )
        self.assertTrue(
            benchmark.load_dataset(self.root)["cases"][0]["annotation"]["review"][
                "gold_eligible"
            ]
        )


if __name__ == "__main__":
    unittest.main()
