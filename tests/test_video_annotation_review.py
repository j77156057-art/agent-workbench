import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_annotation_review as review
from agent_runtime import video_event_benchmark as benchmark
from agent_runtime import video_events


def make_dataset(root, kinds=("model_assisted", "model_assisted")):
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, kind in enumerate(kinds):
        case_id = f"case-{index}"
        media = root / f"{case_id}.mp4"
        media.write_bytes(f"media-{index}".encode())
        annotation = {
            "schema_version": "video-events-v1",
            "id": f"annotation-{index}",
            "title": case_id,
            "annotation_kind": kind,
            "duration_s": 2.0,
            "events": [{"name": "start", "timestamp_s": 0.5}],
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
        "id": "review-dataset",
        "version": "1",
        "cases": rows,
    }
    (root / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")


class VideoAnnotationReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-review-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_list_is_read_only_and_shows_unreviewed_cases(self):
        before = {path.name: path.read_bytes() for path in self.root.iterdir()}
        report = review.list_reviews(self.root)
        self.assertEqual(len(report["cases"]), 2)
        self.assertTrue(
            all(
                row["annotation_review"]["status"] == "unreviewed"
                for row in report["cases"]
            )
        )
        self.assertTrue(all(not row["gold_eligible"] for row in report["cases"]))
        self.assertFalse((self.root / "annotation-reviews.jsonl").exists())
        after = {path.name: path.read_bytes() for path in self.root.iterdir()}
        self.assertEqual(after, before)

    def test_approve_updates_annotation_and_appends_ledger(self):
        before_hash = benchmark.sha256_file(self.root / "case-0.json")
        result = review.apply_review(
            self.root,
            "case-0",
            "approve",
            "reviewer-1",
            notes="事件时间与画面一致",
            reviewed_at="2026-11-29T12:00:00Z",
        )
        self.assertTrue(result["gold_eligible"])
        dataset = benchmark.load_dataset(self.root)
        self.assertEqual(
            dataset["cases"][0]["annotation"]["review"]["status"], "approved"
        )
        self.assertTrue(dataset["cases"][0]["annotation"]["review"]["gold_eligible"])
        ledger = [
            json.loads(line)
            for line in (self.root / "annotation-reviews.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertEqual(len(ledger), 2)
        self.assertEqual([row["phase"] for row in ledger], ["prepared", "committed"])
        self.assertEqual(ledger[0]["review_id"], ledger[1]["review_id"])
        self.assertEqual(ledger[0]["action"], "approve")
        self.assertEqual(ledger[0]["annotation_sha256_before"], before_hash)
        self.assertEqual(
            ledger[0]["annotation_sha256_after"],
            benchmark.sha256_file(self.root / "case-0.json"),
        )
        self.assertNotEqual(
            ledger[0]["annotation_sha256_before"], ledger[0]["annotation_sha256_after"]
        )

    def test_reject_never_marks_gold(self):
        result = review.apply_review(
            self.root, "case-0", "reject", "reviewer-1", notes="时间不准"
        )
        self.assertFalse(result["gold_eligible"])
        spec = benchmark.load_dataset(self.root)["cases"][0]["annotation"]
        self.assertEqual(spec["review"]["status"], "rejected")
        self.assertFalse(spec["review"]["valid"])

    def test_synthetic_annotation_can_be_reviewed_but_not_promoted(self):
        path = self.root / "case-0.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["annotation_kind"] = "synthetic"
        path.write_text(json.dumps(raw), encoding="utf-8")
        result = review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertTrue(result["annotation_review"]["valid"])
        self.assertFalse(result["gold_eligible"])

    def test_content_change_invalidates_approved_review(self):
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        path = self.root / "case-0.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["title"] = "审核后修改"
        path.write_text(json.dumps(raw), encoding="utf-8")
        spec = benchmark.load_dataset(self.root)["cases"][0]["annotation"]
        self.assertEqual(spec["review"]["status"], "approved")
        self.assertFalse(spec["review"]["valid"])
        self.assertFalse(spec["review"]["gold_eligible"])

    def test_ledger_cannot_alias_annotation_or_hardlink(self):
        annotation = self.root / "case-0.json"
        with self.assertRaisesRegex(review.ReviewError, "不能覆盖"):
            review.apply_review(
                self.root, "case-0", "approve", "reviewer-1", ledger=annotation
            )
        alias = Path(self.tmp.name) / "alias.jsonl"
        os.link(annotation, alias)
        with self.assertRaisesRegex(review.ReviewError, "不能覆盖|硬链接"):
            review.apply_review(
                self.root, "case-0", "approve", "reviewer-1", ledger=alias
            )

    def test_prepared_ledger_failure_preserves_annotation(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        with patch.object(review, "_append_ledger", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(review.ReviewError, "标注未改变"):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)

    def test_committed_ledger_failure_is_recovered_on_next_review(self):
        original_append = review._append_ledger

        def fail_commit(path, record, protected):
            if record["phase"] == "committed":
                with open(path, "ab") as handle:
                    handle.write(b'{"phase":')
                raise OSError("commit failed")
            return original_append(path, record, protected)

        with patch.object(review, "_append_ledger", side_effect=fail_commit):
            with self.assertRaisesRegex(review.ReviewError, "供下次恢复"):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertTrue(
            benchmark.load_dataset(self.root)["cases"][0]["annotation"]["review"][
                "gold_eligible"
            ]
        )
        review.apply_review(self.root, "case-1", "approve", "reviewer-1")
        records = [
            json.loads(line)
            for line in (self.root / "annotation-reviews.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertEqual(records[-1]["phase"], "committed")
        self.assertEqual(
            len({row["review_id"] for row in records if row["phase"] == "committed"}),
            2,
        )

    def test_atomic_write_failure_cleans_temporary_and_preserves_annotation(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        with patch.object(review.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.glob("case-0.json.*.tmp")), [])
        records = [
            json.loads(line)
            for line in (self.root / "annotation-reviews.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertEqual([row["phase"] for row in records], ["prepared", "aborted"])

    def test_protected_identity_snapshot_survives_rename(self):
        dataset = benchmark.load_dataset(self.root)
        protection = review._protection(dataset)
        annotation = self.root / "case-0.json"
        ledger = self.root / "renamed.jsonl"
        annotation.rename(ledger)
        with open(ledger, "r+b") as handle:
            with self.assertRaisesRegex(review.ReviewError, "受保护数据集文件重叠"):
                review._verify_ledger_handle(handle, ledger, protection)

    def test_prepared_ledger_cannot_be_recovered_by_another_dataset_root(self):
        clone = Path(self.tmp.name) / "clone"
        shutil.copytree(self.root, clone)
        original_append = review._append_ledger

        def fail_commit(path, record, protection):
            if record["phase"] == "committed":
                raise OSError("commit failed")
            return original_append(path, record, protection)

        with patch.object(review, "_append_ledger", side_effect=fail_commit):
            with self.assertRaises(review.ReviewError):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        with self.assertRaisesRegex(review.ReviewError, "数据集身份不一致"):
            review.apply_review(
                clone,
                "case-0",
                "approve",
                "reviewer-2",
                ledger=self.root / "annotation-reviews.jsonl",
            )

    @unittest.skipUnless(os.name == "nt", "Windows 路径大小写归一化")
    def test_windows_ledger_lock_aliases_share_one_lock(self):
        with patch.object(review, "cross_process_lock") as lock:
            review._ledger_lock(Path("Review.jsonl"))
            review._ledger_lock(Path("review.jsonl"))
        self.assertEqual(lock.call_args_list[0].args[0], lock.call_args_list[1].args[0])

    @unittest.skipIf(os.name == "nt", "POSIX 权限位")
    def test_annotation_mode_is_preserved(self):
        path = self.root / "case-0.json"
        path.chmod(0o640)
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)

    def test_forged_terminal_without_prepared_is_rejected(self):
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        ledger = self.root / "annotation-reviews.jsonl"
        records = [
            json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
        ]
        ledger.write_text(json.dumps(records[-1]) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(review.ReviewError, "没有匹配的 prepared"):
            review.apply_review(self.root, "case-1", "approve", "reviewer-1")

    def test_parent_directory_identity_change_is_rejected(self):
        parent = Path(self.tmp.name) / "ledger-parent"
        parent.mkdir()
        path = parent / "review.jsonl"
        guard = review._parent_guard(path)
        moved = parent.with_name("ledger-parent-moved")
        parent.rename(moved)
        parent.mkdir()
        with self.assertRaisesRegex(review.ReviewError, "父目录"):
            review._verify_parent_guard(path, guard)

    @unittest.skipUnless(os.name == "nt", "Windows 安全描述符")
    def test_windows_security_descriptor_is_copied(self):
        with patch.object(review, "_copy_windows_security") as copy_security:
            review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        sources = [call.args[0] for call in copy_security.call_args_list]
        self.assertIn((self.root / "case-0.json").resolve(), sources)

    def test_new_ledger_parent_is_created_once(self):
        ledger = Path(self.tmp.name) / "new" / "nested" / "reviews.jsonl"
        review.apply_review(self.root, "case-0", "approve", "reviewer-1", ledger=ledger)
        self.assertTrue(ledger.is_file())

    def test_dataset_root_identity_change_is_rejected(self):
        protection = review._protection(benchmark.load_dataset(self.root))
        moved = self.root.with_name("dataset-moved")
        self.root.rename(moved)
        self.root.mkdir()
        with self.assertRaisesRegex(review.ReviewError, "根目录"):
            review._verify_root(protection)

    def test_reject_record_requires_reviewer_and_time(self):
        review.apply_review(self.root, "case-0", "reject", "reviewer-1")
        ledger = self.root / "annotation-reviews.jsonl"
        records = [
            json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
        ]
        for record in records:
            record["action"] = "reject"
            record["reviewer_id"] = ""
            record["reviewed_at"] = ""
            record["annotation_review"].update(
                status="rejected",
                reviewer_id="",
                reviewed_at="",
                valid=False,
                gold_eligible=False,
            )
        ledger.write_text(
            "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
        )
        with self.assertRaisesRegex(review.ReviewError, "非空审核者"):
            review.apply_review(self.root, "case-1", "approve", "reviewer-1")

    def test_oversized_review_output_is_rejected_before_ledger(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        with patch.object(review, "MAX_ANNOTATION_BYTES", 100):
            with self.assertRaisesRegex(review.ReviewError, "1MB"):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.root / "annotation-reviews.jsonl").exists())

    def test_post_write_identity_mismatch_restores_original(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        original_atomic = review._atomic_write
        calls = 0

        def wrong_identity_once(target, payload):
            nonlocal calls
            identity = original_atomic(target, payload)
            calls += 1
            return (0, 0) if calls == 1 else identity

        with patch.object(review, "_atomic_write", side_effect=wrong_identity_once):
            with self.assertRaisesRegex(review.ReviewError, "写入后被替换"):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)
        records = [
            json.loads(line)
            for line in (self.root / "annotation-reviews.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertEqual([row["phase"] for row in records], ["prepared", "aborted"])

    @unittest.skipIf(os.name == "nt", "POSIX 符号链接")
    def test_ledger_path_rejects_symlink_component(self):
        external = Path(self.tmp.name) / "external"
        external.mkdir()
        link = Path(self.tmp.name) / "linked"
        link.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(review.ReviewError, "符号链接"):
            review.apply_review(
                self.root,
                "case-0",
                "approve",
                "reviewer-1",
                ledger=link / "reviews.jsonl",
            )

    @unittest.skipUnless(os.name == "nt", "Windows 无效句柄")
    def test_windows_invalid_handle_detection(self):
        self.assertTrue(review._invalid_win_handle((1 << 64) - 1))
        self.assertFalse(review._invalid_win_handle(123))

    def test_atomic_replace_identity_swap_restores_original(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        original_replace = review.os.replace
        calls = 0

        def swap_after_replace(source, target):
            nonlocal calls
            calls += 1
            original_replace(source, target)
            if calls == 1:
                attacker = Path(str(target) + ".attacker")
                attacker.write_bytes(b"attacker-content")
                original_replace(attacker, target)

        with patch.object(review.os, "replace", side_effect=swap_after_replace):
            with self.assertRaises(OSError):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)
        records = [
            json.loads(line)
            for line in (self.root / "annotation-reviews.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertEqual([row["phase"] for row in records], ["prepared", "aborted"])

    def test_existing_ledger_parent_cannot_be_rebound(self):
        ledger = Path(self.tmp.name) / "parent" / "reviews.jsonl"
        ledger.parent.mkdir()
        protection = {
            "ledger_parent_guard": review._parent_guard(ledger),
        }
        moved = ledger.parent.with_name("parent-moved")
        ledger.parent.rename(moved)
        ledger.parent.mkdir()
        with self.assertRaisesRegex(review.ReviewError, "父目录"):
            review._ensure_ledger_parent(ledger, protection)

    def test_missing_annotation_is_restored_from_prepared_backup(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        original_append = review._append_ledger

        def fail_commit(path, record, protection):
            if record["phase"] == "committed":
                raise OSError("commit failed")
            return original_append(path, record, protection)

        with patch.object(review, "_append_ledger", side_effect=fail_commit):
            with self.assertRaises(review.ReviewError):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        path.unlink()
        review.apply_review(self.root, "case-1", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(
            benchmark.load_dataset(self.root)["cases"][1]["annotation"]["review"][
                "gold_eligible"
            ]
        )

    @unittest.skipUnless(os.name == "nt", "Windows 盘符根目录")
    def test_missing_windows_drive_parent_fails_fast(self):
        drive = Path("Z:/")
        if drive.exists():
            self.skipTest("Z 盘存在")
        with self.assertRaisesRegex(review.ReviewError, "父目录不存在"):
            review._parent_guard(Path("Z:/missing/reviews.jsonl"))

    def test_ledger_capacity_is_checked_before_annotation_write(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        with patch.object(review, "MAX_LEDGER_BYTES", 100):
            with self.assertRaisesRegex(review.ReviewError, "标注未改变"):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(path.read_bytes(), before)

    def test_legacy_closed_ledger_records_do_not_block_new_reviews(self):
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        ledger = self.root / "annotation-reviews.jsonl"
        legacy = {
            "schema_version": review.LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
            "phase": "committed",
            "review_id": "legacy",
        }
        ledger.write_text(
            json.dumps(legacy) + "\n" + ledger.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        review.apply_review(self.root, "case-1", "approve", "reviewer-1")
        self.assertEqual(
            benchmark.load_dataset(self.root)["cases"][1]["annotation"]["review"][
                "status"
            ],
            "approved",
        )

    def test_lightweight_manifest_normalization_matches_full_loader(self):
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["id"] = " review-dataset "
        manifest["version"] = " 1 "
        for row in manifest["cases"]:
            row["id"] = f" {row['id']} "
            row["media_sha256"] = row["media_sha256"].upper()
        path.write_text(json.dumps(manifest), encoding="utf-8")
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        review.apply_review(self.root, "case-1", "approve", "reviewer-1")
        self.assertEqual(benchmark.load_dataset(self.root)["id"], "review-dataset")

    def test_legacy_closed_prepared_pair_does_not_block(self):
        ledger = self.root / "annotation-reviews.jsonl"
        records = [
            {
                "schema_version": review.LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
                "phase": "prepared",
                "review_id": "legacy-pair",
            },
            {
                "schema_version": review.LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
                "phase": "committed",
                "review_id": "legacy-pair",
            },
        ]
        ledger.write_text(
            "".join(json.dumps(record) + "\n" for record in records),
            encoding="utf-8",
        )
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        self.assertEqual(
            benchmark.load_dataset(self.root)["cases"][0]["annotation"]["review"][
                "status"
            ],
            "approved",
        )

    def test_legacy_open_prepared_is_rejected(self):
        ledger = self.root / "annotation-reviews.jsonl"
        ledger.write_text(
            json.dumps(
                {
                    "schema_version": review.LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
                    "phase": "prepared",
                    "review_id": "legacy",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(review.ReviewError, "旧版 prepared"):
            review.apply_review(self.root, "case-0", "approve", "reviewer-1")

    def test_multiple_active_prepared_for_one_case_are_rejected(self):
        original_append = review._append_ledger

        def fail_commit(path, record, protection):
            if record["phase"] == "committed":
                raise OSError("commit failed")
            return original_append(path, record, protection)

        with patch.object(review, "_append_ledger", side_effect=fail_commit):
            with self.assertRaises(review.ReviewError):
                review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        ledger = self.root / "annotation-reviews.jsonl"
        prepared = json.loads(ledger.read_text(encoding="utf-8"))
        prepared["review_id"] = "b" * 32
        with open(ledger, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(prepared) + "\n")
        with self.assertRaisesRegex(review.ReviewError, "多个未闭合"):
            review.apply_review(self.root, "case-1", "approve", "reviewer-1")

    def test_sequential_prepared_must_follow_previous_terminal_hash(self):
        review.apply_review(self.root, "case-0", "approve", "reviewer-1")
        ledger = self.root / "annotation-reviews.jsonl"
        records = [
            json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
        ]
        conflicting = dict(records[0])
        conflicting["review_id"] = "c" * 32
        with open(ledger, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(conflicting) + "\n")
        with self.assertRaisesRegex(review.ReviewError, "上一终态"):
            review.apply_review(self.root, "case-1", "approve", "reviewer-1")

    def test_whitespace_media_path_cannot_bypass_ledger_protection(self):
        path = self.root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = " case-0.mp4 "
        path.write_text(json.dumps(manifest), encoding="utf-8")
        media = self.root / "case-0.mp4"
        before = media.read_bytes()
        with self.assertRaisesRegex(review.ReviewError, "不能覆盖"):
            review.apply_review(
                self.root, "case-0", "approve", "reviewer-1", ledger=media
            )
        self.assertEqual(media.read_bytes(), before)

    def test_legacy_prepared_without_review_id_is_rejected(self):
        ledger = self.root / "annotation-reviews.jsonl"
        ledger.write_text(
            json.dumps(
                {
                    "schema_version": review.LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
                    "phase": "prepared",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(review.ReviewError, "review_id"):
            review.apply_review(self.root, "case-0", "approve", "reviewer-1")

    def test_invalid_review_inputs_do_not_change_annotation(self):
        path = self.root / "case-0.json"
        before = path.read_bytes()
        bad = [
            {"reviewer_id": ""},
            {"reviewer_id": "reviewer-1", "notes": "x" * 1001},
            {"reviewer_id": "reviewer-1", "reviewed_at": "2026-11-29T12:00:00"},
        ]
        for kwargs in bad:
            with self.subTest(kwargs=kwargs), self.assertRaises(review.ReviewError):
                review.apply_review(self.root, "case-0", "approve", **kwargs)
            self.assertEqual(path.read_bytes(), before)

    def test_cli_approved_dataset_can_save_and_load_gold_baseline(self):
        for case_id in ("case-0", "case-1"):
            review.apply_review(self.root, case_id, "approve", "reviewer-1")
        dataset = benchmark.load_dataset(self.root)
        self.assertTrue(benchmark.require_gold_dataset(dataset)["gold_eligible"])

        def analyzer(_media, annotation, **_kwargs):
            return video_events.evaluate_timeline(
                {
                    "status": "passed",
                    "passed": True,
                    "events": [
                        {
                            "event": row["name"],
                            "timestamp": row["timestamp_s"],
                            "confidence": 1.0,
                            "evidence": "visible",
                        }
                        for row in annotation["events"]
                    ],
                },
                annotation,
            )

        result = benchmark.run_dataset(dataset, analyzer)
        self.assertTrue(result["passed"])
        baseline_path = Path(self.tmp.name) / "gold.json"
        baseline_path.write_text(json.dumps(result), encoding="utf-8")
        self.assertTrue(
            benchmark.load_baseline(baseline_path, require_gold=True, dataset=dataset)[
                "passed"
            ]
        )

    def test_cli_list_and_approve(self):
        with patch("builtins.print"):
            self.assertEqual(
                review.main(["--dataset", str(self.root), "list", "--json"]), 0
            )
            self.assertEqual(
                review.main(
                    [
                        "--dataset",
                        str(self.root),
                        "approve",
                        "--case",
                        "case-0",
                        "--reviewer",
                        "reviewer-1",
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
