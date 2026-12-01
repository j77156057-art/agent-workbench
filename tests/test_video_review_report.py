import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_annotation_review as review
from agent_runtime import video_event_benchmark as benchmark
from agent_runtime import video_review_agreement as agreement
from agent_runtime import video_review_report as report_module
from agent_runtime import video_review_rounds as rounds
from tests.test_video_review_agreement import make_dataset, submission


class VideoReviewReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-report-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.output = Path(self.tmp.name) / "report"
        self.addCleanup(self.tmp.cleanup)

    def adjudicate(self):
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

    def test_report_summarizes_gold_rounds_and_reliability(self):
        round_data = rounds.create_round(
            self.root, "case-1", ["alice", "bob", "carol"], min_agreement=0.6
        )
        for reviewer in ("alice", "bob", "carol"):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", "correct"]),
                round_id=round_data["round_id"],
            )
        review.apply_adjudication(
            self.root, "case-1", min_agreement=0.6, round_id=round_data["round_id"]
        )
        report = report_module.build_report(self.root, self.output)
        self.assertEqual(report["summary"]["cases"], 1)
        self.assertEqual(report["summary"]["gold_cases"], 1)
        self.assertEqual(report["summary"]["submissions"], 3)
        self.assertEqual(report["summary"]["reviewers"], 3)
        self.assertEqual(
            report["cases"][0]["rounds"][0]["round_id"], round_data["round_id"]
        )
        scoped_output = Path(self.tmp.name) / "scoped-report"
        scoped = report_module.build_report(
            self.root, scoped_output, round_id=round_data["round_id"]
        )
        self.assertTrue(scoped["cases"][0]["rounds"][0]["stale_after_adjudication"])
        self.assertTrue((scoped_output / "report.json").is_file())
        self.assertTrue((self.output / "report.json").is_file())
        self.assertTrue((self.output / "index.html").is_file())

    def test_report_rejects_round_stale_for_non_adjudication_change(self):
        round_data = rounds.create_round(self.root, "case-1", ["alice", "bob"])
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["title"] = "轮次后修改"
        path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(rounds.RoundError):
            report_module.build_report(
                self.root, self.output, round_id=round_data["round_id"]
            )
        self.assertFalse(self.output.exists())

    def test_report_escapes_titles_and_has_no_external_assets(self):
        path = self.root / "case.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["title"] = "<script>alert(1)</script>"
        path.write_text(json.dumps(raw), encoding="utf-8")
        report_module.build_report(self.root, self.output)
        page = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)

    def test_existing_output_is_not_overwritten(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(report_module.ReportError, "已存在"):
            report_module.build_report(self.root, self.output)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_report_loads_dataset_once_for_analysis_and_once_for_rounds(self):
        with (
            patch.object(
                report_module, "load_dataset", wraps=report_module.load_dataset
            ) as report_load,
            patch.object(
                rounds, "load_dataset", wraps=rounds.load_dataset
            ) as rounds_load,
        ):
            report_module.build_report(self.root, self.output)
        self.assertEqual(report_load.call_count, 1)
        self.assertEqual(rounds_load.call_count, 1)

    def test_round_scope_excludes_unrelated_cases(self):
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
        round_data = rounds.create_round(self.root, "case-1", ["alice", "bob"])
        report = report_module.build_report(
            self.root, self.output, round_id=round_data["round_id"]
        )
        self.assertEqual([case["case_id"] for case in report["cases"]], ["case-1"])
        self.assertEqual(report["summary"]["cases"], 1)

    def test_cli_report_is_read_only(self):
        self.adjudicate()
        before = (self.root / "case.json").read_bytes()
        with patch("builtins.print"):
            code = review.main(
                ["--dataset", str(self.root), "report", "--output", str(self.output)]
            )
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "case.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
