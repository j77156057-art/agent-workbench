"""Independent multi-reviewer submissions, event agreement and adjudication."""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from . import video_events, video_review_rounds
from . import video_review_statistics as review_stats
from .video_event_benchmark import load_dataset

SUBMISSION_SCHEMA_VERSION = "video-independent-review-v1"
AGREEMENT_SCHEMA_VERSION = "video-review-agreement-v1"
MAX_SUBMISSION_BYTES = 1024 * 1024
MAX_REVIEWERS = 20
_HASH_RE = re.compile(r"[0-9a-f]{64}")


class AgreementError(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgreementError(f"{label} 必须是数字。")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise AgreementError(f"{label} 必须是有限数字。") from exc
    if not math.isfinite(number):
        raise AgreementError(f"{label} 必须是有限数字。")
    return number


def _format_optional(value: float | None) -> str:
    return f"{value:.4f}" if value is not None else "n/a"


def _thresholds(min_reviewers: int, min_agreement: float) -> tuple[int, float]:
    if isinstance(min_reviewers, bool) or not 2 <= min_reviewers <= MAX_REVIEWERS:
        raise AgreementError(f"min_reviewers 必须是 2 到 {MAX_REVIEWERS}。")
    value = _number(min_agreement, "min_agreement")
    if not 0.5 < value <= 1.0:
        raise AgreementError("min_agreement 必须大于 0.5 且不超过 1。")
    return min_reviewers, value


def _case_directory(root: Path, case_id: str) -> Path:
    digest = uuid.uuid5(uuid.NAMESPACE_URL, "docmind-case:" + case_id).hex
    return root / digest


def _reviewer_path(
    root: Path,
    dataset_id: str,
    dataset_version: str,
    case_id: str,
    reviewer_id: str,
    content_hash: str,
    media_hash: str,
    round_id: str,
) -> Path:
    key = (
        "docmind-reviewer:"
        + dataset_id
        + ":"
        + dataset_version
        + ":"
        + reviewer_id
        + ":"
        + content_hash
        + ":"
        + media_hash
    )
    if round_id != "ad-hoc":
        key += ":" + round_id
    digest = uuid.uuid5(uuid.NAMESPACE_URL, key).hex
    return _case_directory(root, case_id) / f"{digest}.json"


def _ensure_directory(path: Path, root: Path) -> None:
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            current.mkdir()
            continue
        attributes = getattr(info, "st_file_attributes", 0)
        if attributes & 0x400 or current.is_symlink() or not current.is_dir():
            raise AgreementError("独立审核目录不能包含链接或非目录组件。")


def _validate_submission(
    raw: Any, dataset: dict[str, Any], case: dict[str, Any]
) -> dict[str, Any]:
    if (
        not isinstance(raw, dict)
        or raw.get("schema_version") != SUBMISSION_SCHEMA_VERSION
    ):
        raise AgreementError(f"独立审核版本必须是 {SUBMISSION_SCHEMA_VERSION}。")
    if (
        raw.get("dataset_id") != dataset["id"]
        or raw.get("dataset_version") != dataset["version"]
    ):
        raise AgreementError("独立审核的数据集身份不一致。")
    dataset_hash = raw.get("dataset_hash")
    if not isinstance(dataset_hash, str) or not _HASH_RE.fullmatch(
        dataset_hash.lower()
    ):
        raise AgreementError("独立审核的 dataset_hash 格式无效。")
    if raw.get("case_id") != case["id"]:
        raise AgreementError("独立审核的用例 ID 不一致。")
    if raw.get("media_sha256") != case["media_sha256"]:
        raise AgreementError("独立审核的媒体哈希不一致。")
    annotation = case["annotation"]
    if raw.get("annotation_content_sha256") != annotation["review"]["content_sha256"]:
        raise AgreementError("独立审核的标注内容哈希已变化。")
    reviewer_id = raw.get("reviewer_id")
    if not isinstance(reviewer_id, str) or not 1 <= len(reviewer_id.strip()) <= 120:
        raise AgreementError("reviewer_id 必须是不超过 120 字符的非空字符串。")
    round_id = raw.get("round_id", "ad-hoc")
    if round_id != "ad-hoc" and (
        not isinstance(round_id, str) or not re.fullmatch(r"[0-9a-f]{32}", round_id)
    ):
        raise AgreementError("round_id 必须是 32 位十六进制字符串或 ad-hoc。")
    decision = raw.get("decision")
    if decision not in {"approve", "reject"}:
        raise AgreementError("decision 必须是 approve 或 reject。")
    notes = raw.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 1000:
        raise AgreementError("notes 必须是不超过 1000 字符的字符串。")
    rows = raw.get("events")
    expected = annotation["events"]
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise AgreementError("独立审核必须逐项覆盖标注事件且顺序一致。")
    events = []
    duration = float(annotation["duration_s"])
    for index, (row, want) in enumerate(zip(rows, expected)):
        if not isinstance(row, dict):
            raise AgreementError(f"events[{index}] 必须是对象。")
        try:
            name = video_events.normalize_event_name(row.get("name"))
        except video_events.AnnotationError as exc:
            raise AgreementError(str(exc)) from exc
        if name != want["name"]:
            raise AgreementError(f"events[{index}] 事件名或顺序不一致。")
        action = row.get("decision")
        if action not in {"confirm", "correct", "reject"}:
            raise AgreementError(f"events[{index}].decision 无效。")
        event_note = row.get("note", "")
        if not isinstance(event_note, str) or len(event_note) > 240:
            raise AgreementError(f"events[{index}].note 无效。")
        stamp = None
        if action == "correct":
            stamp = _number(row.get("timestamp_s"), f"events[{index}].timestamp_s")
            if stamp < 0 or stamp >= duration:
                raise AgreementError(f"events[{index}] 修正时间超出视频时长。")
        elif "timestamp_s" in row:
            raise AgreementError(f"events[{index}] 只有 correct 可提供修正时间。")
        event = {"name": name, "decision": action, "note": event_note}
        if stamp is not None:
            event["timestamp_s"] = stamp
        events.append(event)
    timeline = [
        row["timestamp_s"] if row["decision"] == "correct" else want["timestamp_s"]
        for row, want in zip(events, expected)
        if row["decision"] != "reject"
    ]
    if any(b <= a for a, b in zip(timeline, timeline[1:])):
        raise AgreementError("审核修正后的事件时间必须严格递增。")
    forbidden_raw = raw.get("forbidden_events", [])
    if not isinstance(forbidden_raw, list) or len(forbidden_raw) > 100:
        raise AgreementError("forbidden_events 必须是数组。")
    try:
        forbidden = sorted(
            {video_events.normalize_event_name(value) for value in forbidden_raw}
        )
    except video_events.AnnotationError as exc:
        raise AgreementError(str(exc)) from exc
    if not set(forbidden).issubset(set(annotation["forbidden_events"])):
        raise AgreementError("独立审核不能新增原标注未列出的禁止事件。")
    submitted_at = raw.get("submitted_at")
    if not isinstance(submitted_at, str) or not submitted_at:
        raise AgreementError("submitted_at 必须是非空 ISO 时间。")
    try:
        parsed = datetime.fromisoformat(submitted_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AgreementError("submitted_at 必须是带时区的 ISO 时间。") from exc
    if parsed.tzinfo is None:
        raise AgreementError("submitted_at 必须包含时区。")
    submission_id = raw.get("submission_id")
    if submission_id is not None and (
        not isinstance(submission_id, str)
        or not re.fullmatch(r"[0-9a-f]{32}", submission_id)
    ):
        raise AgreementError("submission_id 必须是 32 位十六进制字符串。")
    return {
        "schema_version": SUBMISSION_SCHEMA_VERSION,
        "submission_id": submission_id or uuid.uuid4().hex,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset_hash.lower(),
        "case_id": case["id"],
        "media_sha256": case["media_sha256"],
        "annotation_content_sha256": annotation["review"]["content_sha256"],
        "reviewer_id": reviewer_id.strip(),
        "round_id": round_id,
        "submitted_at": submitted_at,
        "decision": decision,
        "events": events,
        "forbidden_events": forbidden,
        "notes": notes,
    }


def _write_record(
    path: Path, record: dict[str, Any], storage_root: Path, manifest: Path
) -> None:
    storage_root.mkdir(parents=True, exist_ok=True)
    _ensure_directory(path.parent, storage_root)
    payload = (
        json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(payload) > MAX_SUBMISSION_BYTES:
        raise AgreementError("独立审核记录超过 1MB 上限。")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise AgreementError("该审核者已提交过当前标注内容的独立审核。") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "nt":
            from .video_annotation_review import _copy_windows_security

            _copy_windows_security(manifest, path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _read_record(path: Path) -> dict[str, Any]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise AgreementError(f"独立审核文件无法读取：{path}：{exc}") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not path.is_file() or getattr(info, "st_nlink", 1) != 1:
            raise AgreementError("独立审核文件必须是普通文件。")
        if os.name == "nt" and getattr(os.lstat(path), "st_file_attributes", 0) & 0x400:
            raise AgreementError("独立审核文件不能是重解析点。")
        raw = handle.read(MAX_SUBMISSION_BYTES + 1)
    if len(raw) > MAX_SUBMISSION_BYTES:
        raise AgreementError("独立审核文件超过 1MB 上限。")
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AgreementError(f"独立审核文件损坏：{path}") from exc
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != SUBMISSION_SCHEMA_VERSION
    ):
        raise AgreementError(f"独立审核文件版本无效：{path}")
    return record


def _load_current(
    dataset_dir: str | Path,
    case_id: str,
    submissions_dir: str | Path | None,
    round_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], Path]:
    root = Path(dataset_dir).resolve()
    manifest = root / "dataset.json"
    with cross_process_lock(manifest, timeout=10):
        dataset = load_dataset(root)
        case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
        if case is None:
            raise AgreementError(f"数据集中不存在用例 {case_id}。")
        base = video_review_rounds.resolve_submissions_root(root, submissions_dir)
        target_round = round_id or "ad-hoc"
        round_data = (
            video_review_rounds.validate_round(
                dataset, case, round_id, base, require_open=False
            )
            if round_id
            else None
        )
        directory = _case_directory(base, case_id)
        legacy_directory = _case_directory(base / "independent-reviews", case_id)
        directories = [directory]
        if legacy_directory != directory and legacy_directory.exists():
            directories.append(legacy_directory)
        records = []
        seen_files = set()
        for current_directory in directories:
            if not current_directory.exists():
                continue
            if (
                current_directory.is_symlink()
                or getattr(os.lstat(current_directory), "st_file_attributes", 0) & 0x400
            ):
                raise AgreementError("独立审核目录不能是链接。")
            for path in sorted(current_directory.glob("*.json")):
                resolved = path.resolve()
                if resolved in seen_files:
                    continue
                seen_files.add(resolved)
                stored = _read_record(path)
                if (
                    stored.get("dataset_id") != dataset["id"]
                    or stored.get("dataset_version") != dataset["version"]
                    or stored.get("case_id") != case["id"]
                    or stored.get("media_sha256") != case["media_sha256"]
                    or stored.get("annotation_content_sha256")
                    != case["annotation"]["review"]["content_sha256"]
                    or stored.get("round_id", "ad-hoc") != target_round
                ):
                    continue
                record = _validate_submission(stored, dataset, case)
                if (
                    round_data
                    and record["reviewer_id"] not in round_data["assigned_reviewers"]
                ):
                    raise AgreementError("独立审核者不在当前审核轮次指派名单中。")
                records.append(record)
        reviewers = [row["reviewer_id"] for row in records]
        if len(reviewers) != len(set(reviewers)):
            raise AgreementError("当前标注内容存在重复审核者。")
        if len(records) > MAX_REVIEWERS:
            raise AgreementError(f"独立审核人数超过 {MAX_REVIEWERS} 上限。")
        records.sort(key=lambda row: row["reviewer_id"])
        return dataset, case, records, directory


def submit_review(
    dataset_dir: str | Path,
    case_id: str,
    raw: dict[str, Any],
    *,
    submissions_dir: str | Path | None = None,
    round_id: str | None = None,
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    manifest = root / "dataset.json"
    with cross_process_lock(manifest, timeout=10):
        dataset = load_dataset(root)
        case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
        if case is None:
            raise AgreementError(f"数据集中不存在用例 {case_id}。")
        raw = dict(raw)
        raw["round_id"] = round_id or "ad-hoc"
        record = _validate_submission(raw, dataset, case)
        base = video_review_rounds.resolve_submissions_root(root, submissions_dir)
        if round_id:
            round_data = video_review_rounds.validate_round(
                dataset, case, round_id, base, require_open=True
            )
            if record["reviewer_id"] not in round_data["assigned_reviewers"]:
                raise AgreementError("独立审核者不在当前审核轮次指派名单中。")
        path = _reviewer_path(
            base,
            dataset["id"],
            dataset["version"],
            case_id,
            record["reviewer_id"],
            record["annotation_content_sha256"],
            record["media_sha256"],
            record["round_id"],
        )
        legacy_path = _reviewer_path(
            base / "independent-reviews",
            dataset["id"],
            dataset["version"],
            case_id,
            record["reviewer_id"],
            record["annotation_content_sha256"],
            record["media_sha256"],
            record["round_id"],
        )
        if legacy_path != path and legacy_path.exists():
            raise AgreementError("该审核者已提交过当前标注内容的独立审核。")
        _write_record(path, record, base, root / "dataset.json")
        return {**record, "file": str(path)}


def _compatible(
    left: dict[str, Any], right: dict[str, Any], original: float, tolerance: float
) -> bool:
    if left["decision"] == "reject" and right["decision"] == "reject":
        return True
    if left["decision"] == "reject" or right["decision"] == "reject":
        return False
    left_time = left["timestamp_s"] if left["decision"] == "correct" else original
    right_time = right["timestamp_s"] if right["decision"] == "correct" else original
    return abs(left_time - right_time) <= tolerance


def compute_agreement(
    dataset_dir: str | Path,
    case_id: str,
    *,
    min_reviewers: int = 2,
    min_agreement: float = 0.8,
    submissions_dir: str | Path | None = None,
    round_id: str | None = None,
) -> dict[str, Any]:
    min_reviewers, min_agreement = _thresholds(min_reviewers, min_agreement)
    if round_id:
        round_data = video_review_rounds.get_round(
            dataset_dir, round_id, submissions_dir=submissions_dir
        )
        min_reviewers = max(min_reviewers, round_data["min_reviewers"])
        min_agreement = max(min_agreement, round_data["min_agreement"])
    dataset, case, records, _directory = _load_current(
        dataset_dir, case_id, submissions_dir, round_id
    )
    count = len(records)
    event_rows = []
    event_counts = []
    for index, expected in enumerate(case["annotation"]["events"]):
        votes = [row["events"][index] for row in records]
        decisions = {
            key: sum(1 for vote in votes if vote["decision"] == key)
            for key in ("confirm", "correct", "reject")
        }
        category_counts = [
            decisions["confirm"],
            decisions["correct"],
            decisions["reject"],
        ]
        event_counts.append(category_counts)
        kappa = review_stats.fleiss_kappa_from_counts(category_counts)
        accept_wilson = review_stats.rounded_interval(
            review_stats.wilson_interval(
                decisions["confirm"] + decisions["correct"], count
            )
        )
        accept_rate = (
            (decisions["confirm"] + decisions["correct"]) / count if count else 0.0
        )
        pairs = [
            _compatible(
                votes[a], votes[b], expected["timestamp_s"], expected["tolerance_s"]
            )
            for a in range(count)
            for b in range(a + 1, count)
        ]
        accepted_pairs = [
            _compatible(
                votes[a], votes[b], expected["timestamp_s"], expected["tolerance_s"]
            )
            for a in range(count)
            for b in range(a + 1, count)
            if votes[a]["decision"] != "reject" and votes[b]["decision"] != "reject"
        ]
        pairwise = sum(pairs) / len(pairs) if pairs else None
        accepted_pairwise = (
            sum(accepted_pairs) / len(accepted_pairs) if accepted_pairs else None
        )
        if not count:
            status = "no_reviews"
        elif decisions["confirm"] == count:
            status = "unanimous"
        elif decisions["correct"] == count and pairwise == 1.0:
            status = "unanimous"
        elif decisions["reject"] == count:
            status = "rejected"
        elif (
            accept_rate >= min_agreement
            and accepted_pairwise is not None
            and accepted_pairwise >= min_agreement
        ):
            status = "majority"
        elif decisions["reject"] / count >= min_agreement:
            status = "rejected"
        else:
            status = "conflict"
        accepted = [
            vote["timestamp_s"]
            if vote["decision"] == "correct"
            else expected["timestamp_s"]
            for vote in votes
            if vote["decision"] != "reject"
        ]
        adjudicated = (
            statistics.median(accepted)
            if accepted and status in {"unanimous", "majority"}
            else None
        )
        mad = (
            statistics.median(abs(value - adjudicated) for value in accepted)
            if adjudicated is not None
            else None
        )
        event_rows.append(
            {
                "name": expected["name"],
                "original_timestamp_s": expected["timestamp_s"],
                "tolerance_s": expected["tolerance_s"],
                "decisions": decisions,
                "accept_rate": round(accept_rate, 4),
                "accept_rate_wilson_95": accept_wilson,
                "fleiss_kappa": round(kappa, 6) if kappa is not None else None,
                "pairwise_agreement": round(pairwise, 4)
                if pairwise is not None
                else None,
                "accepted_pairwise_agreement": round(accepted_pairwise, 4)
                if accepted_pairwise is not None
                else None,
                "status": status,
                "adjudicated_timestamp_s": adjudicated,
                "timestamp_mad_s": round(mad, 6) if mad is not None else None,
            }
        )
    forbidden_rows = []
    for name in case["annotation"]["forbidden_events"]:
        keep = sum(1 for row in records if name in row["forbidden_events"])
        rate = keep / count if count else 0.0
        if not count:
            status = "no_reviews"
        elif rate == 0.5:
            status = "conflict"
        elif rate >= min_agreement:
            status = "keep"
        elif 1 - rate >= min_agreement:
            status = "remove"
        else:
            status = "conflict"
        forbidden_rows.append(
            {
                "name": name,
                "keep_votes": keep,
                "keep_rate": round(rate, 4),
                "status": status,
            }
        )
    pairwise_values = [
        row["pairwise_agreement"]
        for row in event_rows
        if row["pairwise_agreement"] is not None
    ]
    average_pairwise = (
        sum(pairwise_values) / len(pairwise_values) if pairwise_values else None
    )
    approve_rate = (
        sum(1 for row in records if row["decision"] == "approve") / count
        if count
        else 0.0
    )
    mean_kappa = review_stats.macro_fleiss_kappa(event_counts)
    pooled_kappa = review_stats.pooled_fleiss_kappa(event_counts)
    approve_wilson = review_stats.rounded_interval(
        review_stats.wilson_interval(
            sum(1 for row in records if row["decision"] == "approve"), count
        )
    )
    passed = (
        count >= min_reviewers
        and approve_rate >= min_agreement
        and all(
            row["status"] in {"unanimous", "majority", "rejected"} for row in event_rows
        )
        and all(row["status"] in {"keep", "remove"} for row in forbidden_rows)
    )
    return {
        "schema_version": AGREEMENT_SCHEMA_VERSION,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "case_id": case["id"],
        "round_id": round_id or "ad-hoc",
        "annotation_content_sha256": case["annotation"]["review"]["content_sha256"],
        "min_reviewers": min_reviewers,
        "min_agreement": min_agreement,
        "reviewer_count": count,
        "reviewers": [
            {
                "reviewer_id": row["reviewer_id"],
                "decision": row["decision"],
                "submitted_at": row["submitted_at"],
            }
            for row in records
        ],
        "summary": {
            "approve_rate": round(approve_rate, 4),
            "approve_rate_wilson_95": approve_wilson,
            "macro_fleiss_kappa": round(mean_kappa, 6)
            if mean_kappa is not None
            else None,
            "pooled_fleiss_kappa": round(pooled_kappa, 6)
            if pooled_kappa is not None
            else None,
            "average_pairwise_agreement": round(average_pairwise, 4)
            if average_pairwise is not None
            else None,
            "unanimous_events": sum(
                1 for row in event_rows if row["status"] == "unanimous"
            ),
            "majority_events": sum(
                1 for row in event_rows if row["status"] == "majority"
            ),
            "rejected_events": sum(
                1 for row in event_rows if row["status"] == "rejected"
            ),
            "conflict_events": sum(
                1 for row in event_rows if row["status"] == "conflict"
            ),
        },
        "passed": passed,
        "gold_eligible": passed
        and case["annotation"]["annotation_kind"] in {"human", "model_assisted"},
        "events": event_rows,
        "forbidden_events": forbidden_rows,
    }


def _build_adjudication_locked(
    dataset_dir: str | Path,
    case_id: str,
    *,
    min_reviewers: int = 2,
    min_agreement: float = 0.8,
    submissions_dir: str | Path | None = None,
    round_id: str | None = None,
    reviewed_at: str = "",
) -> dict[str, Any]:
    report = compute_agreement(
        dataset_dir,
        case_id,
        min_reviewers=min_reviewers,
        min_agreement=min_agreement,
        submissions_dir=submissions_dir,
        round_id=round_id,
    )
    if not report["passed"]:
        raise AgreementError("独立审核未达到人数、批准率或事件一致性门槛。")
    dataset = load_dataset(dataset_dir)
    case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
    if case is None:
        raise AgreementError(f"数据集中不存在用例 {case_id}。")
    if (
        report["dataset_hash"] != dataset["dataset_hash"]
        or report["annotation_content_sha256"]
        != case["annotation"]["review"]["content_sha256"]
    ):
        raise AgreementError("仲裁期间数据集或标注内容发生变化。")
    raw = json.loads(case["annotation_path"].read_text(encoding="utf-8-sig"))
    if len(raw.get("events", [])) != len(case["annotation"]["events"]):
        raise AgreementError("仲裁期间标注事件数量发生变化。")
    adjudicated = []
    for index, (expected, result) in enumerate(
        zip(case["annotation"]["events"], report["events"])
    ):
        if result["adjudicated_timestamp_s"] is None:
            continue
        row = dict(raw["events"][index])
        row["timestamp_s"] = result["adjudicated_timestamp_s"]
        adjudicated.append(row)
    raw["events"] = adjudicated
    raw["forbidden_events"] = [
        row["name"] for row in report["forbidden_events"] if row["status"] == "keep"
    ]
    base_hash = video_events.validate_annotation(raw)["review"]["content_sha256"]
    notes = (
        f"multi-review adjudication; reviewers={report['reviewer_count']}; "
        f"agreement={_format_optional(report['summary']['average_pairwise_agreement'])}"
    )
    review_fields = {
        "review_status": "approved",
        "reviewer_id": "adjudication",
        "reviewed_at": reviewed_at.strip() or _now(),
        "reviewed_content_sha256": base_hash,
        "review_notes": notes,
    }
    raw.update(review_fields)
    if isinstance(raw.get("review"), dict):
        raw["review"].update(
            {
                "status": "approved",
                "reviewer_id": "adjudication",
                "reviewed_at": review_fields["reviewed_at"],
                "reviewed_content_sha256": base_hash,
                "review_notes": notes,
            }
        )
    spec = video_events.validate_annotation(raw)
    return {
        "report": report,
        "events": adjudicated,
        "forbidden_events": spec["forbidden_events"],
        "notes": notes,
        "content_sha256": spec["review"]["content_sha256"],
        "candidate": raw,
    }


def build_adjudication(
    dataset_dir: str | Path,
    case_id: str,
    *,
    min_reviewers: int = 2,
    min_agreement: float = 0.8,
    submissions_dir: str | Path | None = None,
    round_id: str | None = None,
    reviewed_at: str = "",
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        return _build_adjudication_locked(
            dataset_dir,
            case_id,
            min_reviewers=min_reviewers,
            min_agreement=min_agreement,
            submissions_dir=submissions_dir,
            round_id=round_id,
            reviewed_at=reviewed_at,
        )
