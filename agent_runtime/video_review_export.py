"""Self-contained audit ZIP export for the video-annotation review pipeline."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from .video_annotation_review import _fsync_directory
from .video_event_benchmark import (
    DATASET_SCHEMA_VERSION,
    _dataset_fingerprint,
    load_dataset,
    sha256_file,
)
from .video_review_agreement import (
    SUBMISSION_SCHEMA_VERSION,
    _case_directory,
    _read_record,
)
from .video_review_packet import (
    _directory_identity,
    _pin_directory,
    _publish_noreplace,
    _reject_output_links,
)
from .video_review_rounds import (
    _validate_round,
    list_rounds,
    resolve_submissions_root,
)

BUNDLE_SCHEMA_VERSION = "video-review-audit-bundle-v1"
MAX_BUNDLE_BYTES = 200 * 1024 * 1024
MAX_BUNDLE_FILES = 20_000
MAX_LEDGER_BYTES = 50 * 1024 * 1024
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class ExportError(ValueError):
    pass


def _case_digest(case_id: str) -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, "docmind-case:" + case_id).hex


def _read_stable(path: Path, name: str, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ExportError(f"审计包文件无法读取：{name}：{exc}") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not os.path.isfile(path) or getattr(info, "st_nlink", 1) != 1:
            raise ExportError(f"审计包文件必须是普通文件：{name}")
        if os.name == "nt" and getattr(os.lstat(path), "st_file_attributes", 0) & 0x400:
            raise ExportError(f"审计包文件不能是重解析点：{name}")
        if info.st_size > limit:
            raise ExportError(f"审计包文件超过上限：{name}")
        payload = handle.read(limit + 1)
    if len(payload) > limit:
        raise ExportError(f"审计包文件超过上限：{name}")
    return payload


def _safe_name(filename: str) -> str:
    value = _SAFE_NAME_RE.sub("_", filename).strip("._")
    return value[:120] or "file.json"


def _summary(
    dataset: dict[str, Any],
    rounds: list[dict[str, Any]],
    submissions: list[dict[str, Any]],
    *,
    ledger_included: bool,
) -> dict[str, Any]:
    reviewers = {
        row.get("reviewer_id") for row in submissions if row.get("reviewer_id")
    }
    current_hashes = {
        (case["id"], case["annotation"]["review"]["content_sha256"])
        for case in dataset["cases"]
    }
    current = [
        row
        for row in submissions
        if (row.get("case_id"), row.get("annotation_content_sha256")) in current_hashes
    ]
    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "cases": len(dataset["cases"]),
        "events": sum(len(case["annotation"]["events"]) for case in dataset["cases"]),
        "gold_cases": sum(
            1
            for case in dataset["cases"]
            if case["annotation"]["review"]["gold_eligible"]
        ),
        "rounds": len(rounds),
        "open_rounds": sum(1 for row in rounds if row["status"] == "open"),
        "closed_rounds": sum(1 for row in rounds if row["status"] == "closed"),
        "submissions": len(current),
        "historical_submissions": len(submissions) - len(current),
        "reviewers": len(reviewers),
        "media_included": False,
        "ledger_included": ledger_included,
        "case_bindings": [
            {
                "case_id": case["id"],
                "media_sha256": case["media_sha256"],
                "annotation_sha256": case["annotation_hash"],
                "subtitle_sha256": case.get("subtitle_hash", ""),
                "source": (
                    {
                        "sha256": case["source"]["sha256"],
                        "start_s": case["source"]["start_s"],
                        "end_s": case["source"]["end_s"],
                    }
                    if case.get("source")
                    else None
                ),
                "events": len(case["annotation"]["events"]),
                "gold_eligible": case["annotation"]["review"]["gold_eligible"],
            }
            for case in dataset["cases"]
        ],
    }


def _submission_records(
    dataset: dict[str, Any],
    base: Path,
    round_ids: set[str] | None = None,
) -> list[tuple[str, Path, dict[str, Any]]]:
    records = []
    seen = set()
    identities: set[tuple[str, str, str, str, str]] = set()
    known_rounds = round_ids or set()
    for case in dataset["cases"]:
        directories = [_case_directory(base, case["id"])]
        legacy = _case_directory(base / "independent-reviews", case["id"])
        if legacy != directories[0] and legacy.exists():
            directories.append(legacy)
        for directory in directories:
            if not directory.exists():
                continue
            if (
                directory.is_symlink()
                or getattr(os.lstat(directory), "st_file_attributes", 0) & 0x400
            ):
                raise ExportError("独立审核目录不能包含链接。")
            for path in sorted(directory.glob("*.json")):
                resolved = path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                record = _read_record(path)
                record_media = record.get("media_sha256")
                if (
                    record.get("dataset_id") != dataset["id"]
                    or record.get("dataset_version") != dataset["version"]
                    or record.get("case_id") != case["id"]
                    or not isinstance(record_media, str)
                    or record_media.lower() != case["media_sha256"]
                ):
                    continue
                record_round = record.get("round_id", "ad-hoc")
                if record_round != "ad-hoc" and (
                    not isinstance(record_round, str)
                    or record_round not in known_rounds
                ):
                    raise ExportError(
                        f"独立审核引用了不存在的轮次：{case['id']}：{record_round}"
                    )
                identity = (
                    case["id"],
                    str(record.get("reviewer_id") or "").strip(),
                    str(record.get("annotation_content_sha256") or "").strip().lower(),
                    str(record.get("media_sha256") or "").strip().lower(),
                    str(record_round),
                )
                if identity in identities:
                    continue
                identities.add(identity)
                records.append((case["id"], path, record))
                if len(records) > MAX_BUNDLE_FILES:
                    raise ExportError("独立审核文件数量超过审计包上限。")
    return records


def _append_entry(
    entries: list[tuple[str, bytes]],
    seen: set[str],
    name: str,
    payload: bytes,
    total_bytes: int,
) -> int:
    if name in seen:
        raise ExportError(f"审计包路径重复：{name}")
    if len(entries) + 1 > MAX_BUNDLE_FILES:
        raise ExportError("审计包文件数量超过上限。")
    total_bytes += len(payload)
    if total_bytes > MAX_BUNDLE_BYTES:
        raise ExportError("审计包展开大小超过 200MB 上限。")
    seen.add(name)
    entries.append((name, payload))
    return total_bytes


def _publish_file_noreplace(temporary: Path, output: Path) -> None:
    try:
        os.link(temporary, output)
        return
    except FileExistsError as exc:
        raise ExportError("审计包输出文件已存在。") from exc
    except OSError:
        pass
    try:
        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ExportError("审计包输出文件已存在。") from exc
    try:
        with os.fdopen(fd, "wb") as target, open(temporary, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
    except BaseException:
        output.unlink(missing_ok=True)
        raise


_ZIP_ERRORS = (
    KeyError,
    OSError,
    RuntimeError,
    NotImplementedError,
    EOFError,
    zipfile.BadZipFile,
    zlib.error,
)


def _member_limit(name: str) -> int:
    if name == "dataset/dataset.json":
        return 1024 * 1024
    if name == "summary.json" or name == "SHA256SUMS":
        return 1024 * 1024
    if (
        name.startswith("dataset/annotations/")
        or name.startswith("dataset/subtitles/")
        or name.startswith("reviews/submissions/")
    ):
        return 1024 * 1024
    if name.startswith("reviews/rounds/"):
        return 64 * 1024
    if name == "reviews/annotation-reviews.jsonl":
        return MAX_LEDGER_BYTES
    raise ExportError(f"审计包包含未知路径：{name}")


def _read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    limit = _member_limit(name)
    try:
        info = archive.getinfo(name)
        if info.file_size > limit:
            raise ExportError(f"审计包文件超过上限：{name}")
        with archive.open(name) as handle:
            payload = handle.read(limit + 1)
    except _ZIP_ERRORS as exc:
        raise ExportError(f"审计包文件无法读取：{name}：{exc}") from exc
    if len(payload) > limit:
        raise ExportError(f"审计包文件实际大小超过上限：{name}")
    return payload


def _member_sha256(archive: zipfile.ZipFile, name: str) -> tuple[str, int]:
    limit = _member_limit(name)
    digest = hashlib.sha256()
    total = 0
    try:
        info = archive.getinfo(name)
        if info.file_size > limit:
            raise ExportError(f"审计包文件超过上限：{name}")
        with archive.open(name) as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                total += len(chunk)
                if total > limit:
                    raise ExportError(f"审计包文件实际大小超过上限：{name}")
                digest.update(chunk)
    except _ZIP_ERRORS as exc:
        raise ExportError(f"审计包文件无法读取：{name}：{exc}") from exc
    return digest.hexdigest(), total


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_bundle(
    bundle_path: str | Path, *, _with_checksums: bool = False
) -> dict[str, Any]:
    from .video_events import AnnotationError, validate_annotation

    path = Path(bundle_path)
    if not path.is_file():
        raise ExportError("审计包文件不存在。")
    if path.is_symlink():
        raise ExportError("审计包不能是符号链接。")
    if path.stat().st_size > MAX_BUNDLE_BYTES:
        raise ExportError("审计包文件超过 200MB 上限。")
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ExportError(f"审计包 ZIP 无法打开：{exc}") from exc
    with archive:
        infos = archive.infolist()
        if len({info.filename for info in infos}) != len(infos):
            raise ExportError("审计包包含重复路径。")
        if len(infos) > MAX_BUNDLE_FILES + 1:
            raise ExportError("审计包条目数超过上限。")
        total = 0
        file_names = set()
        for info in infos:
            name = info.filename
            if (
                not name
                or name.startswith("/")
                or "\\" in name
                or ":" in name
                or any(part in {"", ".", ".."} for part in name.split("/"))
            ):
                raise ExportError(f"审计包路径不安全：{name}")
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if file_type not in {0, stat.S_IFREG}:
                raise ExportError(f"审计包只能包含普通文件：{name}")
            if info.is_dir():
                raise ExportError(f"审计包不能包含目录条目：{name}")
            total += info.file_size
            if total > MAX_BUNDLE_BYTES:
                raise ExportError("审计包展开大小超过 200MB 上限。")
            file_names.add(name)
            _member_limit(name)
        required = {"dataset/dataset.json", "summary.json", "SHA256SUMS"}
        if not required.issubset(file_names):
            raise ExportError("审计包缺少必需文件。")
        try:
            checksum_rows = (
                _read_member(archive, "SHA256SUMS").decode("utf-8").splitlines()
            )
        except UnicodeDecodeError as exc:
            raise ExportError("审计包 SHA256SUMS 无法读取。") from exc
        checksums = {}
        for line_number, line in enumerate(checksum_rows, start=1):
            if not line.strip():
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
                raise ExportError(f"SHA256SUMS 第 {line_number} 行无效。")
            if parts[1] in checksums:
                raise ExportError("SHA256SUMS 包含重复路径。")
            checksums[parts[1]] = parts[0]
        if set(checksums) != file_names - {"SHA256SUMS"}:
            raise ExportError("SHA256SUMS 未完整覆盖审计包文件。")
        actual_total = 0
        for name, expected in checksums.items():
            actual, member_bytes = _member_sha256(archive, name)
            actual_total += member_bytes
            if actual_total > MAX_BUNDLE_BYTES:
                raise ExportError("审计包实际展开大小超过 200MB 上限。")
            if actual != expected:
                raise ExportError(f"审计包文件哈希不一致：{name}")
        total = actual_total
        try:
            summary = json.loads(_read_member(archive, "summary.json"))
            dataset_manifest = json.loads(_read_member(archive, "dataset/dataset.json"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExportError("审计包摘要或数据集清单无法解析。") from exc
        if (
            not isinstance(summary, dict)
            or summary.get("schema_version") != BUNDLE_SCHEMA_VERSION
            or not isinstance(dataset_manifest, dict)
            or dataset_manifest.get("schema_version") != DATASET_SCHEMA_VERSION
            or not isinstance(dataset_manifest.get("cases"), list)
            or not dataset_manifest["cases"]
        ):
            raise ExportError("审计包摘要或数据集清单版本无效。")
        for key in ("id", "version"):
            if (
                str(summary.get(f"dataset_{key}") or "").strip()
                != str(dataset_manifest.get(key) or "").strip()
            ):
                raise ExportError(f"审计包摘要 dataset_{key} 与清单不一致。")
        annotations = [
            name
            for name in file_names
            if name.startswith("dataset/annotations/") and name.endswith(".json")
        ]
        annotation_specs = {}
        for name in annotations:
            payload = _read_member(archive, name)
            try:
                spec = validate_annotation(json.loads(payload))
            except (UnicodeDecodeError, json.JSONDecodeError, AnnotationError) as exc:
                raise ExportError(f"审计包标注无效：{name}") from exc
            annotation_specs[name] = (spec, hashlib.sha256(payload).hexdigest())
        manifest_cases = {
            _case_digest(str(row.get("id") or "").strip()): row
            for row in dataset_manifest["cases"]
            if isinstance(row, dict)
        }
        if len(manifest_cases) != len(dataset_manifest["cases"]):
            raise ExportError("数据集清单用例 ID 无效或重复。")
        if set(manifest_cases) != {
            name.rsplit("/", 1)[-1][:-5] for name in annotation_specs
        }:
            raise ExportError("审计包标注文件与数据集清单用例不一致。")
        fingerprint_cases = []
        expected_bindings = []
        expected_events = 0
        expected_gold = 0
        for case_digest, row in manifest_cases.items():
            spec, annotation_sha = annotation_specs[
                f"dataset/annotations/{case_digest}.json"
            ]
            subtitle_sha = ""
            subtitle_name = str(row.get("subtitles") or "").strip()
            if subtitle_name:
                subtitle_ref = (
                    f"dataset/subtitles/{case_digest}{Path(subtitle_name).suffix}"
                )
                subtitle_sha = hashlib.sha256(
                    _read_member(archive, subtitle_ref)
                ).hexdigest()
            source = row.get("source")
            source_summary = None
            if isinstance(source, dict):
                try:
                    start_s = float(source.get("start_s"))
                    end_s = float(source.get("end_s"))
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ExportError("审计包 source 区间不是数字。") from exc
                if (
                    not math.isfinite(start_s)
                    or not math.isfinite(end_s)
                    or start_s < 0
                    or end_s <= start_s
                ):
                    raise ExportError("审计包 source 区间无效。")
                source_summary = {
                    "sha256": str(source.get("sha256") or "").strip().lower(),
                    "start_s": start_s,
                    "end_s": end_s,
                }
            elif source is not None:
                raise ExportError("审计包 source 必须是对象。")
            case_id = str(row.get("id") or "").strip()
            media_sha = str(row.get("media_sha256") or "").strip().lower()
            events = len(spec["events"])
            gold = spec["review"]["gold_eligible"]
            expected_events += events
            expected_gold += 1 if gold else 0
            fingerprint_cases.append(
                {
                    "id": case_id,
                    "media_sha256": media_sha,
                    "annotation_hash": annotation_sha,
                    "subtitle_hash": subtitle_sha,
                    "source": source_summary,
                }
            )
            expected_bindings.append(
                {
                    "case_id": case_id,
                    "media_sha256": media_sha,
                    "annotation_sha256": annotation_sha,
                    "subtitle_sha256": subtitle_sha,
                    "source": source_summary,
                    "events": events,
                    "gold_eligible": gold,
                }
            )
        if summary.get("cases") != len(annotations):
            raise ExportError("审计包摘要用例数与标注文件数不一致。")
        if summary.get("case_bindings") != expected_bindings:
            raise ExportError("审计包摘要用例绑定与标注内容不一致。")
        if summary.get("events") != expected_events:
            raise ExportError("审计包摘要事件数与标注内容不一致。")
        if summary.get("gold_cases") != expected_gold:
            raise ExportError("审计包摘要金标准数与标注内容不一致。")
        expected_hash = _dataset_fingerprint(
            str(dataset_manifest.get("id") or "").strip(),
            str(dataset_manifest.get("version") or "").strip(),
            hashlib.sha256(_read_member(archive, "dataset/dataset.json")).hexdigest(),
            fingerprint_cases,
        )
        if summary.get("dataset_hash") != expected_hash:
            raise ExportError("审计包摘要 dataset_hash 与清单/标注不一致。")
        review_cases = {}
        for case_digest, row in manifest_cases.items():
            spec, _sha = annotation_specs[f"dataset/annotations/{case_digest}.json"]
            case_id = str(row.get("id") or "").strip()
            review_cases[case_id] = {
                "id": case_id,
                "media_sha256": str(row.get("media_sha256") or "").strip().lower(),
                "annotation_content_sha256": spec["review"]["content_sha256"],
                "annotation": spec,
            }
        _verify_review_members(
            archive,
            file_names,
            dataset_manifest,
            summary,
            review_cases,
        )
        _verify_member_set(file_names, dataset_manifest, summary)
        _verify_declared_paths(dataset_manifest)
        digest = _file_sha256(path)
        result = {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "path": str(path),
            "sha256": digest,
            "files": len(file_names),
            "expanded_bytes": total,
            "summary": summary,
        }
        if _with_checksums:
            result["_member_checksums"] = checksums
        return result


def _verify_member_set(
    file_names: set[str],
    manifest: dict[str, Any],
    summary: dict[str, Any],
) -> None:
    subtitle_suffixes = {".srt", ".vtt", ".json"}
    annotated_digests = {
        _case_digest(str(row.get("id") or "").strip())
        for row in manifest["cases"]
        if isinstance(row, dict)
    }
    allowed = {"dataset/dataset.json", "summary.json", "SHA256SUMS"}
    allowed |= {f"dataset/annotations/{digest}.json" for digest in annotated_digests}
    for row in manifest["cases"]:
        if not isinstance(row, dict):
            continue
        subtitles = str(row.get("subtitles") or "").strip()
        if subtitles:
            digest = _case_digest(str(row.get("id") or "").strip())
            suffix = Path(subtitles).suffix.lower()
            if suffix not in subtitle_suffixes:
                raise ExportError(f"审计包字幕扩展名不受支持：{subtitles}")
            allowed.add(f"dataset/subtitles/{digest}{Path(subtitles).suffix}")
    if "reviews/annotation-reviews.jsonl" in file_names:
        allowed.add("reviews/annotation-reviews.jsonl")
    for name in file_names:
        if name in allowed:
            continue
        if (
            name.startswith("reviews/rounds/")
            and name.count("/") == 2
            and name.endswith(".json")
            and re.fullmatch(r"[0-9a-f]{32}\.json", name.rsplit("/", 1)[-1])
        ):
            continue
        if name.startswith("reviews/submissions/") and name.endswith(".json"):
            parts = name.split("/")
            if (
                len(parts) == 4
                and parts[2] in annotated_digests
                and re.fullmatch(r"\d{4}-.+\.json", parts[3])
            ):
                continue
        raise ExportError(f"审计包包含未知成员：{name}")


def _verify_declared_paths(manifest: dict[str, Any]) -> None:
    def check(value: str, case_id: Any, role: str) -> None:
        if not value:
            return
        if (
            any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
            or ":" in value
            or "\\" in value
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            raise ExportError(f"用例 {case_id} {role}声明路径无效：{value}")
        raw = Path(value)
        if raw.is_absolute() or raw.anchor or raw.drive:
            raise ExportError(f"用例 {case_id} {role}声明路径无效：{value}")
        if _reserved_first_segment(value) == "independent-reviews":
            raise ExportError(f"审计包 {role}声明路径占用了独立审核目录：{value}")
        if value.casefold().rstrip(" .") == "annotation-reviews.jsonl":
            raise ExportError(f"审计包 {role}声明路径占用了审核账本：{value}")

    for row in manifest.get("cases", []):
        if not isinstance(row, dict):
            continue
        case_id = row.get("id")
        check(str(row.get("annotation") or "").strip(), case_id, "标注")
        check(str(row.get("subtitles") or "").strip(), case_id, "字幕")


def _verify_review_members(
    archive: zipfile.ZipFile,
    file_names: set[str],
    manifest: dict[str, Any],
    summary: dict[str, Any],
    review_cases: dict[str, dict[str, Any]],
) -> None:
    from .video_review_agreement import _validate_submission

    dataset_id = str(manifest.get("id") or "").strip()
    dataset_version = str(manifest.get("version") or "").strip()
    dataset = {"id": dataset_id, "version": dataset_version}
    round_names = sorted(
        name
        for name in file_names
        if name.startswith("reviews/rounds/") and name.endswith(".json")
    )
    rounds_seen: dict[str, dict[str, Any]] = {}
    for name in round_names:
        try:
            row = _validate_round(json.loads(_read_member(archive, name)))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ExportError(f"审计包轮次无效：{name}") from exc
        case = review_cases.get(row["case_id"])
        if (
            row["dataset_id"] != dataset_id
            or row["dataset_version"] != dataset_version
            or case is None
            or row["media_sha256"] != case["media_sha256"]
        ):
            raise ExportError(f"审计包轮次不属于当前数据集：{name}")
        if row["round_id"] != name.rsplit("/", 1)[-1][:-5]:
            raise ExportError(f"审计包轮次文件名与 ID 不一致：{name}")
        if row["round_id"] in rounds_seen:
            raise ExportError(f"审计包轮次重复：{row['round_id']}")
        rounds_seen[row["round_id"]] = row
    if summary.get("rounds") != len(round_names):
        raise ExportError("审计包摘要轮次数与轮次文件数不一致。")

    submission_names = sorted(
        name
        for name in file_names
        if name.startswith("reviews/submissions/") and name.endswith(".json")
    )
    identities: dict[tuple[str, str, str, str, str], str] = {}
    current_votes = 0
    for name in submission_names:
        if len(name.split("/")) != 4:
            raise ExportError(f"审计包独立审核成员结构无效：{name}")
        try:
            record = json.loads(_read_member(archive, name))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExportError(f"审计包独立审核无法解析：{name}") from exc
        if (
            not isinstance(record, dict)
            or record.get("schema_version") != SUBMISSION_SCHEMA_VERSION
        ):
            raise ExportError(f"审计包独立审核版本无效：{name}")
        if (
            record.get("dataset_id") != dataset_id
            or record.get("dataset_version") != dataset_version
        ):
            raise ExportError(f"审计包独立审核不属于当前数据集：{name}")
        case_id = str(record.get("case_id") or "").strip()
        case = review_cases.get(case_id)
        if case is None:
            raise ExportError(f"审计包独立审核用例无效：{name}")
        reviewer_id = record.get("reviewer_id")
        if not isinstance(reviewer_id, str) or not 1 <= len(reviewer_id.strip()) <= 120:
            raise ExportError(f"审计包独立审核审核者无效：{name}")
        round_id = record.get("round_id", "ad-hoc")
        if round_id != "ad-hoc":
            if not isinstance(round_id, str) or round_id not in rounds_seen:
                raise ExportError(f"审计包独立审核引用了未知轮次：{name}")
            if rounds_seen[round_id]["case_id"] != case_id:
                raise ExportError(f"审计包独立审核与轮次用例不一致：{name}")
        content_sha = record.get("annotation_content_sha256")
        media_sha = record.get("media_sha256")
        if (
            not isinstance(content_sha, str)
            or not re.fullmatch(r"[0-9a-f]{64}", content_sha.lower())
            or not isinstance(media_sha, str)
            or media_sha.lower() != case["media_sha256"]
        ):
            raise ExportError(f"审计包独立审核哈希无效：{name}")
        normalized_content = content_sha.lower()
        is_current = content_sha == case["annotation_content_sha256"]
        if is_current:
            try:
                _validate_submission(
                    {**record, "media_sha256": media_sha.lower()}, dataset, case
                )
            except ValueError as exc:
                raise ExportError(f"审计包独立审核无效：{name}：{exc}") from exc
        key = (
            case_id,
            reviewer_id.strip(),
            normalized_content,
            media_sha.lower(),
            round_id,
        )
        digest = hashlib.sha256(_read_member(archive, name)).hexdigest()
        if key in identities:
            if identities[key] != digest:
                raise ExportError(f"审计包独立审核身份冲突：{name}")
            continue
        identities[key] = digest
        if is_current:
            current_votes += 1
    if summary.get("submissions") != current_votes:
        raise ExportError("审计包摘要投票数与独立审核文件数不一致。")
    reviewers = {key[1] for key in identities}
    if summary.get("reviewers") != len(reviewers):
        raise ExportError("审计包摘要审核者数与独立审核文件数不一致。")
    if summary.get("historical_submissions") != len(identities) - current_votes:
        raise ExportError("审计包摘要历史投票数与独立审核文件数不一致。")
    if summary.get("media_included") is not False:
        raise ExportError("审计包摘要媒体标记不合法。")
    if summary.get("ledger_included") is not (
        "reviews/annotation-reviews.jsonl" in file_names
    ):
        raise ExportError("审计包摘要账本标记与实际文件不一致。")


def _rehome_review_records(
    bundle_root: Path, dataset_dir: Path, manifest: dict[str, Any]
) -> None:
    from .video_review_agreement import _reviewer_path

    dataset_id = str(manifest.get("id") or "").strip()
    dataset_version = str(manifest.get("version") or "").strip()
    cases = {
        str(row.get("id") or "").strip(): row
        for row in manifest.get("cases", [])
        if isinstance(row, dict)
    }
    base = dataset_dir / "independent-reviews"
    rounds_dir = bundle_root / "reviews" / "rounds"
    submissions_dir = bundle_root / "reviews" / "submissions"

    if rounds_dir.is_dir():
        for path in sorted(rounds_dir.glob("*.json")):
            try:
                row = _validate_round(json.loads(path.read_bytes()))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
                raise ExportError(f"审计包轮次无法解析：{path.name}") from None
            if (
                row["dataset_id"] != dataset_id
                or row["dataset_version"] != dataset_version
                or row["case_id"] not in cases
            ):
                raise ExportError(f"审计包轮次不属于当前数据集：{path.name}")
            if row["round_id"] != path.stem:
                raise ExportError(f"审计包轮次文件名与 ID 不一致：{path.name}")
            target = base / "rounds" / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ExportError(f"审计包轮次重复：{path.name}")
            path.replace(target)
        if not any(rounds_dir.iterdir()):
            rounds_dir.rmdir()

    if submissions_dir.is_dir():
        for case_dir in sorted(submissions_dir.iterdir()):
            if not case_dir.is_dir():
                raise ExportError("审计包独立审核成员结构无效。")
            for path in sorted(case_dir.glob("*.json")):
                try:
                    record = _read_record(path)
                except ValueError as exc:
                    raise ExportError(f"审计包独立审核无法解析：{path.name}") from exc
                if record.get("schema_version") != SUBMISSION_SCHEMA_VERSION:
                    raise ExportError(f"审计包独立审核版本无效：{path.name}")
                case_id = str(record.get("case_id") or "").strip()
                if case_id not in cases:
                    raise ExportError(f"审计包独立审核用例无效：{path.name}")
                if (
                    record.get("dataset_id") != dataset_id
                    or record.get("dataset_version") != dataset_version
                ):
                    raise ExportError(f"审计包独立审核不属于当前数据集：{path.name}")
                target = _reviewer_path(
                    base,
                    dataset_id,
                    dataset_version,
                    case_id,
                    str(record.get("reviewer_id") or "").strip(),
                    str(record.get("annotation_content_sha256") or "").strip(),
                    str(record.get("media_sha256") or "").strip(),
                    str(record.get("round_id") or "ad-hoc"),
                )
                if target.exists():
                    if target.is_file() and target.read_bytes() == path.read_bytes():
                        path.unlink()
                        continue
                    raise ExportError(f"审计包独立审核重复：{path.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                path.replace(target)
            if not any(case_dir.iterdir()):
                case_dir.rmdir()
        if not any(submissions_dir.iterdir()):
            submissions_dir.rmdir()

    reviews_dir = bundle_root / "reviews"
    if reviews_dir.is_dir():
        for leftover in ("rounds", "submissions"):
            remaining = reviews_dir / leftover
            if remaining.is_dir() and not any(remaining.iterdir()):
                remaining.rmdir()


def _reserved_first_segment(relative: str) -> str:
    return relative.split("/", 1)[0].casefold().rstrip(" .")


def _rehome_declared_files(dataset_dir: Path, manifest: dict[str, Any]) -> None:
    def move(digest: str, declared: str, source_dir: str, suffix: str, role: str):
        relative = declared.strip()
        source = dataset_dir / source_dir / f"{digest}{suffix}"
        if not relative:
            if source.is_file():
                raise ExportError(f"审计包用例 {digest} 缺少 {role}声明路径。")
            return
        if _reserved_first_segment(relative) == "independent-reviews":
            raise ExportError(f"审计包 {role}声明路径占用了独立审核目录：{relative}")
        if relative.casefold().rstrip(" .") == "annotation-reviews.jsonl":
            raise ExportError(f"审计包 {role}声明路径占用了审核账本：{relative}")
        if not source.is_file():
            raise ExportError(f"审计包用例 {digest} 缺少{role}文件。")
        target = _safe_dataset_child(dataset_dir, relative, digest, role)
        if target == source:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if not target.is_file() or target.read_bytes() != source.read_bytes():
                raise ExportError(f"审计包 {role}声明路径冲突：{relative}")
            source.unlink()
            return
        try:
            source.replace(target)
        except OSError as exc:
            raise ExportError(
                f"审计包 {role}声明路径无法写入：{relative}：{exc}"
            ) from exc

    for row in manifest.get("cases", []):
        if not isinstance(row, dict):
            continue
        digest = _case_digest(str(row.get("id") or "").strip())
        move(
            digest,
            str(row.get("annotation") or ""),
            "annotations",
            ".json",
            "标注",
        )
        subtitles = str(row.get("subtitles") or "")
        move(
            digest,
            subtitles,
            "subtitles",
            Path(subtitles).suffix,
            "字幕",
        )
    for folder in (dataset_dir / "annotations", dataset_dir / "subtitles"):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def _rehome_ledger(
    bundle_root: Path,
    dataset_dir: Path,
    final_dataset_root: Path,
    manifest: dict[str, Any],
) -> None:
    source = bundle_root / "reviews" / "annotation-reviews.jsonl"
    if not source.is_file():
        return
    from .video_annotation_review import (
        LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
        REVIEW_LEDGER_SCHEMA_VERSION,
        _validate_ledger_chain,
        _validate_legacy_ledger,
    )

    schemas = {LEGACY_REVIEW_LEDGER_SCHEMA_VERSION, REVIEW_LEDGER_SCHEMA_VERSION}
    dataset_id = str(manifest.get("id") or "").strip()
    dataset_version = str(manifest.get("version") or "").strip()
    case_annotation: dict[str, str] = {}
    case_media: dict[str, str] = {}
    for row in manifest.get("cases", []):
        if not isinstance(row, dict):
            continue
        declared = str(row.get("annotation") or "").strip()
        try:
            path = _safe_dataset_child(dataset_dir, declared, row.get("id"), "标注")
        except ExportError as exc:
            raise ExportError(f"审核账本关联标注路径无效：{declared}") from exc
        rel = path.relative_to(dataset_dir).as_posix()
        case_id = str(row.get("id") or "").strip()
        case_annotation[case_id] = str((final_dataset_root / rel).resolve())
        case_media[case_id] = str(row.get("media_sha256") or "").strip().lower()
    raw = _read_stable(source, "annotation-reviews.jsonl", MAX_LEDGER_BYTES)
    rebound = []
    prepared: set[str] = set()
    terminal: set[str] = set()
    for line_number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExportError(f"审核账本第 {line_number} 行损坏。") from exc
        if not isinstance(record, dict):
            raise ExportError(f"审核账本第 {line_number} 行不是对象。")
        schema = record.get("schema_version")
        if not isinstance(schema, str) or schema not in schemas:
            raise ExportError(f"审核账本第 {line_number} 行版本无效。")
        if "case_id" in record:
            case_id = str(record.get("case_id") or "").strip()
            if case_id not in case_annotation:
                raise ExportError(f"审核账本第 {line_number} 行引用未知用例。")
            if (
                record.get("dataset_id", dataset_id) != dataset_id
                or record.get("dataset_version", dataset_version) != dataset_version
            ):
                raise ExportError(f"审核账本第 {line_number} 行数据集身份不一致。")
            if "media_sha256" in record and (
                str(record.get("media_sha256") or "").strip().lower()
                != case_media[case_id]
            ):
                raise ExportError(f"审核账本第 {line_number} 行媒体哈希不一致。")
            record = dict(record)
            record["dataset_root"] = str(final_dataset_root.resolve())
            record["annotation_path"] = case_annotation[case_id]
        if schema == REVIEW_LEDGER_SCHEMA_VERSION:
            phase = record.get("phase")
            review_id = record.get("review_id")
            if not isinstance(phase, str) or phase not in {
                "prepared",
                "committed",
                "aborted",
            }:
                raise ExportError(f"审核账本第 {line_number} 行 phase 无效。")
            if not isinstance(review_id, str):
                raise ExportError(f"审核账本第 {line_number} 行 review_id 无效。")
            if phase == "prepared":
                prepared.add(review_id)
            else:
                terminal.add(review_id)
        rebound.append(record)
    if prepared - terminal:
        raise ExportError(
            "审计包含未闭合的审核意图，可能来自中断的审核，拒绝恢复以防篡改。"
        )
    try:
        _validate_legacy_ledger(rebound)
        _validate_ledger_chain(rebound)
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ExportError):
            raise
        raise ExportError(f"审核账本重绑后校验失败：{exc}") from exc
    try:
        payload = "".join(
            json.dumps(
                record, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            + "\n"
            for record in rebound
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ExportError(f"审核账本无法序列化：{exc}") from exc
    target = dataset_dir / "annotation-reviews.jsonl"
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ExportError("审核账本目标已存在。") from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    source.unlink(missing_ok=True)


def import_bundle(bundle_path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    verified = verify_bundle(bundle_path, _with_checksums=True)
    expected_checksums = verified.pop("_member_checksums")
    source = Path(bundle_path)
    raw_output = Path(output_dir)
    _reject_output_links(raw_output)
    if any(
        part != part.rstrip(" .")
        for part in raw_output.parts
        if part not in {"", raw_output.drive, raw_output.root}
    ):
        raise ExportError("审计包恢复目录路径不能用点或空格结尾。")
    output = raw_output.resolve()
    if output.exists() or output.is_symlink():
        raise ExportError("审计包恢复目录已存在，请换一个新目录。")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=output.name + ".", dir=output.parent))
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_BUNDLE_FILES + 1:
                raise ExportError("审计包条目数超过上限。")
            expanded = 0
            for info in infos:
                if info.filename == "SHA256SUMS":
                    continue
                expected = expected_checksums.get(info.filename)
                if expected is None:
                    raise ExportError(
                        f"审计包文件未在 SHA256SUMS 中登记：{info.filename}"
                    )
                target = temporary / info.filename
                if temporary.resolve() not in target.resolve().parents:
                    raise ExportError(f"审计包路径越界：{info.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                payload = _read_member(archive, info.filename)
                expanded += len(payload)
                if expanded > MAX_BUNDLE_BYTES:
                    raise ExportError("审计包实际展开大小超过 200MB 上限。")
                if hashlib.sha256(payload).hexdigest() != expected:
                    raise ExportError(f"审计包文件在恢复期间发生变化：{info.filename}")
                try:
                    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError as exc:
                    raise ExportError(
                        f"审计包成员重复或路径冲突：{info.filename}"
                    ) from exc
                with os.fdopen(fd, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
        dataset_dir = temporary / "dataset"
        manifest_path = dataset_dir / "dataset.json"
        if not manifest_path.is_file():
            raise ExportError("审计包缺少数据集清单。")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        _rehome_declared_files(dataset_dir, manifest)
        _rehome_review_records(temporary, dataset_dir, manifest)
        _rehome_ledger(temporary, dataset_dir, output / "dataset", manifest)
        media_missing = []
        for row in manifest.get("cases", []):
            case_id = row.get("id")
            missing_case = False
            for relative, role in (
                (str(row.get("media") or "").strip(), "媒体"),
                (
                    str((row.get("source") or {}).get("media") or "").strip()
                    if isinstance(row.get("source"), dict)
                    else "",
                    "源媒体",
                ),
            ):
                if not relative:
                    continue
                try:
                    path = _safe_dataset_child(dataset_dir, relative, case_id, role)
                except ExportError:
                    missing_case = True
                    continue
                if not path.is_file():
                    missing_case = True
            if missing_case:
                media_missing.append(case_id)
        with _pin_directory(output.parent) as parent_fd:
            _reject_output_links(output)
            _reject_output_links(output.parent)
            if os.name == "nt":
                parent_identity = _directory_identity(output.parent)
            else:
                info = os.fstat(parent_fd)
                parent_identity = (info.st_dev, info.st_ino)
            parent_path_info = os.lstat(output.parent)
            if (
                parent_path_info.st_dev,
                parent_path_info.st_ino,
            ) != parent_identity:
                raise ExportError("审计包恢复父目录在恢复前被替换。")
            if output.exists() or output.is_symlink():
                raise ExportError("审计包恢复目录已存在。")
            if _file_sha256(source) != verified["sha256"]:
                raise ExportError("审计包在恢复期间发生变化。")
            _publish_noreplace(temporary, output, parent_fd=parent_fd)
            temporary = None
            try:
                _fsync_directory(output.parent)
            except OSError:
                pass
        return {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "dataset_dir": str(output / "dataset"),
            "bundle_sha256": verified["sha256"],
            "summary": verified["summary"],
            "media_missing": media_missing,
            "media_required": bool(media_missing),
        }
    except BaseException:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
        raise


def _safe_dataset_child(root: Path, relative: str, case_id: Any, role: str) -> Path:
    if (
        not relative
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in relative)
        or ":" in relative
        or "\\" in relative
        or any(part in {"", ".", ".."} for part in relative.split("/"))
    ):
        raise ExportError(f"用例 {case_id} {role}路径或哈希无效。")
    raw = Path(relative)
    if raw.is_absolute() or raw.anchor or raw.drive:
        raise ExportError(f"用例 {case_id} {role}路径或哈希无效。")
    candidate = root / raw
    probe = candidate
    while True:
        try:
            info = os.lstat(probe)
        except OSError:
            info = None
        if info is not None and (
            probe.is_symlink()
            or getattr(probe, "is_junction", lambda: False)()
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise ExportError(f"用例 {case_id} {role}不是普通文件。")
        parent = probe.parent
        if probe == root or parent == probe:
            break
        probe = parent
    resolved = candidate.resolve()
    if root not in resolved.parents:
        raise ExportError(f"用例 {case_id} {role}路径或哈希无效。")
    return resolved


def restore_media(
    restored_dataset_dir: str | Path, source_dataset_dir: str | Path
) -> dict[str, Any]:
    restored_root = Path(restored_dataset_dir).resolve()
    source_root = Path(source_dataset_dir).resolve()
    manifest_path = restored_root / "dataset.json"
    if not restored_root.is_dir():
        raise ExportError("恢复目录不存在。")
    if not source_root.is_dir():
        raise ExportError("原始数据集目录不存在。")
    if not manifest_path.is_file():
        raise ExportError("恢复目录缺少 dataset.json。")
    try:
        manifest = json.loads(
            _read_stable(manifest_path, "dataset.json", MAX_LEDGER_BYTES)
        )
    except ExportError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError("恢复目录清单无法解析。") from exc
    rows = manifest.get("cases") if isinstance(manifest, dict) else None
    if (
        not isinstance(rows, list)
        or not rows
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ExportError("恢复目录清单 cases 无效。")

    references: list[tuple[str, str, str, str, str]] = []
    case_order: list[str] = []
    for row in rows:
        case_id = str(row.get("id"))
        if case_id not in case_order:
            case_order.append(case_id)
        references.append(
            (
                case_id,
                case_id,
                str(row.get("media") or "").strip(),
                str(row.get("media_sha256") or "").strip().lower(),
                "媒体",
            )
        )
        source = row.get("source")
        if isinstance(source, dict) and source.get("media"):
            references.append(
                (
                    case_id,
                    f"{case_id}:source",
                    str(source.get("media") or "").strip(),
                    str(source.get("sha256") or "").strip().lower(),
                    "源媒体引用",
                )
            )

    missing: list[dict[str, Any]] = []
    copied_cases: set[str] = set()
    present_cases: set[str] = set()
    processed: dict[str, str] = {}
    for case_id, label, relative, declared, role in references:
        if not re.fullmatch(r"[0-9a-f]{64}", declared):
            raise ExportError(f"用例 {label} {role}路径或哈希无效。")
        source_path = _safe_dataset_child(source_root, relative, label, role)
        target_path = _safe_dataset_child(restored_root, relative, label, role)
        key = str(target_path)
        if key in processed:
            if processed[key] != declared:
                raise ExportError(f"用例 {label} {role}与已有引用哈希冲突。")
            if target_path.is_file() and sha256_file(target_path) != declared:
                raise ExportError(f"用例 {label} 已有{role}哈希不一致。")
            if case_id not in copied_cases:
                present_cases.add(case_id)
            continue
        processed[key] = declared
        if not target_path.exists() and not target_path.is_symlink():
            if not source_path.is_file():
                missing.append({"case_id": case_id, "media": relative, "role": role})
                continue
            if sha256_file(source_path) != declared:
                raise ExportError(f"用例 {label} 源媒体哈希不一致。")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(
                prefix=target_path.name + ".", suffix=".tmp", dir=target_path.parent
            )
            try:
                with (
                    os.fdopen(fd, "wb") as target,
                    open(source_path, "rb") as source,
                ):
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                if sha256_file(temporary) != declared:
                    raise ExportError(f"用例 {label} 复制后{role}哈希不一致。")
                _publish_file_noreplace(Path(temporary), target_path)
                try:
                    _fsync_directory(target_path.parent)
                except OSError:
                    pass
            finally:
                Path(temporary).unlink(missing_ok=True)
            copied_cases.add(case_id)
            continue
        if target_path.is_symlink() or not target_path.is_file():
            raise ExportError(f"用例 {label} 目标{role}不是普通文件。")
        if sha256_file(target_path) != declared:
            raise ExportError(f"用例 {label} 已有{role}哈希不一致。")
        if case_id not in copied_cases:
            present_cases.add(case_id)

    copied = [case_id for case_id in case_order if case_id in copied_cases]
    present = [
        case_id
        for case_id in case_order
        if case_id in present_cases and case_id not in copied_cases
    ]
    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "restored_dataset_dir": str(restored_root),
        "source_dataset_dir": str(source_root),
        "copied": copied,
        "already_present": present,
        "missing": missing,
        "complete": not missing,
    }


def build_bundle(
    dataset_dir: str | Path,
    output_zip: str | Path,
    *,
    submissions_dir: str | Path | None = None,
    ledger: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    raw_output = Path(output_zip)
    _reject_output_links(raw_output)
    output = raw_output.resolve()
    if output.exists() or output.is_symlink():
        raise ExportError("审计包输出文件已存在，请换一个新路径。")
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = root / "dataset.json"
    if ledger is not None:
        ledger_path = Path(ledger)
        if not ledger_path.is_file():
            raise ExportError("指定的审核账本不存在。")
    else:
        ledger_path = root / "annotation-reviews.jsonl"
    entries: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    total_bytes = 0

    with cross_process_lock(manifest, timeout=10):
        dataset = load_dataset(root)
        manifest_bytes = _read_stable(manifest, "dataset.json", 1024 * 1024)
        if hashlib.sha256(manifest_bytes).hexdigest() != dataset["manifest_hash"]:
            raise ExportError("数据集清单在导出前发生变化。")
        try:
            manifest_raw = json.loads(manifest_bytes.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExportError("数据集清单无法解析。") from exc
        if isinstance(manifest_raw, dict):
            _verify_declared_paths(manifest_raw)
        total_bytes = _append_entry(
            entries, seen, "dataset/dataset.json", manifest_bytes, total_bytes
        )
        for case in dataset["cases"]:
            payload = _read_stable(
                case["annotation_path"], f"annotation:{case['id']}", 1024 * 1024
            )
            if hashlib.sha256(payload).hexdigest() != case["annotation_hash"]:
                raise ExportError(f"用例 {case['id']} 标注在导出前发生变化。")
            total_bytes = _append_entry(
                entries,
                seen,
                f"dataset/annotations/{_case_digest(case['id'])}.json",
                payload,
                total_bytes,
            )
            if case.get("subtitle_path"):
                subtitle_payload = _read_stable(
                    case["subtitle_path"],
                    f"subtitle:{case['id']}",
                    1024 * 1024,
                )
                if hashlib.sha256(subtitle_payload).hexdigest() != case.get(
                    "subtitle_hash"
                ):
                    raise ExportError(f"用例 {case['id']} 字幕在导出前发生变化。")
                total_bytes = _append_entry(
                    entries,
                    seen,
                    f"dataset/subtitles/{_case_digest(case['id'])}"
                    f"{case['subtitle_path'].suffix}",
                    subtitle_payload,
                    total_bytes,
                )
        base = resolve_submissions_root(root, submissions_dir)
        rounds = list_rounds(root, submissions_dir=submissions_dir)
        for round_row in rounds:
            round_path = base / "rounds" / f"{round_row['round_id']}.json"
            total_bytes = _append_entry(
                entries,
                seen,
                f"reviews/rounds/{round_row['round_id']}.json",
                _read_stable(round_path, f"round:{round_row['round_id']}", 64 * 1024),
                total_bytes,
            )
        submissions = _submission_records(
            dataset, base, {row["round_id"] for row in rounds}
        )
        used_names: dict[str, int] = {}
        for case_id, path, _record in submissions:
            base_name = _safe_name(path.name)
            suffix = used_names.get(case_id, 0) + 1
            used_names[case_id] = suffix
            name = (
                f"reviews/submissions/{_case_digest(case_id)}/{suffix:04d}-{base_name}"
            )
            total_bytes = _append_entry(
                entries,
                seen,
                name,
                _read_stable(path, name, 1024 * 1024),
                total_bytes,
            )
        ledger_included = ledger_path.is_file()
        if ledger_included:
            total_bytes = _append_entry(
                entries,
                seen,
                "reviews/annotation-reviews.jsonl",
                _read_stable(ledger_path, "annotation-reviews.jsonl", MAX_LEDGER_BYTES),
                total_bytes,
            )
        summary = _summary(
            dataset,
            rounds,
            [row for _case, _path, row in submissions],
            ledger_included=ledger_included,
        )
        total_bytes = _append_entry(
            entries,
            seen,
            "summary.json",
            (
                json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
                + "\n"
            ).encode("utf-8"),
            total_bytes,
        )

    fd, temporary = tempfile.mkstemp(
        prefix=output.name + ".", suffix=".tmp", dir=output.parent
    )
    os.close(fd)
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            checksums = []
            for name, payload in entries:
                archive.writestr(name, payload)
                checksums.append(f"{hashlib.sha256(payload).hexdigest()}  {name}\n")
            archive.writestr("SHA256SUMS", "".join(checksums).encode("utf-8"))
        with _pin_directory(output.parent) as parent_fd:
            if os.name == "nt":
                parent_identity = _directory_identity(output.parent)
            else:
                info = os.fstat(parent_fd)
                parent_identity = (info.st_dev, info.st_ino)
            _reject_output_links(output)
            _reject_output_links(output.parent)
            parent_path_info = os.lstat(output.parent)
            if (
                parent_path_info.st_dev,
                parent_path_info.st_ino,
            ) != parent_identity:
                raise ExportError("审计包父目录在导出前被替换。")
            if output.exists() or output.is_symlink():
                raise ExportError("审计包输出文件在导出期间已存在。")
            fd = os.open(temporary, os.O_RDWR)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            _publish_file_noreplace(temporary, output)
            try:
                _fsync_directory(output.parent)
            except OSError:
                pass
            try:
                os.unlink(temporary)
            except OSError:
                pass
        digest = hashlib.sha256()
        with open(output, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "path": str(output),
            "sha256": digest.hexdigest(),
            "summary": summary,
        }
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
