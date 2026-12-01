import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_annotation_review as review
from agent_runtime import video_review_agreement as agreement
from agent_runtime import video_review_reliability as reliability
from agent_runtime import video_review_rounds as rounds
from tests.test_video_review_agreement import make_dataset, submission


class VideoReviewReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-reliability-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.addCleanup(self.tmp.cleanup)

    def adjudicate_three_reviewers(self):
        for reviewer, jump in (
            ("alice", "confirm"),
            ("bob", "confirm"),
            ("carol", "reject"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", jump]),
            )
        review.apply_adjudication(self.root, "case-1", min_agreement=0.6)

    def test_reliability_compares_ballots_to_adjudicated_gold(self):
        self.adjudicate_three_reviewers()
        report = reliability.compute_reliability(self.root, "case-1")
        self.assertEqual(report["submission_count"], 3)
        rows = {row["reviewer_id"]: row for row in report["reviewers"]}
        self.assertEqual(rows["alice"]["confusion"]["true_accept"], 2)
        self.assertEqual(rows["alice"]["f1"], 1.0)
        self.assertEqual(rows["carol"]["confusion"]["false_reject"], 1)
        self.assertEqual(rows["carol"]["false_reject_rate"], 1.0)
        self.assertEqual(rows["carol"]["snapshot_ballots"], 1)
        self.assertIsNotNone(rows["carol"]["accuracy_wilson_95"])
        self.assertEqual(rows["carol"]["false_reject_rate_wilson_95"]["upper"], 1.0)
        self.assertTrue(report["self_inclusion_possible"])

    def test_round_filter_limits_reliability(self):
        self.adjudicate_three_reviewers()
        report = reliability.compute_reliability(self.root, "case-1", round_id="ad-hoc")
        self.assertEqual(report["round_id"], "ad-hoc")
        self.assertEqual(report["submission_count"], 3)
        with self.assertRaises(rounds.RoundError):
            reliability.compute_reliability(self.root, "case-1", round_id="0" * 32)

    def test_leave_one_out_removes_self_vote_from_temporary_gold(self):
        for reviewer, jump in (
            ("alice", "confirm"),
            ("bob", "confirm"),
            ("carol", "confirm"),
            ("dave", "reject"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", jump]),
            )
        review.apply_adjudication(self.root, "case-1", min_agreement=0.6)
        report = reliability.compute_reliability(
            self.root,
            "case-1",
            leave_one_out=True,
            min_agreement=0.6,
        )
        rows = {row["reviewer_id"]: row for row in report["reviewers"]}
        self.assertTrue(rows["dave"]["leave_one_out"]["available"])
        self.assertEqual(rows["dave"]["leave_one_out"]["confusion"]["false_reject"], 1)
        self.assertEqual(rows["alice"]["leave_one_out"]["confusion"]["true_accept"], 2)

    def test_leave_one_out_excludes_self_from_majority(self):
        review.apply_review(self.root, "case-1", "approve", "admin")
        for reviewer, jump in (
            ("alice", "confirm"),
            ("bob", "confirm"),
            ("carol", "reject"),
            ("dave", "reject"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", jump]),
            )
        report = reliability.compute_reliability(
            self.root,
            "case-1",
            leave_one_out=True,
            min_agreement=0.6,
        )
        rows = {row["reviewer_id"]: row for row in report["reviewers"]}
        self.assertEqual(rows["alice"]["leave_one_out"]["confusion"]["false_accept"], 1)

    def test_leave_one_out_needs_three_reviewers(self):
        review.apply_review(self.root, "case-1", "approve", "admin")
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
            )
        report = reliability.compute_reliability(
            self.root, "case-1", leave_one_out=True
        )
        self.assertTrue(
            all(
                row["leave_one_out"]["available"] is False
                for row in report["reviewers"]
            )
        )

    def test_leave_one_out_unresolved_majority_is_unavailable(self):
        review.apply_review(self.root, "case-1", "approve", "admin")
        for reviewer, decisions in (
            ("alice", ["confirm", "confirm"]),
            ("bob", ["reject", "reject"]),
            ("carol", ["confirm", "confirm"]),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, decisions),
            )
        report = reliability.compute_reliability(
            self.root,
            "case-1",
            leave_one_out=True,
            min_agreement=0.6,
        )
        rows = {row["reviewer_id"]: row for row in report["reviewers"]}
        self.assertFalse(rows["alice"]["leave_one_out"]["available"])
        self.assertIn("reason", rows["alice"]["leave_one_out"])

    def test_leave_one_out_inherits_round_agreement_threshold(self):
        review.apply_review(self.root, "case-1", "approve", "admin")
        round_data = rounds.create_round(
            self.root,
            "case-1",
            ["alice", "bob", "carol", "dave"],
            min_agreement=0.9,
        )
        for reviewer, jump in (
            ("alice", "confirm"),
            ("bob", "confirm"),
            ("carol", "reject"),
            ("dave", "reject"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", jump]),
                round_id=round_data["round_id"],
            )
        report = reliability.compute_reliability(
            self.root,
            "case-1",
            round_id=round_data["round_id"],
            leave_one_out=True,
            min_agreement=0.51,
        )
        self.assertEqual(report["min_agreement"], 0.9)
        rows = {row["reviewer_id"]: row for row in report["reviewers"]}
        self.assertEqual(rows["carol"]["leave_one_out"]["unresolved"], 1)

    def test_stale_round_is_rejected_unless_adjudicated(self):
        round_data = rounds.create_round(self.root, "case-1", ["alice", "bob"])
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["title"] = "轮次后修改"
        path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(rounds.RoundError):
            reliability.compute_reliability(
                self.root, "case-1", round_id=round_data["round_id"]
            )

    def test_readonly_reliability_does_not_repair_torn_ledger(self):
        self.adjudicate_three_reviewers()
        ledger = self.root / "annotation-reviews.jsonl"
        with open(ledger, "ab") as handle:
            handle.write(b'{"phase":')
        before = ledger.read_bytes()
        reliability.compute_reliability(self.root, "case-1")
        self.assertEqual(ledger.read_bytes(), before)

    def test_added_gold_event_counts_as_miss(self):
        self.adjudicate_three_reviewers()
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["events"].append(
            {"name": "new_event", "timestamp_s": 2.5, "tolerance_s": 0.5}
        )
        path.write_text(json.dumps(raw), encoding="utf-8")
        report = reliability.compute_reliability(self.root, "case-1")
        alice = next(
            row for row in report["reviewers"] if row["reviewer_id"] == "alice"
        )
        self.assertEqual(alice["confusion"]["false_reject"], 1)
        self.assertAlmostEqual(alice["recall"], 2 / 3)

    def test_zero_submission_assigned_reviewer_is_reported(self):
        round_data = rounds.create_round(self.root, "case-1", ["alice", "bob"])
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "alice", ["confirm", "confirm"]),
            round_id=round_data["round_id"],
        )
        report = reliability.compute_reliability(self.root, "case-1")
        rows = {row["reviewer_id"]: row for row in report["reviewers"]}
        self.assertEqual(rows["bob"]["ballots"], 0)
        self.assertEqual(rows["bob"]["assignment_completion_rate"], 0.0)
        self.assertEqual(rows["alice"]["assignment_completion_rate"], 1.0)

    def test_duplicate_names_use_timestamp_disambiguation(self):
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["events"] = [
            {"name": "Start Game", "timestamp_s": 0.5, "tolerance_s": 0.25},
            {"name": "start_game", "timestamp_s": 1.5, "tolerance_s": 0.5},
        ]
        path.write_text(json.dumps(raw), encoding="utf-8")
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
            )
        review.apply_adjudication(self.root, "case-1")
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["events"].insert(
            1, {"name": "start_game", "timestamp_s": 1.0, "tolerance_s": 0.25}
        )
        path.write_text(json.dumps(raw), encoding="utf-8")
        report = reliability.compute_reliability(self.root, "case-1")
        alice = next(
            row for row in report["reviewers"] if row["reviewer_id"] == "alice"
        )
        self.assertEqual(alice["timestamp_mae_s"], 0.0)
        self.assertEqual(alice["confusion"]["false_reject"], 1)

    def test_cli_reliability_is_read_only(self):
        self.adjudicate_three_reviewers()
        before = (self.root / "case.json").read_bytes()
        with patch("builtins.print"):
            code = review.main(
                ["--dataset", str(self.root), "reliability", "--case", "case-1"]
            )
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "case.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
