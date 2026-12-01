import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_event_benchmark as benchmark
from agent_runtime import video_events


def evaluation(tp=1, fp=0, fn=0, status=None):
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    status = status or ("passed" if fp == 0 and fn == 0 else "failed")
    return {
        "status": status,
        "passed": status == "passed",
        "metrics": {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
        },
    }


def make_dataset(root, case_ids=("a", "b"), thresholds=None):
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    for case_id in case_ids:
        media = root / f"{case_id}.mp4"
        media.write_bytes(b"fake-media")
        annotation = {
            "schema_version": "video-events-v1",
            "id": f"annotation-{case_id}",
            "title": case_id,
            "duration_s": 1.0,
            "events": [{"name": "start", "timestamp_s": 0.2}],
        }
        annotation_path = root / f"{case_id}.json"
        annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
        rows.append(
            {
                "id": case_id,
                "media": media.name,
                "annotation": annotation_path.name,
                "media_sha256": benchmark.sha256_file(media),
            }
        )
    manifest = {
        "schema_version": benchmark.DATASET_SCHEMA_VERSION,
        "id": "dataset-v1",
        "version": "1",
        "cases": rows,
        "thresholds": {} if thresholds is None else thresholds,
    }
    (root / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def approve_dataset(root):
    manifest_path = root / "dataset.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for row in manifest["cases"]:
        annotation_path = root / row["annotation"]
        annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
        annotation["annotation_kind"] = "model_assisted"
        content_hash = video_events.validate_annotation(annotation)["review"][
            "content_sha256"
        ]
        annotation.update(
            review_status="approved",
            reviewer_id="reviewer-1",
            reviewed_at="2026-11-29T12:00:00Z",
            reviewed_content_sha256=content_hash,
        )
        annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


class VideoEventBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-benchmark-")
        self.root = Path(self.tmp.name) / "dataset"
        self.addCleanup(self.tmp.cleanup)

    def test_load_dataset_validates_paths_and_hashes(self):
        make_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        self.assertEqual(dataset["id"], "dataset-v1")
        self.assertEqual(len(dataset["cases"]), 2)
        self.assertEqual(len(dataset["manifest_hash"]), 64)
        self.assertTrue(dataset["cases"][0]["media_path"].is_file())

    def test_real_workbench_seed_dataset_loads_with_verified_media(self):
        root = Path(__file__).parent / "fixtures" / "video-events" / "real_workbench"
        dataset = benchmark.load_dataset(root)
        self.assertEqual(dataset["version"], "4")
        self.assertEqual(len(dataset["cases"]), 3)
        self.assertEqual(
            [len(case["annotation"]["events"]) for case in dataset["cases"]], [2, 6, 0]
        )
        intervals = []
        for case in dataset["cases"]:
            self.assertEqual(case["annotation"]["annotation_kind"], "model_assisted")
            self.assertEqual(case["annotation"]["media_sha256"], case["media_sha256"])
            intervals.append((case["source"]["start_s"], case["source"]["end_s"]))
        self.assertEqual(intervals, [(0.0, 20.0), (20.0, 41.0), (41.0, 61.75)])
        chat_stamps = {
            row["name"]: row["timestamp_s"]
            for row in dataset["cases"][0]["annotation"]["events"]
        }
        self.assertEqual(chat_stamps["workflow_graph_open"], 17.5)
        reload_stamps = {
            row["name"]: row["timestamp_s"]
            for row in dataset["cases"][1]["annotation"]["events"]
        }
        self.assertEqual(reload_stamps["action_menu_closed"], 11.17)
        self.assertEqual(reload_stamps["workflow_graph_restored"], 12.67)
        self.assertEqual(reload_stamps["node_properties_open"], 12.75)
        source_annotation = video_events.load_annotation(
            (root / "events.json").read_text(encoding="utf-8-sig")
        )
        source_stamps = {
            row["name"]: row["timestamp_s"] for row in source_annotation["events"]
        }
        self.assertEqual(source_stamps["workflow_graph_open"], 17.5)
        self.assertEqual(source_stamps["workflow_graph_restored"], 32.67)
        self.assertEqual(source_stamps["node_properties_open"], 32.75)
        quality = benchmark._annotation_quality(dataset)
        self.assertFalse(quality["gold_eligible"])
        self.assertEqual(quality["model_assisted_cases"], 3)
        self.assertEqual(quality["gold_eligible_cases"], 0)
        with self.assertRaisesRegex(benchmark.BaselineError, "人工审核"):
            benchmark.require_gold_dataset(dataset)

    def test_source_provenance_blocks_overlap_hash_and_duration_drift(self):
        make_dataset(self.root)
        source = self.root / "source.mp4"
        source.write_bytes(b"source-media")
        source_hash = benchmark.sha256_file(source)
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["allow_source_overlap"] = False
        for row, start, end in zip(manifest["cases"], (0.0, 1.0), (1.0, 2.0)):
            row["source"] = {
                "media": "source.mp4",
                "sha256": source_hash,
                "start_s": start,
                "end_s": end,
            }
        path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(len(benchmark.load_dataset(self.root)["cases"]), 2)

        manifest["cases"][1]["source"]["start_s"] = 0.5
        manifest["cases"][1]["source"]["end_s"] = 1.5
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "重叠"):
            benchmark.load_dataset(self.root)

        source_copy = self.root / "source-copy.mp4"
        source_copy.write_bytes(b"source-media")
        manifest["cases"][1]["source"]["media"] = source_copy.name
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "重叠"):
            benchmark.load_dataset(self.root)

        manifest["cases"][1]["source"]["media"] = source.name
        manifest["cases"][1]["source"]["start_s"] = 1.0
        manifest["cases"][1]["source"]["end_s"] = 2.0
        manifest["cases"][1]["source"]["sha256"] = "0" * 64
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "源媒体不一致"):
            benchmark.load_dataset(self.root)

        manifest["cases"][1]["source"]["sha256"] = source_hash
        manifest["cases"][1]["source"]["end_s"] = 3.0
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "时长不一致"):
            benchmark.load_dataset(self.root)

        manifest["cases"][1]["source"]["start_s"] = 1.0
        manifest["cases"][1]["source"]["end_s"] = True
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "起止时间"):
            benchmark.load_dataset(self.root)

    def test_source_overlap_detected_across_interleaved_hashes(self):
        make_dataset(self.root, case_ids=("a1", "b", "a2"))
        source_a = self.root / "source-a.mp4"
        source_b = self.root / "source-b.mp4"
        source_a.write_bytes(b"source-a")
        source_b.write_bytes(b"source-b")
        hash_a = benchmark.sha256_file(source_a)
        hash_b = benchmark.sha256_file(source_b)
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["allow_source_overlap"] = False
        intervals = [
            ("source-a.mp4", hash_a, 0.0, 1.0),
            ("source-b.mp4", hash_b, 0.25, 1.25),
            ("source-a.mp4", hash_a, 0.9999999995, 1.9999999995),
        ]
        for row, (media, digest, start, end) in zip(manifest["cases"], intervals):
            row["source"] = {
                "media": media,
                "sha256": digest,
                "start_s": start,
                "end_s": end,
            }
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "重叠"):
            benchmark.load_dataset(self.root)

    def test_source_timestamps_reject_numeric_strings(self):
        make_dataset(self.root)
        source = self.root / "source.mp4"
        source.write_bytes(b"source-media")
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["source"] = {
            "media": source.name,
            "sha256": benchmark.sha256_file(source),
            "start_s": "0",
            "end_s": "1",
        }
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "起止时间"):
            benchmark.load_dataset(self.root)
        manifest["cases"][0]["source"].update(
            start_s=0, end_s=1, sha256=int(benchmark.sha256_file(source), 16)
        )
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "sha256"):
            benchmark.load_dataset(self.root)

    def test_empty_dataset_and_duplicate_case_ids_are_rejected(self):
        make_dataset(self.root, case_ids=())
        with self.assertRaises(benchmark.DatasetError):
            benchmark.load_dataset(self.root)
        make_dataset(self.root)
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][1]["id"] = manifest["cases"][0]["id"]
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "重复"):
            benchmark.load_dataset(self.root)

    def test_relative_paths_cannot_escape_dataset(self):
        make_dataset(self.root)
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = "../outside.mp4"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "越出"):
            benchmark.load_dataset(self.root)

    def test_media_hash_mismatch_is_rejected(self):
        make_dataset(self.root)
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media_sha256"] = "0" * 64
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "不匹配"):
            benchmark.load_dataset(self.root)

    def test_annotation_media_hash_mismatch_is_rejected(self):
        make_dataset(self.root)
        annotation_path = self.root / "a.json"
        annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
        annotation["media_sha256"] = "0" * 64
        annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "标注中的"):
            benchmark.load_dataset(self.root)

    def test_threshold_boundaries_are_validated(self):
        make_dataset(self.root, thresholds={"min_f1": 1.1})
        with self.assertRaisesRegex(benchmark.DatasetError, "0 到 1"):
            benchmark.load_dataset(self.root)
        for value in ([], False, 0):
            with self.subTest(value=value):
                make_dataset(self.root, thresholds=value)
                with self.assertRaisesRegex(benchmark.DatasetError, "thresholds"):
                    benchmark.load_dataset(self.root)

    def test_media_hash_is_required(self):
        make_dataset(self.root)
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0].pop("media_sha256")
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "64 位"):
            benchmark.load_dataset(self.root)

    def test_dataset_fingerprint_changes_when_annotation_changes(self):
        make_dataset(self.root, case_ids=("a",))
        first = benchmark.load_dataset(self.root)
        annotation_path = self.root / "a.json"
        annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
        annotation["title"] = "更新后的人工标注"
        annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
        second = benchmark.load_dataset(self.root)
        self.assertNotEqual(first["dataset_hash"], second["dataset_hash"])

    def test_subtitle_file_is_loaded_and_changes_dataset_fingerprint(self):
        make_dataset(self.root, case_ids=("a",))
        subtitle = self.root / "a.srt"
        subtitle.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n开始游戏\n", encoding="utf-8"
        )
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"][0]["subtitles"] = "a.srt"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        first = benchmark.load_dataset(self.root)
        self.assertEqual(first["cases"][0]["cues"][0]["text"], "开始游戏")
        subtitle.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n角色跳跃\n", encoding="utf-8"
        )
        second = benchmark.load_dataset(self.root)
        self.assertNotEqual(first["dataset_hash"], second["dataset_hash"])

    def test_invalid_subtitle_file_is_rejected(self):
        make_dataset(self.root, case_ids=("a",))
        subtitle = self.root / "a.srt"
        subtitle.write_text("没有时间轴", encoding="utf-8")
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"][0]["subtitles"] = "a.srt"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.DatasetError, "有效时间轴"):
            benchmark.load_dataset(self.root)

    def test_run_case_passes_subtitles_to_analyzer(self):
        make_dataset(self.root, case_ids=("a",))
        case = benchmark.load_dataset(self.root)["cases"][0]
        case["cues"] = [{"start": 0.0, "end": 1.0, "text": "开始"}]
        seen = []

        def analyzer(_media, _annotation, **kwargs):
            seen.extend(kwargs.get("subtitles") or [])
            return evaluation()

        result = benchmark.run_case(case, analyzer)
        self.assertEqual(result["subtitle_cue_count"], 1)
        self.assertEqual(seen[0]["text"], "开始")

    def test_default_analyzer_forwards_subtitles_to_vision(self):
        from PIL import Image

        frame = Image.new("RGB", (8, 8), "red")
        annotation = {
            "schema_version": "video-events-v1",
            "id": "a",
            "title": "a",
            "duration_s": 1.0,
            "events": [{"name": "start", "timestamp_s": 0.2}],
        }
        timeline = {
            "status": "passed",
            "passed": True,
            "events": [
                {
                    "timestamp": 0.2,
                    "event": "start",
                    "confidence": 0.9,
                    "evidence": "menu",
                }
            ],
        }
        cues = [{"start": 0.0, "end": 1.0, "text": "开始"}]
        with (
            patch(
                "asset_gen.extract_keyframes",
                return_value=([frame], {"timestamps": [0.2], "duration": 1.0}),
            ),
            patch(
                "agent_runtime.vision.analyze_video_keyframes",
                return_value=(
                    None,
                    (),
                    {"mode": "harness_video_timeline", "timeline": timeline},
                ),
            ) as analyze,
        ):
            result = benchmark.default_analyzer("clip.mp4", annotation, subtitles=cues)
        self.assertTrue(result["passed"])
        self.assertEqual(analyze.call_args.kwargs["subtitles"], cues)

    def test_micro_and_macro_metrics_are_reported_separately(self):
        make_dataset(self.root, thresholds={"min_f1": 0.7})
        dataset = benchmark.load_dataset(self.root)

        def analyzer(media, _annotation):
            return (
                evaluation(tp=2) if media.stem == "a" else evaluation(tp=1, fp=1, fn=1)
            )

        result = benchmark.run_dataset(dataset, analyzer)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["metrics"]["micro"]["true_positives"], 3)
        self.assertEqual(result["metrics"]["micro"]["false_positives"], 1)
        self.assertEqual(result["metrics"]["micro"]["false_negatives"], 1)
        self.assertEqual(result["metrics"]["micro"]["f1"], 0.75)
        self.assertEqual(result["metrics"]["macro"]["f1"], 0.75)
        self.assertEqual(
            result["counts"], {"passed": 1, "failed": 1, "inconclusive": 0}
        )

    def test_aggregate_threshold_can_fail_even_when_cases_pass(self):
        make_dataset(
            self.root,
            case_ids=("a",),
            thresholds={
                "min_precision": 0.4,
                "min_recall": 0.4,
                "min_f1": 0.4,
            },
        )
        dataset = benchmark.load_dataset(self.root)

        def analyzer(_media, _annotation):
            return evaluation(tp=1, fp=1, fn=1, status="passed")

        self.assertEqual(benchmark.run_dataset(dataset, analyzer)["status"], "passed")
        dataset["thresholds"]["min_f1"] = 0.8
        self.assertEqual(benchmark.run_dataset(dataset, analyzer)["status"], "failed")

    def test_all_inconclusive_is_not_reported_as_failed_or_passed(self):
        make_dataset(self.root, thresholds={"max_inconclusive": 0})
        dataset = benchmark.load_dataset(self.root)

        def analyzer(_media, _annotation):
            return evaluation(status="inconclusive")

        result = benchmark.run_dataset(dataset, analyzer)
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["passed"])
        self.assertEqual(result["metrics"]["micro"]["true_positives"], 0)
        self.assertIsNone(result["metrics"]["micro"]["precision"])
        self.assertIsNone(result["metrics"]["macro"]["f1"])
        self.assertFalse(result["checks"]["min_f1"])

    def test_inconclusive_without_metrics_preserves_reason(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        result = benchmark.run_dataset(
            dataset,
            lambda *_args: {
                "status": "inconclusive",
                "passed": False,
                "reason": "timeline_unavailable",
            },
        )
        self.assertEqual(
            result["cases"][0]["evaluation"]["reason"], "timeline_unavailable"
        )
        self.assertNotIn("reason", result["cases"][0])

    def test_allowed_inconclusive_cases_do_not_block_pass(self):
        make_dataset(self.root, thresholds={"max_inconclusive": 1})
        dataset = benchmark.load_dataset(self.root)

        def analyzer(media, _annotation):
            return (
                evaluation(status="inconclusive") if media.stem == "a" else evaluation()
            )

        result = benchmark.run_dataset(dataset, analyzer)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["counts"]["inconclusive"], 1)

    def test_analyzer_exception_and_invalid_result_are_inconclusive(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)

        def broken(_media, _annotation):
            raise RuntimeError("model unavailable")

        result = benchmark.run_dataset(dataset, broken)
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["cases"][0]["reason"], "analyzer_failed")
        result = benchmark.run_dataset(
            dataset, lambda *_args: {"status": "passed", "passed": True}
        )
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("metrics", result["cases"][0]["error"])

    def test_metrics_must_match_counts(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)

        def inconsistent(_media, _annotation):
            value = evaluation(tp=1, fp=1)
            value["metrics"]["precision"] = 0.9
            return value

        result = benchmark.run_dataset(dataset, inconsistent)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("不一致", result["cases"][0]["error"])

    def test_non_json_evaluation_is_rejected_before_output(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)

        def unsafe(_media, _annotation):
            value = evaluation()
            value["path"] = Path("not-json")
            return value

        result = benchmark.run_dataset(dataset, unsafe)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("JSON", result["cases"][0]["error"])

    def test_fail_fast_stops_after_first_failure_and_marks_incomplete(self):
        make_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)

        def analyzer(_media, _annotation):
            return evaluation(tp=0, fp=1)

        result = benchmark.run_dataset(dataset, analyzer, fail_fast=True)
        self.assertEqual(len(result["cases"]), 1)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["checks"]["all_cases_executed"])
        self.assertFalse(result["annotation_quality"]["gold_eligible"])
        self.assertEqual(result["annotation_quality"]["evaluated_cases"], 1)
        self.assertEqual(result["annotation_quality"]["dataset_cases"], 2)
        self.assertFalse(result["annotation_quality"]["all_cases_evaluated"])

    def test_gold_baseline_requires_valid_review_and_roundtrips(self):
        make_dataset(self.root)
        approve_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        passed = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        self.assertTrue(passed["annotation_quality"]["gold_eligible"])
        baseline_path = Path(self.tmp.name) / "gold-baseline.json"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--save-gold-baseline",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue(
            benchmark.load_baseline(baseline_path, require_gold=True, dataset=dataset)[
                "passed"
            ]
        )
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--gold-baseline",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 0)

    def test_gold_baseline_rejects_unreviewed_and_forged_results(self):
        make_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        passed = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline_path = Path(self.tmp.name) / "not-gold.json"
        baseline_path.write_text(json.dumps(passed), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.BaselineError, "必须同时提供当前数据集"):
            benchmark.load_baseline(baseline_path, require_gold=True)
        with self.assertRaisesRegex(benchmark.BaselineError, "金标准"):
            benchmark.load_baseline(baseline_path, require_gold=True, dataset=dataset)
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--save-gold-baseline",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 2)

        approve_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        forged = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        forged["cases"][0]["annotation_review"]["content_sha256"] = "0" * 64
        forged["cases"][0]["annotation_review"]["reviewed_content_sha256"] = "0" * 64
        baseline_path.write_text(json.dumps(forged), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.BaselineError, "与当前标注不一致"):
            benchmark.load_baseline(baseline_path, require_gold=True, dataset=dataset)
        forged = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        forged["cases"][0]["annotation_review"]["reviewer_id"] = 1
        baseline_path.write_text(json.dumps(forged), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.BaselineError, "审核摘要无效"):
            benchmark.load_baseline(baseline_path, require_gold=True, dataset=dataset)

    def test_content_change_invalidates_gold_dataset(self):
        make_dataset(self.root)
        approve_dataset(self.root)
        annotation_path = self.root / "a.json"
        annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
        annotation["title"] = "审核后修改"
        annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
        dataset = benchmark.load_dataset(self.root)
        self.assertFalse(dataset["cases"][0]["annotation"]["review"]["valid"])
        with self.assertRaisesRegex(benchmark.BaselineError, "人工审核"):
            benchmark.require_gold_dataset(dataset)

    def test_baseline_comparison_allows_tolerance_and_blocks_regression(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        current = json.loads(json.dumps(baseline))
        current["metrics"]["micro"]["f1"] = 0.98
        self.assertTrue(benchmark.compare_baseline(current, baseline)["passed"])
        current["metrics"]["micro"]["f1"] = 0.979
        comparison = benchmark.compare_baseline(current, baseline)
        self.assertFalse(comparison["passed"])
        self.assertEqual(comparison["deltas"]["micro_f1"], -0.021)
        current["metrics"]["micro"]["f1"] = 0.97996
        self.assertFalse(benchmark.compare_baseline(current, baseline)["passed"])
        updated = benchmark.apply_baseline(current, baseline)
        self.assertEqual(updated["status"], "failed")
        self.assertFalse(updated["passed"])

    def test_baseline_checks_macro_and_missing_current_metrics(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        current = json.loads(json.dumps(baseline))
        current["metrics"]["macro"]["recall"] = 0.9
        self.assertFalse(benchmark.compare_baseline(current, baseline)["passed"])
        current["metrics"]["macro"]["recall"] = None
        comparison = benchmark.compare_baseline(current, baseline)
        self.assertFalse(comparison["checks"]["macro_recall"])
        self.assertIsNone(comparison["deltas"]["macro_recall"])

    def test_baseline_dataset_identity_must_match(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        current = json.loads(json.dumps(baseline))
        current["dataset_hash"] = "0" * 64
        with self.assertRaisesRegex(benchmark.BaselineError, "dataset_hash"):
            benchmark.compare_baseline(current, baseline)

    def test_load_baseline_rejects_failed_or_malformed_results(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        path = Path(self.tmp.name) / "baseline.json"
        path.write_text(json.dumps(baseline), encoding="utf-8")
        self.assertEqual(benchmark.load_baseline(path)["dataset_id"], "dataset-v1")
        baseline["passed"] = False
        baseline["status"] = "failed"
        path.write_text(json.dumps(baseline), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.BaselineError, "通过"):
            benchmark.load_baseline(path)
        baseline["status"] = "passed"
        baseline["passed"] = True
        baseline["checks"]["min_f1"] = False
        path.write_text(json.dumps(baseline), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.BaselineError, "checks"):
            benchmark.load_baseline(path)

    def test_baseline_metrics_must_recompute_from_cases(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline["metrics"]["micro"]["f1"] = 0.1
        with self.assertRaisesRegex(benchmark.BaselineError, "不一致"):
            benchmark._validate_baseline_result(baseline)

    def test_legacy_quality_summary_is_migrated_without_weakening_gold_binding(self):
        make_dataset(self.root)
        approve_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        quality = baseline["annotation_quality"]
        baseline["annotation_quality"] = {
            "gold_eligible": quality["gold_eligible"],
            "gold_eligible_cases": quality["gold_eligible_cases"],
            "model_assisted_cases": quality["model_assisted_cases"],
            "total_cases": quality["evaluated_cases"],
        }
        path = Path(self.tmp.name) / "legacy-baseline.json"
        path.write_text(json.dumps(baseline), encoding="utf-8")
        loaded = benchmark.load_baseline(path)
        self.assertEqual(loaded["annotation_quality"]["dataset_cases"], 2)
        self.assertTrue(
            benchmark.load_baseline(path, require_gold=True, dataset=dataset)["passed"]
        )

    def test_baseline_checks_are_recomputed_from_thresholds(self):
        make_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation(tp=0, fn=1))
        baseline["status"] = "passed"
        baseline["passed"] = True
        baseline["counts"] = {"passed": 2, "failed": 0, "inconclusive": 0}
        baseline["checks"] = {key: True for key in baseline["checks"]}
        for row in baseline["cases"]:
            row["status"] = "passed"
            row["passed"] = True
        path = Path(self.tmp.name) / "forged-gates.json"
        path.write_text(json.dumps(baseline), encoding="utf-8")
        with self.assertRaisesRegex(benchmark.BaselineError, "未达到阈值"):
            benchmark.load_baseline(path)

    def test_baseline_huge_integer_is_rejected(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline["metrics"]["micro"]["precision"] = 10**400
        path = Path(self.tmp.name) / "huge-baseline.json"
        path.write_text(json.dumps(baseline), encoding="utf-8")
        with self.assertRaises(benchmark.BaselineError):
            benchmark.load_baseline(path)

    def test_cli_baseline_regression_returns_one_and_records_diff(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline_path = Path(self.tmp.name) / "baseline.json"
        baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
        current = json.loads(json.dumps(baseline))
        current["metrics"]["micro"]["f1"] = 0.5
        output = Path(self.tmp.name) / "regressed.json"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=current),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--baseline",
                    str(baseline_path),
                    "--output",
                    str(output),
                ]
            )
        self.assertEqual(code, 1)
        self.assertFalse(
            json.loads(output.read_text(encoding="utf-8"))["baseline_diff"]["passed"]
        )

    def test_cli_records_fail_fast_incomplete_history(self):
        make_dataset(self.root)
        dataset = benchmark.load_dataset(self.root)
        incomplete = benchmark.run_dataset(
            dataset, lambda *_args: evaluation(tp=0, fp=1), fail_fast=True
        )
        history_path = Path(self.tmp.name) / "history.jsonl"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=incomplete),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--history",
                    str(history_path),
                ]
            )
        self.assertEqual(code, 1)
        record = json.loads(history_path.read_text(encoding="utf-8"))
        self.assertFalse(record["checks"]["all_cases_executed"])
        self.assertFalse(record["case_metrics"][0]["passed"])

    def test_cli_records_gate_failure_even_when_all_cases_pass(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        gated = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        gated["status"] = "failed"
        gated["passed"] = False
        gated["baseline_diff"] = {"passed": False}
        history_path = Path(self.tmp.name) / "history.jsonl"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=gated),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--history",
                    str(history_path),
                ]
            )
        self.assertEqual(code, 1)
        record = json.loads(history_path.read_text(encoding="utf-8"))
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["counts"]["failed"], 0)

    def test_cli_rejects_hardlinked_history_and_baseline(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline_path = Path(self.tmp.name) / "baseline.json"
        baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
        history_path = Path(self.tmp.name) / "hardlink.jsonl"
        try:
            os.link(baseline_path, history_path)
        except OSError:
            self.skipTest("当前文件系统不支持硬链接")
        original = baseline_path.read_bytes()
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=baseline),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--history",
                    str(history_path),
                    "--baseline",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 2)
        self.assertEqual(baseline_path.read_bytes(), original)

    def test_cli_output_cannot_overwrite_subtitle_file(self):
        make_dataset(self.root, case_ids=("a",))
        subtitle = self.root / "a.srt"
        subtitle.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n开始\n", encoding="utf-8"
        )
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"][0]["subtitles"] = "a.srt"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        dataset = benchmark.load_dataset(self.root)
        passed = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        original = subtitle.read_bytes()
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--output",
                    str(subtitle),
                ]
            )
        self.assertEqual(code, 2)
        self.assertEqual(subtitle.read_bytes(), original)

    def test_cli_output_cannot_overwrite_baseline(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        baseline = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline_path = Path(self.tmp.name) / "baseline.json"
        baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
        original = baseline_path.read_bytes()
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=baseline),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--baseline",
                    str(baseline_path),
                    "--output",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 2)
        self.assertEqual(baseline_path.read_bytes(), original)

    def test_cli_save_baseline_requires_pass(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        passed = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        baseline_path = Path(self.tmp.name) / "saved-baseline.json"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--save-baseline",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(baseline_path.read_text(encoding="utf-8"))["passed"])
        baseline_path.unlink()
        failed = json.loads(json.dumps(passed))
        failed["status"] = "failed"
        failed["passed"] = False
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=failed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--save-baseline",
                    str(baseline_path),
                ]
            )
        self.assertEqual(code, 2)
        self.assertFalse(baseline_path.exists())

    def test_cli_appends_history_and_prints_trend(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        passed = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        history_path = Path(self.tmp.name) / "history.jsonl"
        printed = []
        with (
            patch(
                "builtins.print",
                side_effect=lambda *args, **_kwargs: printed.append(
                    " ".join(map(str, args))
                ),
            ),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--history",
                    str(history_path),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(history_path.read_text(encoding="utf-8").splitlines()), 1)
        self.assertTrue(any("视频事件历史" in line for line in printed))

    def test_cli_history_cannot_share_output_path(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        passed = benchmark.run_dataset(dataset, lambda *_args: evaluation())
        target = Path(self.tmp.name) / "shared.json"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset", return_value=passed),
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--history",
                    str(target),
                    "--output",
                    str(target),
                ]
            )
        self.assertEqual(code, 2)
        self.assertFalse(target.exists())

    def test_cli_lint_only_skips_model_and_writes_report(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        output = Path(self.tmp.name) / "lint.json"
        printed = []
        with (
            patch(
                "builtins.print",
                side_effect=lambda *args, **_kwargs: printed.append(
                    " ".join(map(str, args))
                ),
            ),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset") as run,
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--lint-only",
                    "--output",
                    str(output),
                ]
            )
        self.assertEqual(code, 0)
        run.assert_not_called()
        self.assertEqual(
            json.loads(output.read_text(encoding="utf-8"))["schema_version"],
            "video-event-dataset-lint-v1",
        )
        self.assertTrue(any("数据集质检" in line for line in printed))

    def test_cli_lint_only_rejects_history(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(benchmark, "run_dataset") as run,
        ):
            code = benchmark.main(
                [
                    "--dataset",
                    str(self.root),
                    "--lint-only",
                    "--history",
                    str(Path(self.tmp.name) / "history.jsonl"),
                ]
            )
        self.assertEqual(code, 2)
        run.assert_not_called()

    def test_cli_writes_json_and_returns_gate_exit_code(self):
        make_dataset(self.root, case_ids=("a",))
        dataset = benchmark.load_dataset(self.root)
        output = Path(self.tmp.name) / "result.json"
        with (
            patch("builtins.print"),
            patch.object(benchmark, "load_dataset", return_value=dataset),
            patch.object(
                benchmark,
                "run_dataset",
                return_value={
                    "status": "failed",
                    "passed": False,
                    "metrics": {"micro": {}, "macro": {}},
                    "counts": {"passed": 0, "failed": 1, "inconclusive": 0},
                    "dataset_id": "dataset-v1",
                    "dataset_version": "1",
                    "cases": [],
                },
            ),
        ):
            code = benchmark.main(
                ["--dataset", str(self.root), "--output", str(output)]
            )
        self.assertEqual(code, 1)
        self.assertEqual(
            json.loads(output.read_text(encoding="utf-8"))["status"], "failed"
        )

    def test_json_write_failure_cleans_temporary_file(self):
        output = Path(self.tmp.name) / "unsafe.json"
        with self.assertRaises(TypeError):
            benchmark._write_json(output, {"path": Path("not-json")})
        self.assertEqual(list(Path(self.tmp.name).glob("unsafe.json.*.tmp")), [])

    def test_render_report_includes_counts_and_metrics(self):
        make_dataset(self.root, case_ids=("a",))
        result = benchmark.run_dataset(
            benchmark.load_dataset(self.root), lambda *_args: evaluation()
        )
        text = benchmark.render_report(result)
        self.assertIn("微平均", text)
        self.assertIn("通过 1", text)


if __name__ == "__main__":
    unittest.main()
