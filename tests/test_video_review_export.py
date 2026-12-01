import hashlib
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from agent_runtime import video_annotation_review as review
from agent_runtime import video_review_agreement as agreement
from agent_runtime import video_review_export as export
from agent_runtime import video_review_rounds as rounds
from tests.test_video_review_agreement import make_dataset, submission


class VideoReviewExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-export-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.output = Path(self.tmp.name) / "audit.zip"
        self.addCleanup(self.tmp.cleanup)

    def populate(self, *, adjudicate=True):
        round_data = rounds.create_round(
            self.root, "case-1", ["alice", "bob", "carol"], min_agreement=0.6
        )
        for reviewer, jump in (
            ("alice", "confirm"),
            ("bob", "confirm"),
            ("carol", "reject"),
        ):
            agreement.submit_review(
                self.root,
                "case-1",
                submission(self.root, reviewer, ["confirm", jump]),
                round_id=round_data["round_id"],
            )
        if adjudicate:
            review.apply_adjudication(
                self.root, "case-1", min_agreement=0.6, round_id=round_data["round_id"]
            )
        return round_data

    def test_bundle_contains_annotations_rounds_submissions_and_checksums(self):
        round_data = self.populate()
        result = export.build_bundle(self.root, self.output)
        self.assertEqual(result["summary"]["cases"], 1)
        self.assertEqual(result["summary"]["gold_cases"], 1)
        self.assertEqual(result["summary"]["submissions"], 3)
        self.assertEqual(result["summary"]["media_included"], False)
        self.assertEqual(
            result["sha256"], hashlib.sha256(self.output.read_bytes()).hexdigest()
        )
        with zipfile.ZipFile(self.output) as archive:
            names = set(archive.namelist())
            self.assertIn("dataset/dataset.json", names)
            self.assertIn("summary.json", names)
            self.assertIn("SHA256SUMS", names)
            self.assertIn(f"reviews/rounds/{round_data['round_id']}.json", names)
            self.assertEqual(
                len(
                    [name for name in names if name.startswith("reviews/submissions/")]
                ),
                3,
            )
            self.assertIn("reviews/annotation-reviews.jsonl", names)
            checks = archive.read("SHA256SUMS").decode("utf-8").splitlines()
            for line in checks:
                digest, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)
            self.assertFalse(any(name.endswith("clip.mp4") for name in names))

    def test_existing_zip_is_not_overwritten(self):
        self.output.write_bytes(b"keep")
        with self.assertRaisesRegex(export.ExportError, "已存在"):
            export.build_bundle(self.root, self.output)
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_size_limit_fails_without_partial_zip(self):
        with patch.object(export, "MAX_BUNDLE_BYTES", 10):
            with self.assertRaisesRegex(export.ExportError, "200MB"):
                export.build_bundle(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_safe_archive_names_strip_path_separators(self):
        self.assertEqual(export._safe_name("a\\..\\x.json"), "a_.._x.json")
        self.assertEqual(export._safe_name("../"), "file.json")

    def test_missing_explicit_ledger_fails(self):
        with self.assertRaisesRegex(export.ExportError, "不存在"):
            export.build_bundle(
                self.root,
                self.output,
                ledger=Path(self.tmp.name) / "missing-ledger.jsonl",
            )
        self.assertFalse(self.output.exists())

    def test_verify_bundle_accepts_valid_and_detects_tamper(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        verified = export.verify_bundle(self.output)
        self.assertEqual(verified["summary"]["cases"], 1)
        with zipfile.ZipFile(self.output, "a") as archive:
            archive.writestr("dataset/annotations/extra.json", b"{}")
        with self.assertRaisesRegex(export.ExportError, "SHA256SUMS"):
            export.verify_bundle(self.output)

    def test_verify_rejects_forged_summary_and_manifest(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        summary = json.loads(payloads["summary.json"])
        summary["dataset_id"] = "attacker"
        payloads["summary.json"] = json.dumps(summary).encode()
        replacement = Path(self.tmp.name) / "forged.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        with self.assertRaisesRegex(export.ExportError, "dataset_id"):
            export.verify_bundle(replacement)

    def test_verify_bundle_supports_subtitles_and_normalized_manifest(self):
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        case = manifest["cases"][0]
        case["id"] = " case-1 "
        case["media_sha256"] = case["media_sha256"].upper()
        subtitle = self.root / "case.srt"
        subtitle.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n开始\n", encoding="utf-8"
        )
        case["subtitles"] = subtitle.name
        case["source"] = {
            "media": "clip.mp4",
            "sha256": manifest["cases"][0]["media_sha256"],
            "start_s": 0,
            "end_s": 3,
        }
        manifest["id"] = " agreement-dataset "
        manifest["version"] = " 1 "
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        result = export.build_bundle(self.root, self.output)
        self.assertEqual(result["summary"]["cases"], 1)
        verified = export.verify_bundle(self.output)
        self.assertEqual(verified["summary"]["cases"], 1)
        with zipfile.ZipFile(self.output) as archive:
            self.assertTrue(
                any(
                    name.startswith("dataset/subtitles/") for name in archive.namelist()
                )
            )

    def test_verify_rejects_modified_annotation_content(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        names = sorted(
            name for name in payloads if name.startswith("dataset/annotations/")
        )
        payloads[names[0]] = payloads[names[1]] if len(names) > 1 else b"{}"
        replacement = Path(self.tmp.name) / "swapped.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        with self.assertRaises(export.ExportError):
            export.verify_bundle(replacement)

    def test_verify_bundle_rejects_path_traversal_entry(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output, "a") as archive:
            archive.writestr("../escape.json", b"{}")
        with self.assertRaisesRegex(export.ExportError, "路径不安全"):
            export.verify_bundle(self.output)

    def test_adjudicated_bundle_with_stale_round_verifies_and_restores(self):
        round_data = self.populate()
        export.build_bundle(self.root, self.output)
        verified = export.verify_bundle(self.output)
        self.assertEqual(verified["summary"]["rounds"], 1)
        self.assertGreaterEqual(verified["summary"]["submissions"], 0)
        restored = Path(self.tmp.name) / "restored"
        result = export.import_bundle(self.output, restored)
        self.assertEqual(result["summary"]["rounds"], 1)
        export.restore_media(restored / "dataset", self.root)
        rows = rounds.list_rounds(restored / "dataset")
        self.assertEqual([row["round_id"] for row in rows], [round_data["round_id"]])

    def test_restored_dataset_reexports_to_equivalent_bundle(self):
        self.populate()
        first = export.build_bundle(self.root, self.output)["summary"]
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        export.restore_media(restored / "dataset", self.root)
        second_zip = Path(self.tmp.name) / "audit-second.zip"
        second = export.build_bundle(restored / "dataset", second_zip)["summary"]
        for key in (
            "dataset_id",
            "dataset_version",
            "dataset_hash",
            "cases",
            "events",
            "gold_cases",
            "submissions",
            "historical_submissions",
            "rounds",
            "reviewers",
        ):
            self.assertEqual(first.get(key), second.get(key), key)
        verify = export.verify_bundle(second_zip)
        self.assertEqual(verify["summary"]["cases"], 1)

    def test_restored_dataset_supports_report_and_leave_one_out(self):
        from agent_runtime import video_review_reliability as reliability
        from agent_runtime import video_review_report as report

        round_data = self.populate()
        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "dan",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        export.restore_media(restored_root, self.root)
        built = report.build_report(restored_root, Path(self.tmp.name) / "report-out")
        self.assertEqual(len(built["cases"]), 1)
        result = reliability.compute_reliability(
            restored_root,
            "case-1",
            round_id=round_data["round_id"],
            leave_one_out=True,
            min_agreement=0.6,
        )
        self.assertEqual(len(result["reviewers"]), 3)

    def test_historical_ballots_survive_restore_and_reexport(self):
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
        first = export.build_bundle(self.root, self.output)["summary"]
        self.assertEqual(first["submissions"], 0)
        self.assertEqual(first["historical_submissions"], 3)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        export.restore_media(restored / "dataset", self.root)
        second = export.build_bundle(
            restored / "dataset", Path(self.tmp.name) / "audit-hist.zip"
        )["summary"]
        for key in ("submissions", "historical_submissions", "reviewers", "rounds"):
            self.assertEqual(first.get(key), second.get(key), key)

    def test_multi_case_restore_preserves_per_case_bindings(self):
        from agent_runtime import video_event_benchmark as benchmark

        def make_multi(root):
            root.mkdir(parents=True)
            cases = []
            for name in ("alpha", "beta"):
                media = root / f"{name}.mp4"
                media.write_bytes(f"media-{name}".encode())
                annotation = {
                    "schema_version": "video-events-v1",
                    "id": f"ann-{name}",
                    "title": name,
                    "annotation_kind": "model_assisted",
                    "media_sha256": benchmark.sha256_file(media),
                    "duration_s": 3.0,
                    "events": [
                        {"name": "start", "timestamp_s": 0.5, "tolerance_s": 0.25},
                        {"name": "jump", "timestamp_s": 1.5, "tolerance_s": 0.5},
                    ],
                    "forbidden_events": ["error_dialog"],
                }
                annotation_path = root / f"{name}.json"
                annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
                cases.append(
                    {
                        "id": f"case-{name}",
                        "media": media.name,
                        "annotation": annotation_path.name,
                        "media_sha256": benchmark.sha256_file(media),
                    }
                )
            manifest = {
                "schema_version": benchmark.DATASET_SCHEMA_VERSION,
                "id": "multi-ds",
                "version": "1",
                "cases": cases,
            }
            (root / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")

        def ballot(root, case_id, reviewer, decisions):
            dataset = benchmark.load_dataset(root)
            case = next(row for row in dataset["cases"] if row["id"] == case_id)
            rows = [
                {"name": event["name"], "decision": decision}
                for event, decision in zip(case["annotation"]["events"], decisions)
            ]
            return {
                "schema_version": agreement.SUBMISSION_SCHEMA_VERSION,
                "dataset_id": dataset["id"],
                "dataset_version": dataset["version"],
                "dataset_hash": dataset["dataset_hash"],
                "case_id": case_id,
                "media_sha256": case["media_sha256"],
                "annotation_content_sha256": case["annotation"]["review"][
                    "content_sha256"
                ],
                "reviewer_id": reviewer,
                "submitted_at": "2026-11-30T12:00:00Z",
                "decision": "approve",
                "events": rows,
                "forbidden_events": ["error_dialog"],
                "notes": reviewer,
            }

        multi = Path(self.tmp.name) / "multi"
        make_multi(multi)
        for case_id in ("case-alpha", "case-beta"):
            round_data = rounds.create_round(
                multi, case_id, ["alice", "bob", "carol"], min_agreement=0.6
            )
            for reviewer, jump in (
                ("alice", "confirm"),
                ("bob", "confirm"),
                ("carol", "reject"),
            ):
                agreement.submit_review(
                    multi,
                    case_id,
                    ballot(multi, case_id, reviewer, ["confirm", jump]),
                    round_id=round_data["round_id"],
                )
            review.apply_adjudication(
                multi, case_id, min_agreement=0.6, round_id=round_data["round_id"]
            )
        first = export.build_bundle(multi, self.output)["summary"]
        restored = Path(self.tmp.name) / "multi-restored"
        export.import_bundle(self.output, restored)
        export.restore_media(restored / "dataset", multi)
        second = export.build_bundle(
            restored / "dataset", Path(self.tmp.name) / "multi-second.zip"
        )["summary"]
        for key in (
            "cases",
            "submissions",
            "historical_submissions",
            "rounds",
            "reviewers",
            "dataset_hash",
        ):
            self.assertEqual(first.get(key), second.get(key), key)
        ledger = restored / "dataset" / "annotation-reviews.jsonl"
        for line in ledger.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            annotation_path = Path(record["annotation_path"])
            self.assertTrue(annotation_path.is_file())
            self.assertEqual(annotation_path.parent, (restored / "dataset").resolve())
        restored_rounds = rounds.list_rounds(restored / "dataset")
        self.assertEqual(
            sorted(row["case_id"] for row in restored_rounds),
            ["case-alpha", "case-beta"],
        )

    def test_round_reference_failure_via_upper_case_namespace(self):
        restored = Path(self.tmp.name) / "dataset-case"
        restored.mkdir()
        (restored / "annotations").mkdir()
        digest = export._case_digest("case-1")
        (restored / "annotations" / f"{digest}.json").write_text("{}", encoding="utf-8")
        manifest = {
            "cases": [
                {"id": "case-1", "annotation": f"Independent-Reviews/x/{digest}.json"}
            ]
        }
        with self.assertRaisesRegex(export.ExportError, "独立审核目录"):
            export._rehome_declared_files(restored, manifest)

    def test_restore_media_rejects_stream_name_path(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        path = restored / "dataset" / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = "clip.mp4::$DATA"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "路径或哈希无效"):
            export.restore_media(restored / "dataset", self.root)

    def test_restore_media_dedupes_shared_source_reference(self):
        self.populate()
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        case = manifest["cases"][0]
        case["source"] = {
            "media": case["media"],
            "sha256": case["media_sha256"],
            "start_s": 0,
            "end_s": 3,
        }
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        result = export.restore_media(restored / "dataset", self.root)
        self.assertTrue(result["complete"])
        self.assertEqual(result["copied"], ["case-1"])
        self.assertEqual(result["already_present"], [])

    def test_rehome_requires_declared_members(self):
        restored = Path(self.tmp.name) / "dataset-missing"
        restored.mkdir()
        manifest = {"cases": [{"id": "case-1", "annotation": "case.json"}]}
        with self.assertRaisesRegex(export.ExportError, "缺少标注文件"):
            export._rehome_declared_files(restored, manifest)

    def test_restored_dataset_review_tools_see_rounds_and_votes(self):
        round_data = self.populate(adjudicate=False)
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        export.restore_media(restored_root, self.root)
        listed = rounds.list_rounds(restored_root)
        self.assertEqual([row["round_id"] for row in listed], [round_data["round_id"]])
        result = agreement.compute_agreement(
            restored_root,
            "case-1",
            min_agreement=0.6,
            round_id=round_data["round_id"],
        )
        self.assertEqual(result["reviewer_count"], 3)
        self.assertFalse((restored_root / "reviews" / "rounds").exists())
        self.assertFalse((restored_root / "reviews" / "submissions").exists())

    def test_verify_rejects_submission_with_unknown_round(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        names = sorted(
            name for name in payloads if name.startswith("reviews/submissions/")
        )
        record = json.loads(payloads[names[0]])
        record["round_id"] = "0" * 32
        payloads[names[0]] = json.dumps(record).encode()
        replacement = Path(self.tmp.name) / "orphan-round.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        with self.assertRaisesRegex(export.ExportError, "未知轮次"):
            export.verify_bundle(replacement)

    def _rebuild_with(self, replacement: Path, mutate) -> Path:
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        mutate(payloads)
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        return replacement

    def _reforge_declared_path(self, declared: str) -> Path:
        from agent_runtime.video_event_benchmark import _dataset_fingerprint

        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        manifest = json.loads(payloads["dataset/dataset.json"])
        manifest["cases"][0]["annotation"] = declared
        manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode()
        payloads["dataset/dataset.json"] = manifest_bytes
        summary = json.loads(payloads["summary.json"])
        fingerprint = [
            {
                "id": binding["case_id"],
                "media_sha256": binding["media_sha256"],
                "annotation_hash": binding["annotation_sha256"],
                "subtitle_hash": binding["subtitle_sha256"],
                "source": binding["source"],
            }
            for binding in summary["case_bindings"]
        ]
        summary["dataset_hash"] = _dataset_fingerprint(
            manifest["id"].strip(),
            manifest["version"].strip(),
            hashlib.sha256(manifest_bytes).hexdigest(),
            fingerprint,
        )
        payloads["summary.json"] = json.dumps(summary, ensure_ascii=False).encode()
        replacement = Path(self.tmp.name) / "reforged.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            archive.writestr(
                "SHA256SUMS",
                "".join(
                    f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                    for name, payload in payloads.items()
                    if name != "SHA256SUMS"
                ).encode(),
            )
        return replacement

    def test_subtitle_roundtrip_and_load(self):
        from agent_runtime import video_event_benchmark as benchmark

        subtitle = self.root / "clip.srt"
        subtitle.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n开始\n"
            "2\n00:00:01,000 --> 00:00:02,000\n跳转\n",
            encoding="utf-8",
        )
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"][0]["subtitles"] = subtitle.name
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        self.assertTrue((restored_root / "clip.srt").is_file())
        self.assertFalse((restored_root / "subtitles").exists())
        export.restore_media(restored_root, self.root)
        dataset = benchmark.load_dataset(restored_root)
        self.assertTrue(dataset["cases"][0].get("cues"))
        second = export.build_bundle(
            restored_root, Path(self.tmp.name) / "subtitle-second.zip"
        )["summary"]
        self.assertEqual(
            second["dataset_hash"],
            export.verify_bundle(self.output)["summary"]["dataset_hash"],
        )

    def test_export_rejects_reserved_declared_annotation_path(self):
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        reserved = self.root / "independent-reviews"
        reserved.mkdir()
        (self.root / "case.json").replace(reserved / "case.json")
        manifest["cases"][0]["annotation"] = "independent-reviews/case.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "独立审核目录"):
            export.build_bundle(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_export_and_verify_agree_on_declared_paths(self):
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["cases"][0]["annotation"] = "a/../case.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "路径无效"):
            export.build_bundle(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_verify_rejects_reserved_declared_annotation_path(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        reforged = self._reforge_declared_path("independent-reviews/x.json")
        with self.assertRaisesRegex(export.ExportError, "独立审核目录"):
            export.verify_bundle(reforged)

    def test_verify_rejects_dot_segment_declared_path(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        reforged = self._reforge_declared_path("a/../b.json")
        with self.assertRaisesRegex(export.ExportError, "路径无效"):
            export.verify_bundle(reforged)

    def test_verify_rejects_forged_submission_fields(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        names = None
        with zipfile.ZipFile(self.output) as archive:
            names = sorted(
                name
                for name in archive.namelist()
                if name.startswith("reviews/submissions/")
            )
        target = names[0]

        def mutate(payloads):
            record = json.loads(payloads[target])
            record["reviewer_id"] = ""
            payloads[target] = json.dumps(record).encode()

        replacement = self._rebuild_with(
            Path(self.tmp.name) / "forged-vote.zip", mutate
        )
        with self.assertRaises(export.ExportError):
            export.verify_bundle(replacement)

    def test_verify_rejects_submission_missing_decision(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output) as archive:
            target = sorted(
                name
                for name in archive.namelist()
                if name.startswith("reviews/submissions/")
            )[0]

        def mutate(payloads):
            record = json.loads(payloads[target])
            record.pop("decision", None)
            payloads[target] = json.dumps(record).encode()

        replacement = self._rebuild_with(
            Path(self.tmp.name) / "forged-decision.zip", mutate
        )
        with self.assertRaisesRegex(export.ExportError, "独立审核无效"):
            export.verify_bundle(replacement)

    def test_verify_rejects_deep_submission_member(self):
        self.populate()
        export.build_bundle(self.root, self.output)

        def mutate(payloads):
            names = [n for n in payloads if n.startswith("reviews/submissions/")]
            payloads[names[0].replace("/0001-", "/nested/0001-")] = payloads.pop(
                names[0]
            )

        replacement = self._rebuild_with(Path(self.tmp.name) / "deep.zip", mutate)
        with self.assertRaisesRegex(export.ExportError, "成员结构无效"):
            export.verify_bundle(replacement)

    def test_verify_rejects_stray_submission_member(self):
        self.populate()
        export.build_bundle(self.root, self.output)

        def mutate(payloads):
            payloads["reviews/submissions/loose.json"] = b"{}"

        replacement = self._rebuild_with(Path(self.tmp.name) / "stray.zip", mutate)
        with self.assertRaises(export.ExportError):
            export.verify_bundle(replacement)

    def test_verify_rejects_submission_count_mismatch(self):
        self.populate()
        export.build_bundle(self.root, self.output)

        def mutate(payloads):
            summary = json.loads(payloads["summary.json"])
            summary["submissions"] = 99
            payloads["summary.json"] = json.dumps(summary).encode()

        replacement = self._rebuild_with(Path(self.tmp.name) / "count.zip", mutate)
        with self.assertRaisesRegex(export.ExportError, "投票数"):
            export.verify_bundle(replacement)

    def test_rehome_rejects_reserved_namespace_declaration(self):
        restored = Path(self.tmp.name) / "dataset-reserved"
        restored.mkdir()
        (restored / "annotations").mkdir()
        digest = export._case_digest("case-1")
        (restored / "annotations" / f"{digest}.json").write_text("{}", encoding="utf-8")
        manifest = {
            "cases": [
                {
                    "id": "case-1",
                    "annotation": f"independent-reviews/rounds/{digest}.json",
                }
            ]
        }
        with self.assertRaisesRegex(export.ExportError, "独立审核目录"):
            export._rehome_declared_files(restored, manifest)

    def test_verify_rejects_unknown_member(self):
        self.populate()
        export.build_bundle(self.root, self.output)

        def mutate(payloads):
            payloads["dataset/annotations/evil.bin"] = b"\x00"

        replacement = self._rebuild_with(
            Path(self.tmp.name) / "evil-member.zip", mutate
        )
        with self.assertRaisesRegex(export.ExportError, "未知成员"):
            export.verify_bundle(replacement)

    def test_verify_rejects_forged_summary_ledger_flag(self):
        self.populate()
        export.build_bundle(self.root, self.output)

        def mutate(payloads):
            summary = json.loads(payloads["summary.json"])
            summary["ledger_included"] = not summary.get("ledger_included")
            payloads["summary.json"] = json.dumps(summary).encode()

        replacement = self._rebuild_with(Path(self.tmp.name) / "ledger.zip", mutate)
        with self.assertRaisesRegex(export.ExportError, "账本标记"):
            export.verify_bundle(replacement)

    def test_verify_rejects_forged_reviewer_count(self):
        self.populate()
        export.build_bundle(self.root, self.output)

        def mutate(payloads):
            summary = json.loads(payloads["summary.json"])
            summary["reviewers"] = 99
            payloads["summary.json"] = json.dumps(summary).encode()

        replacement = self._rebuild_with(Path(self.tmp.name) / "reviewers.zip", mutate)
        with self.assertRaisesRegex(export.ExportError, "审核者数"):
            export.verify_bundle(replacement)

    def test_export_rejects_vote_with_missing_round(self):
        round_data = self.populate()
        export.build_bundle(self.root, self.output)
        vote_dir = self.root / "independent-reviews" / export._case_digest("case-1")
        vote_path = sorted(vote_dir.glob("*.json"))[0]
        record = json.loads(vote_path.read_text(encoding="utf-8"))
        record["round_id"] = "0" * 32
        vote_path.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "不存在的轮次"):
            export.build_bundle(self.root, Path(self.tmp.name) / "second.zip")
        self.assertEqual(round_data["case_id"], "case-1")

    def test_restore_media_rejects_control_char_path(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        path = restored / "dataset" / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = "clip\x01.mp4"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "路径或哈希无效"):
            export.restore_media(restored / "dataset", self.root)

    def test_verify_rejects_deep_round_member(self):
        round_data = self.populate()
        export.build_bundle(self.root, self.output)
        target = f"reviews/rounds/{round_data['round_id']}.json"

        def mutate(payloads):
            payloads[target.replace("rounds/", "rounds/a/")] = payloads.pop(target)

        replacement = self._rebuild_with(Path(self.tmp.name) / "deep-round.zip", mutate)
        with self.assertRaisesRegex(export.ExportError, "未知成员"):
            export.verify_bundle(replacement)

    def test_export_and_verify_agree_on_upper_case_media_hash(self):
        round_data = self.populate()
        vote_dir = self.root / "independent-reviews" / export._case_digest("case-1")
        vote_path = sorted(vote_dir.glob("*.json"))[0]
        record = json.loads(vote_path.read_text(encoding="utf-8"))
        record["media_sha256"] = record["media_sha256"].upper()
        vote_path.write_text(json.dumps(record), encoding="utf-8")
        result = export.build_bundle(self.root, self.output)
        self.assertEqual(result["summary"]["submissions"], 3)
        verified = export.verify_bundle(self.output)
        self.assertEqual(verified["summary"]["submissions"], 3)
        self.assertEqual(verified["summary"]["rounds"], 1)
        self.assertEqual(round_data["case_id"], "case-1")

    def test_restored_ledger_supports_further_review(self):
        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "alice",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        export.restore_media(restored_root, self.root)
        ledger = restored_root / "annotation-reviews.jsonl"
        self.assertTrue(ledger.is_file())
        record = json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(record["dataset_root"], str(restored_root.resolve()))
        self.assertEqual(
            record["annotation_path"], str((restored_root / "case.json").resolve())
        )
        review.apply_review(
            restored_root,
            "case-1",
            "approve",
            "bob",
            notes="b",
            reviewed_at="2026-11-30T13:00:00Z",
        )
        self.assertEqual(len(ledger.read_text(encoding="utf-8").splitlines()), 4)

    def test_restored_ledger_snapshots_survive(self):
        from agent_runtime import video_review_reliability as reliability

        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "alice",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        export.restore_media(restored_root, self.root)
        snapshots = reliability._load_snapshots(
            restored_root,
            None,
            export.load_dataset(restored_root),
        )
        self.assertTrue(snapshots)

    def test_import_rejects_open_prepared_ledger(self):
        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "alice",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        lines = payloads["reviews/annotation-reviews.jsonl"].decode().splitlines()
        forged = json.loads(lines[0])
        forged["phase"] = "prepared"
        forged["review_id"] = "0" * 32
        forged["annotation_sha256_before"] = "1" * 64
        forged["annotation_sha256_after"] = "2" * 64
        forged["annotation_before_b64"] = "cHduZWQ="
        payloads["reviews/annotation-reviews.jsonl"] = (
            "\n".join([json.dumps(forged)] + lines[1:]) + "\n"
        ).encode()
        replacement = Path(self.tmp.name) / "forged-ledger.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        restored = Path(self.tmp.name) / "forged-restored"
        with self.assertRaisesRegex(export.ExportError, "未闭合"):
            export.import_bundle(replacement, restored)
        self.assertFalse(restored.exists())

    def test_import_rejects_unknown_ledger_schema(self):
        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "alice",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        lines = payloads["reviews/annotation-reviews.jsonl"].decode().splitlines()
        record = json.loads(lines[0])
        record["schema_version"] = "video-annotation-review-v9"
        payloads["reviews/annotation-reviews.jsonl"] = (
            json.dumps(record) + "\n"
        ).encode()
        replacement = Path(self.tmp.name) / "bad-schema.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        with self.assertRaisesRegex(export.ExportError, "版本无效"):
            export.import_bundle(replacement, Path(self.tmp.name) / "s-restored")

    def test_restored_ledger_archival_copy_removed(self):
        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "alice",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        self.assertFalse((restored / "reviews" / "annotation-reviews.jsonl").exists())
        self.assertTrue((restored / "dataset" / "annotation-reviews.jsonl").is_file())

    def _mutate_ledger(self, mutate):
        with zipfile.ZipFile(self.output) as source:
            payloads = {name: source.read(name) for name in source.namelist()}
        lines = payloads["reviews/annotation-reviews.jsonl"].decode().splitlines()
        payloads["reviews/annotation-reviews.jsonl"] = mutate(lines)
        with zipfile.ZipFile(Path(self.tmp.name) / "mut.zip", "w") as archive:
            for name, payload in payloads.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, payload)
            checksums = "".join(
                f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
                for name, payload in payloads.items()
                if name != "SHA256SUMS"
            )
            archive.writestr("SHA256SUMS", checksums.encode())
        return Path(self.tmp.name) / "mut.zip"

    def _approve_once(self):
        review.apply_review(
            self.root,
            "case-1",
            "approve",
            "alice",
            notes="ok",
            reviewed_at="2026-11-30T12:00:00Z",
        )
        export.build_bundle(self.root, self.output)

    def test_import_rejects_ledger_dataset_identity_mismatch(self):
        self._approve_once()

        def mutate(lines):
            record = json.loads(lines[0])
            record["dataset_id"] = "other-dataset"
            return (json.dumps(record) + "\n").encode()

        with self.assertRaisesRegex(export.ExportError, "身份不一致"):
            export.import_bundle(
                self._mutate_ledger(mutate), Path(self.tmp.name) / "r1"
            )

    def test_import_rejects_ledger_line_missing_phase(self):
        self._approve_once()

        def mutate(lines):
            record = json.loads(lines[0])
            record.pop("phase", None)
            return (json.dumps(record) + "\n").encode()

        with self.assertRaisesRegex(export.ExportError, "phase"):
            export.import_bundle(
                self._mutate_ledger(mutate), Path(self.tmp.name) / "r2"
            )

    def test_import_rejects_non_string_review_id(self):
        self._approve_once()

        def mutate(lines):
            record = json.loads(lines[0])
            record["review_id"] = [1, 2]
            return (json.dumps(record) + "\n").encode()

        with self.assertRaisesRegex(export.ExportError, "review_id"):
            export.import_bundle(
                self._mutate_ledger(mutate), Path(self.tmp.name) / "r3"
            )

    def test_import_rejects_trailing_dot_output(self):
        self._approve_once()
        with self.assertRaisesRegex(export.ExportError, "点或空格结尾"):
            export.import_bundle(self.output, Path(self.tmp.name) / "restored. ")

    def test_import_rejects_ledger_record_without_case_id(self):
        self._approve_once()

        def mutate(lines):
            record = json.loads(lines[0])
            record.pop("case_id", None)
            return (json.dumps(record) + "\n").encode()

        with self.assertRaises(export.ExportError):
            export.import_bundle(
                self._mutate_ledger(mutate), Path(self.tmp.name) / "r4"
            )

    def test_import_rejects_non_string_schema_version(self):
        self._approve_once()

        def mutate(lines):
            record = json.loads(lines[0])
            record["schema_version"] = ["x"]
            return (json.dumps(record) + "\n").encode()

        with self.assertRaises(export.ExportError):
            export.import_bundle(
                self._mutate_ledger(mutate), Path(self.tmp.name) / "r5"
            )

    def test_import_rejects_v2_record_without_phase(self):
        self._approve_once()

        def mutate(lines):
            record = json.loads(lines[0])
            record.pop("phase", None)
            record.pop("review_id", None)
            return (json.dumps(record) + "\n").encode()

        with self.assertRaises(export.ExportError):
            export.import_bundle(
                self._mutate_ledger(mutate), Path(self.tmp.name) / "r6"
            )

    def test_verify_rejects_duplicate_paths(self):
        path = Path(self.tmp.name) / "duplicate.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("summary.json", b"{}")
            archive.writestr("summary.json", b"{}")
        with self.assertRaisesRegex(export.ExportError, "重复路径"):
            export.verify_bundle(path)

    def test_verify_rejects_understated_member_size(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        raw = bytearray(self.output.read_bytes())
        target = b"summary.json"
        patched = False
        cursor = 0
        while True:
            cursor = raw.find(b"PK\x03\x04", cursor)
            if cursor < 0:
                break
            name_len = struct.unpack_from("<H", raw, cursor + 26)[0]
            name_start = cursor + 30
            if raw[name_start : name_start + name_len] == target:
                raw[cursor + 18 : cursor + 22] = struct.pack("<I", 1)
                raw[cursor + 22 : cursor + 26] = struct.pack("<I", 1)
                patched = True
            cursor += 4
        cursor = 0
        while True:
            cursor = raw.find(b"PK\x01\x02", cursor)
            if cursor < 0:
                break
            name_len = struct.unpack_from("<H", raw, cursor + 28)[0]
            name_start = cursor + 46
            if raw[name_start : name_start + name_len] == target:
                raw[cursor + 20 : cursor + 24] = struct.pack("<I", 1)
                raw[cursor + 24 : cursor + 28] = struct.pack("<I", 1)
                patched = True
            cursor += 4
        self.assertTrue(patched)
        self.output.write_bytes(raw)
        with self.assertRaises(export.ExportError):
            export.verify_bundle(self.output)

    def test_cli_verify_export(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        with patch("builtins.print"):
            code = review.main(
                [
                    "verify-export",
                    "--input",
                    str(self.output),
                ]
            )
        self.assertEqual(code, 0)

    def test_import_bundle_restores_audit_files_without_media(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        result = export.import_bundle(self.output, restored)
        self.assertTrue(result["media_required"])
        self.assertIn("case-1", result["media_missing"])
        self.assertTrue((restored / "dataset" / "dataset.json").is_file())
        self.assertTrue((restored / "summary.json").is_file())
        self.assertFalse((restored / "dataset" / "clip.mp4").exists())
        self.assertTrue((restored / "dataset" / "case.json").is_file())
        self.assertFalse((restored / "dataset" / "annotations").exists())

    def test_restored_dataset_loads_after_media_restore(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        export.restore_media(restored / "dataset", self.root)
        loaded = export.load_dataset(restored / "dataset")
        self.assertEqual(loaded["id"], "agreement-dataset")
        self.assertEqual(len(loaded["cases"]), 1)

    def test_restore_media_includes_source_media_reference(self):
        self.populate()
        manifest_path = self.root / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        source_media = self.root / "full.mp4"
        source_media.write_bytes(b"full source")
        manifest["cases"][0]["source"] = {
            "media": source_media.name,
            "sha256": hashlib.sha256(b"full source").hexdigest(),
            "start_s": 0,
            "end_s": 3,
        }
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        result = export.restore_media(restored / "dataset", self.root)
        self.assertTrue(result["complete"])
        self.assertTrue((restored / "dataset" / "full.mp4").is_file())
        second = export.restore_media(restored / "dataset", self.root)
        self.assertEqual(second["copied"], [])

    def test_import_bundle_rejects_replacement_after_verification(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        original = export.verify_bundle

        def verify_then_replace(path, **kwargs):
            result = original(path, **kwargs)
            replacement = Path(self.tmp.name) / "replaced.zip"
            with (
                zipfile.ZipFile(self.output) as source,
                zipfile.ZipFile(replacement, "w") as target,
            ):
                for name in source.namelist():
                    target.writestr(name, source.read(name))
                target.writestr("evil.json", b"{}")
            replacement.replace(self.output)
            return result

        with patch.object(export, "verify_bundle", side_effect=verify_then_replace):
            with self.assertRaisesRegex(export.ExportError, "未在 SHA256SUMS"):
                export.import_bundle(self.output, restored)
        self.assertFalse(restored.exists())

    def test_import_bundle_rejects_existing_output(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        restored.mkdir()
        marker = restored / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "已存在"):
            export.import_bundle(self.output, restored)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_cli_import_export(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        with patch("builtins.print"):
            code = review.main(
                [
                    "import-export",
                    "--input",
                    str(self.output),
                    "--output",
                    str(restored),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue((restored / "dataset" / "dataset.json").is_file())

    def test_restore_media_copies_by_hash_and_is_idempotent(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        first = export.restore_media(restored_root, self.root)
        self.assertTrue(first["complete"])
        self.assertEqual(first["copied"], ["case-1"])
        second = export.restore_media(restored_root, self.root)
        self.assertEqual(second["copied"], [])
        self.assertEqual(second["already_present"], ["case-1"])
        self.assertTrue((restored_root / "clip.mp4").is_file())

    def test_restore_media_prefers_present_target_when_source_missing(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        export.restore_media(restored_root, self.root)
        (self.root / "clip.mp4").unlink()
        result = export.restore_media(restored_root, self.root)
        self.assertTrue(result["complete"])
        self.assertEqual(result["copied"], [])
        self.assertEqual(result["already_present"], ["case-1"])

    def test_restore_media_rejects_symlink_target(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        link = restored_root / "clip.mp4"
        original = type(link).is_symlink
        with patch.object(
            type(link),
            "is_symlink",
            lambda self: self == link or original(self),
        ):
            with self.assertRaisesRegex(export.ExportError, "不是普通文件"):
                export.restore_media(restored_root, self.root)

    def test_restore_media_rejects_absolute_or_drive_path(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        path = restored / "dataset" / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = str(self.root / "clip.mp4")
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "路径或哈希无效"):
            export.restore_media(restored / "dataset", self.root)

    def test_restore_media_rejects_linked_parent_directory(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        restored_root = restored / "dataset"
        nested = restored_root / "nested"
        nested.mkdir()
        path = restored_root / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = "nested/clip.mp4"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        original = type(nested).is_symlink
        with patch.object(
            type(nested),
            "is_symlink",
            lambda self: self == nested or original(self),
        ):
            with self.assertRaisesRegex(export.ExportError, "不是普通文件"):
                export.restore_media(restored_root, self.root)

    def test_restore_media_rejects_path_escape(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        path = restored / "dataset" / "dataset.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["cases"][0]["media"] = "../escape.mp4"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(export.ExportError, "路径或哈希无效"):
            export.restore_media(restored / "dataset", self.root)

    def test_restore_media_rejects_hash_mismatch(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        (self.root / "clip.mp4").write_bytes(b"tampered")
        with self.assertRaisesRegex(export.ExportError, "源媒体哈希"):
            export.restore_media(restored / "dataset", self.root)

    def test_cli_restore_media(self):
        self.populate()
        export.build_bundle(self.root, self.output)
        restored = Path(self.tmp.name) / "restored"
        export.import_bundle(self.output, restored)
        with patch("builtins.print"):
            code = review.main(
                [
                    "restore-media",
                    "--restored",
                    str(restored / "dataset"),
                    "--source",
                    str(self.root),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue((restored / "dataset" / "clip.mp4").is_file())

    def test_cli_export_is_read_only_for_dataset(self):
        self.populate()
        before = (self.root / "case.json").read_bytes()
        with patch("builtins.print"):
            code = review.main(
                [
                    "--dataset",
                    str(self.root),
                    "export",
                    "--output",
                    str(self.output),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "case.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
