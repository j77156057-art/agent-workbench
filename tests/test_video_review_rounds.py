import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_annotation_review as review
from agent_runtime import video_review_agreement as agreement
from agent_runtime import video_review_rounds as rounds
from tests.test_video_review_agreement import make_dataset, submission


class VideoReviewRoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-rounds-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.addCleanup(self.tmp.cleanup)

    def create_round(self, reviewers=("alice", "bob")):
        return rounds.create_round(
            self.root,
            "case-1",
            list(reviewers),
            min_reviewers=2,
            min_agreement=0.8,
            created_by="admin",
        )

    def test_create_and_list_round(self):
        created = self.create_round()
        self.assertEqual(created["status"], "open")
        self.assertEqual(created["assigned_reviewers"], ["alice", "bob"])
        listed = rounds.list_rounds(self.root, case_id="case-1")
        self.assertEqual([row["round_id"] for row in listed], [created["round_id"]])
        self.assertEqual(
            rounds.get_round(self.root, created["round_id"])["case_id"], "case-1"
        )

    def test_only_assigned_reviewers_can_submit(self):
        round_data = self.create_round()
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "alice", ["confirm", "confirm"]),
            round_id=round_data["round_id"],
        )
        with self.assertRaisesRegex(agreement.AgreementError, "指派名单"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, "carol", ["confirm", "confirm"]),
                round_id=round_data["round_id"],
            )

    def test_round_and_ad_hoc_submissions_are_isolated(self):
        round_data = self.create_round()
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "alice", ["confirm", "confirm"]),
            round_id=round_data["round_id"],
        )
        agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "alice", ["confirm", "reject"]),
        )
        ad_hoc = agreement.compute_agreement(self.root, "case-1")
        scoped = agreement.compute_agreement(
            self.root, "case-1", round_id=round_data["round_id"]
        )
        self.assertEqual(ad_hoc["reviewer_count"], 1)
        self.assertEqual(scoped["reviewer_count"], 1)
        self.assertEqual(scoped["round_id"], round_data["round_id"])
        self.assertEqual(ad_hoc["round_id"], "ad-hoc")

    def test_closed_round_blocks_new_votes_but_keeps_agreement(self):
        round_data = self.create_round()
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
                round_id=round_data["round_id"],
            )
        rounds.close_round(self.root, round_data["round_id"])
        with self.assertRaisesRegex(rounds.RoundError, "已关闭"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, "alice", ["confirm", "confirm"]),
                round_id=round_data["round_id"],
            )
        report = agreement.compute_agreement(
            self.root, "case-1", round_id=round_data["round_id"]
        )
        self.assertTrue(report["passed"])
        result = review.apply_adjudication(
            self.root, "case-1", round_id=round_data["round_id"]
        )
        self.assertTrue(result["gold_eligible"])

    def test_stale_round_is_rejected_after_annotation_change(self):
        round_data = self.create_round()
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["title"] = "轮次创建后修改"
        path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaisesRegex(rounds.RoundError, "不匹配"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, "alice", ["confirm", "confirm"]),
                round_id=round_data["round_id"],
            )

    def test_round_thresholds_cannot_be_lowered_by_caller(self):
        round_data = rounds.create_round(
            self.root,
            "case-1",
            ["alice", "bob", "carol"],
            min_reviewers=3,
            min_agreement=1.0,
        )
        for reviewer in ("alice", "bob"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "confirm"]),
                round_id=round_data["round_id"],
            )
        report = agreement.compute_agreement(
            self.root,
            "case-1",
            min_reviewers=2,
            min_agreement=0.6,
            round_id=round_data["round_id"],
        )
        self.assertEqual(report["min_reviewers"], 3)
        self.assertEqual(report["min_agreement"], 1.0)
        self.assertFalse(report["passed"])

    def test_legacy_double_directory_ballot_still_blocks_duplicate(self):
        submitted = agreement.submit_review(
            self.root,
            "case-1",
            submission(self.root, "alice", ["confirm", "confirm"]),
        )
        source = Path(submitted["file"])
        base = self.root / "independent-reviews"
        legacy = base / "independent-reviews" / source.parent.name
        legacy.mkdir(parents=True)
        shutil.move(str(source), str(legacy / source.name))
        with self.assertRaisesRegex(agreement.AgreementError, "已提交"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, "alice", ["confirm", "confirm"]),
            )

    def test_submissions_root_rejects_symlink_ancestor(self):
        import os

        if os.name == "nt":
            self.skipTest("POSIX 符号链接")
        external = Path(self.tmp.name) / "external"
        external.mkdir()
        link = Path(self.tmp.name) / "linked"
        link.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(rounds.RoundError, "符号链接"):
            rounds.resolve_submissions_root(self.root, link / "reviews")

    def test_cli_round_create_and_list(self):
        with patch("builtins.print"):
            self.assertEqual(
                review.main(
                    [
                        "--dataset",
                        str(self.root),
                        "round-create",
                        "--case",
                        "case-1",
                        "--reviewers",
                        "alice,bob",
                    ]
                ),
                0,
            )
            self.assertEqual(
                review.main(
                    ["--dataset", str(self.root), "round-list", "--case", "case-1"]
                ),
                0,
            )
        self.assertEqual(len(rounds.list_rounds(self.root)), 1)


if __name__ == "__main__":
    unittest.main()
