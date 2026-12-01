"""Assigned review rounds for independent video-annotation review."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from .video_event_benchmark import load_dataset

ROUND_SCHEMA_VERSION = "video-review-round-v1"
MAX_ROUND_BYTES = 64 * 1024
MAX_REVIEWERS = 20
_ROUND_ID_RE = re.compile(r"[0-9a-f]{32}")


class RoundError(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def resolve_submissions_root(root: Path, submissions_dir: str | Path | None) -> Path:
    raw = (
        Path(submissions_dir)
        if submissions_dir is not None
        else root / "independent-reviews"
    )
    if not raw.is_absolute():
        raw = root / raw
    absolute = Path(os.path.abspath(raw))
    for candidate in (absolute, *absolute.parents):
        try:
            info = os.lstat(candidate)
        except FileNotFoundError:
            continue
        if (
            candidate.is_symlink()
            or getattr(candidate, "is_junction", lambda: False)()
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise RoundError("独立审核目录不能包含符号链接或 junction。")
    return absolute.resolve()


def _base(root: Path, submissions_dir: str | Path | None) -> Path:
    return resolve_submissions_root(root, submissions_dir)


def _round_path(base: Path, round_id: str) -> Path:
    if not isinstance(round_id, str) or not _ROUND_ID_RE.fullmatch(round_id):
        raise RoundError("round_id 必须是 32 位十六进制字符串。")
    return base / "rounds" / f"{round_id}.json"


def _ensure_round_dir(path: Path, base: Path) -> None:
    base.mkdir(parents=True, exist_ok=True)
    current = base
    for part in path.relative_to(base).parts:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            current.mkdir()
            continue
        if (
            current.is_symlink()
            or getattr(info, "st_file_attributes", 0) & 0x400
            or not current.is_dir()
        ):
            raise RoundError("审核轮次目录不能包含链接或非目录组件。")


def _validate_round(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("schema_version") != ROUND_SCHEMA_VERSION:
        raise RoundError(f"审核轮次版本必须是 {ROUND_SCHEMA_VERSION}。")
    round_id = raw.get("round_id")
    if not isinstance(round_id, str) or not _ROUND_ID_RE.fullmatch(round_id):
        raise RoundError("审核轮次 round_id 无效。")
    for key in ("dataset_id", "dataset_version", "case_id", "created_at"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise RoundError(f"审核轮次缺少 {key}。")
    for key in ("dataset_hash", "media_sha256", "annotation_content_sha256"):
        value = raw.get(key)
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9a-f]{64}", value.lower()
        ):
            raise RoundError(f"审核轮次 {key} 无效。")
        raw[key] = value.lower()
    reviewers = raw.get("assigned_reviewers")
    if (
        not isinstance(reviewers, list)
        or not 2 <= len(reviewers) <= MAX_REVIEWERS
        or any(
            not isinstance(value, str) or not 1 <= len(value.strip()) <= 120
            for value in reviewers
        )
        or len({value.strip() for value in reviewers}) != len(reviewers)
    ):
        raise RoundError("assigned_reviewers 必须是 2 到 20 个唯一审核者。")
    raw["assigned_reviewers"] = [value.strip() for value in reviewers]
    min_reviewers = raw.get("min_reviewers")
    min_agreement = raw.get("min_agreement")
    if (
        isinstance(min_reviewers, bool)
        or not isinstance(min_reviewers, int)
        or not 2 <= min_reviewers <= len(reviewers)
    ):
        raise RoundError("min_reviewers 必须在 2 到指派人数之间。")
    if (
        isinstance(min_agreement, bool)
        or not isinstance(min_agreement, (int, float))
        or not 0.5 < min_agreement <= 1.0
    ):
        raise RoundError("min_agreement 必须大于 0.5 且不超过 1。")
    if raw.get("status") not in {"open", "closed"}:
        raise RoundError("审核轮次状态无效。")
    created_by = raw.get("created_by", "")
    if not isinstance(created_by, str) or len(created_by) > 120:
        raise RoundError("created_by 无效。")
    raw["created_by"] = created_by.strip()
    return raw


def _read_round(path: Path) -> dict[str, Any]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise RoundError(f"审核轮次文件无法读取：{path}：{exc}") from exc
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (
            getattr(info, "st_nlink", 1) != 1
            or os.name == "nt"
            and getattr(os.lstat(path), "st_file_attributes", 0) & 0x400
        ):
            raise RoundError("审核轮次文件必须是普通文件。")
        payload = handle.read(MAX_ROUND_BYTES + 1)
    if len(payload) > MAX_ROUND_BYTES:
        raise RoundError("审核轮次文件超过 64KB 上限。")
    try:
        return _validate_round(json.loads(payload))
    except json.JSONDecodeError as exc:
        raise RoundError(f"审核轮次文件损坏：{path}") from exc


def _write_round(
    path: Path, round_data: dict[str, Any], base: Path, manifest: Path
) -> None:
    _ensure_round_dir(path.parent, base)
    payload = (
        json.dumps(round_data, ensure_ascii=False, indent=2, allow_nan=False).encode(
            "utf-8"
        )
        + b"\n"
    )
    if len(payload) > MAX_ROUND_BYTES:
        raise RoundError("审核轮次文件超过 64KB 上限。")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise RoundError("审核轮次已存在。") from exc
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


def create_round(
    dataset_dir: str | Path,
    case_id: str,
    reviewers: list[str],
    *,
    min_reviewers: int = 2,
    min_agreement: float = 0.8,
    created_by: str = "",
    submissions_dir: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        dataset = load_dataset(root)
        case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
        if case is None:
            raise RoundError(f"数据集中不存在用例 {case_id}。")
        round_data = _validate_round(
            {
                "schema_version": ROUND_SCHEMA_VERSION,
                "round_id": uuid.uuid4().hex,
                "dataset_id": dataset["id"],
                "dataset_version": dataset["version"],
                "dataset_hash": dataset["dataset_hash"],
                "case_id": case_id,
                "media_sha256": case["media_sha256"],
                "annotation_content_sha256": case["annotation"]["review"][
                    "content_sha256"
                ],
                "assigned_reviewers": reviewers,
                "min_reviewers": min_reviewers,
                "min_agreement": min_agreement,
                "created_at": _now(),
                "created_by": created_by,
                "status": "open",
            }
        )
        base = _base(root, submissions_dir)
        path = _round_path(base, round_data["round_id"])
        _write_round(path, round_data, base, root / "dataset.json")
        return {**round_data, "file": str(path)}


def list_rounds(
    dataset_dir: str | Path,
    *,
    case_id: str | None = None,
    submissions_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        dataset = load_dataset(root)
        base = _base(root, submissions_dir)
        directory = base / "rounds"
        if not directory.exists():
            return []
        if (
            directory.is_symlink()
            or getattr(os.lstat(directory), "st_file_attributes", 0) & 0x400
        ):
            raise RoundError("审核轮次目录不能是链接。")
        rows = []
        for path in sorted(directory.glob("*.json")):
            row = _read_round(path)
            if (
                row["dataset_id"] != dataset["id"]
                or row["dataset_version"] != dataset["version"]
            ):
                continue
            if case_id is not None and row["case_id"] != case_id:
                continue
            rows.append(row)
        rows.sort(key=lambda row: (row["created_at"], row["round_id"]))
        return rows


def get_round(
    dataset_dir: str | Path,
    round_id: str,
    *,
    submissions_dir: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        dataset = load_dataset(root)
        base = _base(root, submissions_dir)
        row = _read_round(_round_path(base, round_id))
        if (
            row["dataset_id"] != dataset["id"]
            or row["dataset_version"] != dataset["version"]
        ):
            raise RoundError("审核轮次不属于当前数据集。")
        return row


def validate_round(
    dataset: dict[str, Any],
    case: dict[str, Any],
    round_id: str,
    base: Path,
    *,
    require_open: bool = False,
) -> dict[str, Any]:
    row = _read_round(_round_path(base, round_id))
    if (
        row["dataset_id"] != dataset["id"]
        or row["dataset_version"] != dataset["version"]
        or row["case_id"] != case["id"]
        or row["media_sha256"] != case["media_sha256"]
        or row["annotation_content_sha256"]
        != case["annotation"]["review"]["content_sha256"]
    ):
        raise RoundError("审核轮次与当前数据集、媒体或标注内容不匹配。")
    if require_open and row["status"] != "open":
        raise RoundError("审核轮次已关闭。")
    return row


def validate_round_for_reporting(
    dataset: dict[str, Any], case: dict[str, Any], round_id: str, base: Path
) -> dict[str, Any]:
    row = _read_round(_round_path(base, round_id))
    if (
        row["dataset_id"] != dataset["id"]
        or row["dataset_version"] != dataset["version"]
        or row["case_id"] != case["id"]
        or row["media_sha256"] != case["media_sha256"]
    ):
        raise RoundError("审核轮次与当前数据集、用例或媒体不匹配。")
    if (
        row["annotation_content_sha256"]
        != case["annotation"]["review"]["content_sha256"]
    ):
        if case["annotation"]["review"]["reviewer_id"] != "adjudication":
            raise RoundError("审核轮次与当前标注内容不匹配。")
        row["stale_after_adjudication"] = True
    return row


def close_round(
    dataset_dir: str | Path,
    round_id: str,
    *,
    submissions_dir: str | Path | None = None,
) -> dict[str, Any]:
    from .video_annotation_review import _atomic_write, _copy_windows_security

    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        dataset = load_dataset(root)
        base = _base(root, submissions_dir)
        path = _round_path(base, round_id)
        row = _read_round(path)
        if (
            row["dataset_id"] != dataset["id"]
            or row["dataset_version"] != dataset["version"]
        ):
            raise RoundError("审核轮次不属于当前数据集。")
        if row["status"] == "closed":
            return row
        row["status"] = "closed"
        row["closed_at"] = _now()
        payload = (
            json.dumps(row, ensure_ascii=False, indent=2, allow_nan=False).encode(
                "utf-8"
            )
            + b"\n"
        )
        _atomic_write(path, payload)
        if os.name == "nt":
            _copy_windows_security(root / "dataset.json", path)
        return row
