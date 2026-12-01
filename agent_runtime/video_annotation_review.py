"""Local review workflow for video-event annotations with a recoverable ledger."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import uuid
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from . import video_events
from .video_event_benchmark import (
    DATASET_SCHEMA_VERSION,
    MAX_ANNOTATION_BYTES,
    DatasetError,
    load_dataset,
    sha256_file,
)
from .video_review_packet import PacketError, build_packet

REVIEW_LEDGER_SCHEMA_VERSION = "video-annotation-review-v2"
LEGACY_REVIEW_LEDGER_SCHEMA_VERSION = "video-annotation-review-v1"
MAX_LEDGER_LINE_BYTES = 2 * 1024 * 1024
MAX_LEDGER_BYTES = 50 * 1024 * 1024


class ReviewError(ValueError):
    pass


def _invalid_win_handle(handle) -> bool:
    import ctypes

    invalid = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
    return handle in (None, 0, -1, invalid)


def _same_file(left: str | Path, right: str | Path) -> bool:
    if Path(left).resolve() == Path(right).resolve():
        return True
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def _same_handle_file(handle, path: Path) -> bool:
    try:
        opened = os.fstat(handle.fileno())
        target = path.stat()
    except OSError:
        return False
    return (opened.st_dev, opened.st_ino) == (target.st_dev, target.st_ino)


def _copy_windows_security(source: Path, target: Path) -> None:
    if os.name != "nt":
        return
    import ctypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    get_security = advapi32.GetFileSecurityW
    get_security.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    get_security.restype = ctypes.c_int
    set_security = advapi32.SetFileSecurityW
    set_security.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_void_p]
    set_security.restype = ctypes.c_int
    needed = ctypes.c_ulong()
    get_security(str(source), 7, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_string_buffer(needed.value)
    if not get_security(str(source), 7, buffer, needed, ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not set_security(str(target), 7, buffer):
        raise ctypes.WinError(ctypes.get_last_error())


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_void_p,
        ]
        create_file.restype = ctypes.c_void_p
        flush = kernel32.FlushFileBuffers
        flush.argtypes = [ctypes.c_void_p]
        flush.restype = ctypes.c_int
        close = kernel32.CloseHandle
        close.argtypes = [ctypes.c_void_p]
        handle = create_file(str(path), 0x40000000, 7, None, 3, 0x02000000, None)
        if _invalid_win_handle(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not flush(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            close(handle)
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path: Path, payload: bytes) -> tuple[int, int]:
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    fd, temporary = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            if path.exists():
                _copy_windows_security(path, Path(temporary))
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            temp_info = os.fstat(handle.fileno())
            expected_identity = (temp_info.st_dev, temp_info.st_ino)
        os.replace(temporary, path)
        _fsync_directory(path.parent)
        info = path.stat()
        if (info.st_dev, info.st_ino) != expected_identity:
            raise OSError("标注替换后的文件身份与临时文件不一致。")
        return expected_identity
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _ledger_lock(path: Path):
    lock_root = Path(tempfile.gettempdir()) / "docmind-video-review-locks"
    name = (
        hashlib.sha256(
            os.path.normcase(os.path.abspath(path)).encode("utf-8")
        ).hexdigest()
        + ".lock"
    )
    return cross_process_lock(lock_root / name, timeout=10)


def _reject_ledger_link(path: Path) -> None:
    for candidate in (path, *path.parents):
        is_junction = getattr(candidate, "is_junction", lambda: False)()
        if candidate.is_symlink() or is_junction:
            raise ReviewError("审核账本路径不能包含符号链接或 junction。")
        if not candidate.exists():
            continue


def _prepare_ledger_path(path: Path, protected: set[Path]) -> Path:
    absolute = Path(os.path.abspath(path))
    _reject_ledger_link(absolute)
    resolved = absolute.resolve()
    if resolved.exists():
        info = resolved.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ReviewError("审核账本必须是普通文件且不能有硬链接别名。")
        if any(_same_file(resolved, item) for item in protected):
            raise ReviewError("审核账本不能覆盖数据集清单、媒体、标注、字幕或源媒体。")
    return absolute


def _ensure_ledger_parent(path: Path, protection: dict[str, Any]) -> None:
    _verify_parent_guard(path, protection["ledger_parent_guard"])
    ancestor = Path(protection["ledger_parent_guard"][0])
    target = path.parent
    try:
        relative = target.relative_to(ancestor)
    except ValueError as exc:
        raise ReviewError("审核账本父目录不在预期路径下。") from exc
    current = ancestor
    for part in relative.parts:
        current = current / part
        _reject_ledger_link(current)
        try:
            current.mkdir()
        except FileExistsError:
            pass
        _reject_ledger_link(current)
        if not current.is_dir():
            raise ReviewError("审核账本父目录不是目录。")
    _verify_parent_guard(path, protection["ledger_parent_guard"])
    info = target.stat()
    protection["ledger_parent_guard"] = (
        str(Path(os.path.abspath(target))),
        (info.st_dev, info.st_ino),
    )


def _parent_guard(path: Path) -> tuple[str, tuple[int, int]]:
    parent = path.parent
    while not parent.exists():
        if parent == parent.parent:
            raise ReviewError("审核账本父目录不存在。")
        parent = parent.parent
    resolved = parent.resolve()
    info = resolved.stat()
    return str(resolved), (info.st_dev, info.st_ino)


@contextmanager
def _pin_directory(path: Path):
    if os.name != "nt":
        yield
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    create_file.restype = ctypes.c_void_p
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    handle = create_file(str(path), 0x80000000, 3, None, 3, 0x02000000, None)
    if _invalid_win_handle(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        close(handle)


@contextmanager
def _pin_file(path: Path):
    if os.name != "nt":
        with open(path, "rb") as handle:
            yield handle
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    create_file.restype = ctypes.c_void_p
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    handle = create_file(str(path), 0x80000000, 3, None, 3, 0x80, None)
    if _invalid_win_handle(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        close(handle)


def _verify_parent_guard(path: Path, guard: tuple[str, tuple[int, int]]) -> None:
    resolved = Path(guard[0]).resolve()
    info = resolved.stat()
    if (str(resolved), (info.st_dev, info.st_ino)) != guard:
        raise ReviewError("审核账本父目录在检查期间发生变化。")


def _verify_root(protection: dict[str, Any]) -> None:
    if "root" not in protection:
        return
    info = protection["root"].stat()
    if (info.st_dev, info.st_ino) != protection["root_identity"]:
        raise ReviewError("数据集根目录在检查期间发生变化。")


def _verify_ledger_handle(handle, path: Path, protection: dict[str, Any]) -> None:
    info = os.fstat(handle.fileno())
    identity = (info.st_dev, info.st_ino)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ReviewError("审核账本必须是普通文件且不能有硬链接别名。")
    if os.name == "nt":
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
        if attributes & 0x400:
            raise ReviewError("审核账本不能是 reparse point（重解析点）。")
    if identity in protection["identities"]:
        raise ReviewError("审核账本句柄与受保护数据集文件重叠。")
    if not _same_handle_file(handle, path):
        raise ReviewError("审核账本句柄与规范路径已不是同一文件。")
    if protection.get("ledger_parent_guard") is not None:
        _verify_parent_guard(
            protection["ledger_path"], protection["ledger_parent_guard"]
        )
    if "root" in protection:
        _verify_root(protection)


def _append_to_handle(handle, record: dict[str, Any]) -> int:
    handle.seek(0, os.SEEK_END)
    start = handle.tell()
    if start:
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) != b"\n":
            handle.seek(0, os.SEEK_END)
            handle.write(b"\n")
    handle.seek(0, os.SEEK_END)
    encoded = (
        json.dumps(
            record, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
        + b"\n"
    )
    if len(encoded) > MAX_LEDGER_LINE_BYTES:
        raise ReviewError("审核账本记录超过 2MB 上限。")
    handle.seek(0, os.SEEK_END)
    if handle.tell() + len(encoded) > MAX_LEDGER_BYTES:
        raise ReviewError("审核账本超过 50MB 上限。")
    handle.write(encoded)
    handle.flush()
    os.fsync(handle.fileno())
    return start


def _terminal_record(record: dict[str, Any], phase: str) -> dict[str, Any]:
    terminal = dict(record)
    terminal.pop("annotation_before_b64", None)
    terminal["phase"] = phase
    return terminal


def _append_ledger(
    path: Path, record: dict[str, Any], protection: dict[str, Any]
) -> None:
    path = _prepare_ledger_path(path, protection["paths"])
    _ensure_ledger_parent(path, protection)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    with _ledger_lock(path), _pin_directory(path.parent):
        created = not path.exists()
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, "a+b") as handle:
            _verify_ledger_handle(handle, path, protection)
            if created:
                try:
                    _copy_windows_security(protection["manifest"], path)
                except Exception:
                    handle.close()
                    path.unlink(missing_ok=True)
                    raise
            start = handle.seek(0, os.SEEK_END)
            payload = dict(record)
            payload["recorded_at"] = datetime.now(UTC).isoformat(
                timespec="milliseconds"
            )
            try:
                _append_to_handle(handle, payload)
            except BaseException:
                handle.seek(start)
                handle.truncate()
                handle.flush()
                os.fsync(handle.fileno())
                raise
        _fsync_directory(path.parent)


def _review_record_core(record: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in record.items()
        if key not in {"phase", "recorded_at", "annotation_before_b64"}
    }


def _validate_new_ledger_record(record: dict[str, Any]) -> None:
    phase = record.get("phase")
    review_id = record.get("review_id")
    if phase is None and review_id is None:
        raise ReviewError("审核账本记录缺少 phase 与 review_id。")
    if not isinstance(phase, str) or phase not in {
        "prepared",
        "committed",
        "aborted",
    }:
        raise ReviewError("审核账本 phase 无效。")
    if not isinstance(review_id, str) or not re.fullmatch(r"[0-9a-f]{32}", review_id):
        raise ReviewError("审核账本 review_id 无效。")
    for key in (
        "dataset_id",
        "dataset_version",
        "dataset_root",
        "annotation_path",
        "case_id",
    ):
        if not isinstance(record.get(key), str) or not record[key]:
            raise ReviewError(f"审核账本缺少 {key}。")
    for key in (
        "media_sha256",
        "content_sha256",
        "annotation_sha256_before",
        "annotation_sha256_after",
    ):
        value = record.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ReviewError(f"审核账本 {key} 无效。")
    encoded_original = record.get("annotation_before_b64")
    if phase == "prepared":
        if not isinstance(encoded_original, str):
            raise ReviewError("审核账本缺少原始标注备份。")
        try:
            original = base64.b64decode(encoded_original, validate=True)
        except (ValueError, TypeError) as exc:
            raise ReviewError("审核账本原始标注备份无效。") from exc
        if (
            len(original) > MAX_ANNOTATION_BYTES
            or hashlib.sha256(original).hexdigest()
            != record["annotation_sha256_before"]
        ):
            raise ReviewError("审核账本原始标注备份与写入前哈希不一致。")
    action = record.get("action")
    if not isinstance(action, str) or action not in {"approve", "reject"}:
        raise ReviewError("审核账本 action 无效。")
    try:
        normalized = video_events.validate_review_summary(
            record.get("annotation_review")
        )
    except video_events.AnnotationError as exc:
        raise ReviewError(f"审核账本审核摘要无效：{exc}") from exc
    if normalized != record.get("annotation_review"):
        raise ReviewError("审核账本审核摘要不是规范形式。")
    if not normalized["reviewer_id"] or not normalized["reviewed_at"]:
        raise ReviewError("审核账本必须记录非空审核者与审核时间。")
    if normalized["content_sha256"] != record["content_sha256"]:
        raise ReviewError("审核账本内容哈希与审核摘要不一致。")
    if record.get("reviewer_id") != normalized["reviewer_id"]:
        raise ReviewError("审核账本审核者与审核摘要不一致。")
    if record.get("reviewed_at") != normalized["reviewed_at"]:
        raise ReviewError("审核账本审核时间与审核摘要不一致。")
    if record.get("review_notes") != normalized["review_notes"]:
        raise ReviewError("审核账本审核说明与审核摘要不一致。")
    expected_status = "approved" if record["action"] == "approve" else "rejected"
    if normalized["status"] != expected_status:
        raise ReviewError("审核账本 action 与审核状态不一致。")


def _validate_ledger_chain(records: list[dict[str, Any]]) -> None:
    prepared = {}
    active_by_case = {}
    expected_hash = {}
    terminal = set()
    for record in records:
        if record.get("schema_version") == LEGACY_REVIEW_LEDGER_SCHEMA_VERSION:
            continue
        _validate_new_ledger_record(record)
        review_id = record["review_id"]
        case_id = record["case_id"]
        core = _review_record_core(record)
        if record["phase"] == "prepared":
            if review_id in prepared or review_id in terminal:
                raise ReviewError("审核账本 review_id 重复。")
            if case_id in active_by_case:
                raise ReviewError("审核账本同一用例存在多个未闭合 prepared。")
            if (
                case_id in expected_hash
                and record["annotation_sha256_before"] != expected_hash[case_id]
            ):
                raise ReviewError("审核账本 prepared 与上一终态后的标注哈希不一致。")
            prepared[review_id] = core
            active_by_case[case_id] = review_id
        else:
            if review_id not in prepared or prepared[review_id] != core:
                raise ReviewError("审核账本终态记录没有匹配的 prepared 记录。")
            if review_id in terminal or active_by_case.get(case_id) != review_id:
                raise ReviewError("审核账本终态顺序无效。")
            terminal.add(review_id)
            active_by_case.pop(case_id, None)
            expected_hash[case_id] = record[
                "annotation_sha256_after"
                if record["phase"] == "committed"
                else "annotation_sha256_before"
            ]


def _validate_legacy_ledger(records: list[dict[str, Any]]) -> None:
    prepared = set()
    terminal = set()
    for record in records:
        if record.get("schema_version") != LEGACY_REVIEW_LEDGER_SCHEMA_VERSION:
            continue
        phase = record.get("phase")
        if phase is not None and not isinstance(phase, str):
            raise ReviewError("审核账本旧版 phase 无效。")
        review_id = record.get("review_id")
        if review_id is not None and not isinstance(review_id, str):
            raise ReviewError("审核账本旧版 review_id 无效。")
        if phase == "prepared" and (not isinstance(review_id, str) or not review_id):
            raise ReviewError("审核账本旧版 prepared 缺少有效 review_id。")
        if not isinstance(review_id, str) or not review_id:
            continue
        if phase == "prepared":
            prepared.add(review_id)
        elif phase in {"committed", "aborted"}:
            terminal.add(review_id)
    if prepared - terminal:
        raise ReviewError("审核账本旧版 prepared 缺少备份，无法安全恢复。")


def _read_ledger(path: Path, protection: dict[str, Any]) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    path = _prepare_ledger_path(path, protection["paths"])
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with _ledger_lock(path), _pin_directory(path.parent):
        fd = os.open(path, flags)
        with os.fdopen(fd, "r+b") as handle:
            _verify_ledger_handle(handle, path, protection)
            raw = handle.read(MAX_LEDGER_BYTES + 1)
            if len(raw) > MAX_LEDGER_BYTES:
                raise ReviewError("审核账本超过 50MB 上限。")
            if raw and not raw.endswith(b"\n"):
                tail = raw[raw.rfind(b"\n") + 1 :]
                try:
                    json.loads(tail)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    cutoff = raw.rfind(b"\n") + 1
                    handle.seek(cutoff)
                    handle.truncate()
                    handle.flush()
                    os.fsync(handle.fileno())
                    raw = raw[:cutoff]
    records = []
    for line_number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReviewError(f"审核账本第 {line_number} 行损坏。") from exc
        schema = record.get("schema_version") if isinstance(record, dict) else None
        if not isinstance(schema, str) or schema not in {
            LEGACY_REVIEW_LEDGER_SCHEMA_VERSION,
            REVIEW_LEDGER_SCHEMA_VERSION,
        }:
            raise ReviewError(f"审核账本第 {line_number} 行版本无效。")
        records.append(record)
    try:
        _validate_legacy_ledger(records)
        _validate_ledger_chain(records)
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ReviewError):
            raise
        raise ReviewError(f"审核账本结构无效：{exc}") from exc
    return records


def _protected_paths(dataset: dict[str, Any]) -> set[Path]:
    protected = {dataset["manifest_path"].resolve()}
    for case in dataset["cases"]:
        protected.add(case["media_path"].resolve())
        protected.add(case["annotation_path"].resolve())
        if case.get("source"):
            protected.add(case["source"]["media_path"].resolve())
        if case.get("subtitle_path"):
            protected.add(case["subtitle_path"].resolve())
    return protected


def _protection(dataset: dict[str, Any]) -> dict[str, Any]:
    paths = _protected_paths(dataset)
    identities = set()
    for path in paths:
        if not path.exists():
            continue
        info = path.stat()
        identities.add((info.st_dev, info.st_ino))
    root = Path(dataset["root"]).resolve()
    root_info = root.stat()
    return {
        "paths": paths,
        "identities": identities,
        "manifest": dataset["manifest_path"].resolve(),
        "root": root,
        "root_identity": (root_info.st_dev, root_info.st_ino),
    }


def _recover_ledger(
    path: Path, dataset: dict[str, Any], protection: dict[str, Any]
) -> None:
    records = _read_ledger(path, protection)
    cases = {case["id"]: case for case in dataset["cases"]}
    for record in records:
        if (
            record.get("phase") is None
            or record.get("schema_version") == LEGACY_REVIEW_LEDGER_SCHEMA_VERSION
        ):
            continue
        case = cases.get(record.get("case_id"))
        if case is None:
            raise ReviewError("审核账本记录引用了未知用例。")
        if (
            record.get("dataset_id") != dataset.get("id")
            or record.get("dataset_version") != dataset.get("version")
            or record.get("media_sha256") != case.get("media_sha256")
            or record.get("dataset_root") != str(Path(dataset["root"]).resolve())
            or record.get("annotation_path")
            != str(Path(case["annotation_path"]).resolve())
        ):
            raise ReviewError("审核账本记录与当前数据集身份不一致。")
    closed = {
        row.get("review_id")
        for row in records
        if row.get("phase") in {"committed", "aborted"}
    }
    for record in records:
        review_id = record.get("review_id")
        if record.get("phase") != "prepared" or not review_id or review_id in closed:
            continue
        case = cases.get(record.get("case_id"))
        if case is None:
            raise ReviewError("审核账本 prepared 记录引用了未知用例。")
        before = record.get("annotation_sha256_before")
        after = record.get("annotation_sha256_after")
        if not isinstance(before, str) or not isinstance(after, str):
            raise ReviewError("审核账本 prepared 记录缺少标注哈希。")
        try:
            current_hash = sha256_file(case["annotation_path"])
        except OSError:
            current_hash = None
        if current_hash == before:
            _append_ledger(path, _terminal_record(record, "aborted"), protection)
        elif current_hash == after:
            raw = json.loads(case["annotation_path"].read_text(encoding="utf-8-sig"))
            spec = video_events.validate_annotation(raw)
            if spec["review"] != record.get("annotation_review"):
                raise ReviewError("审核账本 prepared 记录与当前标注审核状态不一致。")
            _append_ledger(path, _terminal_record(record, "committed"), protection)
        else:
            original = base64.b64decode(record["annotation_before_b64"], validate=True)
            _atomic_write(case["annotation_path"], original)
            _append_ledger(path, _terminal_record(record, "aborted"), protection)
        closed.add(review_id)


def _recovery_dataset(dataset_dir: str | Path) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    manifest_path = root / "dataset.json"
    if manifest_path.stat().st_size > MAX_ANNOTATION_BYTES:
        raise ReviewError("数据集清单超过 1MB 上限。")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReviewError(f"数据集清单无法读取：{exc}") from exc
    if (
        not isinstance(raw, dict)
        or raw.get("schema_version") != DATASET_SCHEMA_VERSION
        or not isinstance(raw.get("id"), str)
        or not raw["id"].strip()
        or not isinstance(raw.get("version"), str)
        or not raw["version"].strip()
        or not isinstance(raw.get("cases"), list)
        or not 1 <= len(raw["cases"]) <= 500
    ):
        raise ReviewError("数据集清单无法用于审核恢复。")

    def dataset_file(value: Any) -> Path:
        text = str(value or "").strip()
        if not text:
            raise ReviewError("数据集清单缺少文件路径。")
        candidate = Path(text)
        if candidate.is_absolute():
            raise ReviewError("数据集文件必须使用相对路径。")
        path = (root / candidate).resolve()
        if not path.is_relative_to(root):
            raise ReviewError("数据集文件路径越界。")
        return path

    dataset_id = raw["id"].strip()
    dataset_version = raw["version"].strip()
    cases = []
    seen = set()
    for row in raw["cases"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ReviewError("数据集清单用例无效。")
        case_id = row["id"].strip()
        if not case_id or case_id in seen:
            raise ReviewError("数据集清单用例无效。")
        seen.add(case_id)
        media_hash = row.get("media_sha256")
        if not isinstance(media_hash, str):
            raise ReviewError("数据集清单媒体哈希无效。")
        media_hash = media_hash.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", media_hash):
            raise ReviewError("数据集清单媒体哈希无效。")
        source_raw = row.get("source")
        source = None
        if isinstance(source_raw, dict):
            source = {"media_path": dataset_file(source_raw.get("media"))}
        subtitle = row.get("subtitles")
        cases.append(
            {
                "id": case_id,
                "media_path": dataset_file(row.get("media")),
                "annotation_path": dataset_file(row.get("annotation")),
                "media_sha256": media_hash,
                "source": source,
                "subtitle_path": dataset_file(subtitle) if subtitle else None,
            }
        )
    manifest_info = manifest_path.stat()
    return {
        "id": dataset_id,
        "version": dataset_version,
        "root": root,
        "manifest_path": manifest_path,
        "manifest_hash": sha256_file(manifest_path),
        "manifest_identity": (manifest_info.st_dev, manifest_info.st_ino),
        "cases": cases,
    }


def list_reviews(dataset_dir: str | Path) -> dict[str, Any]:
    dataset = load_dataset(dataset_dir)
    return {
        "schema_version": REVIEW_LEDGER_SCHEMA_VERSION,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "cases": [
            {
                "case_id": case["id"],
                "annotation_kind": case["annotation"]["annotation_kind"],
                "annotation_sha256": case["annotation_hash"],
                "annotation_review": case["annotation"]["review"],
                "gold_eligible": case["annotation"]["review"]["gold_eligible"],
            }
            for case in dataset["cases"]
        ],
    }


def apply_review(
    dataset_dir: str | Path,
    case_id: str,
    action: str,
    reviewer_id: str,
    *,
    notes: str = "",
    reviewed_at: str = "",
    ledger: str | Path | None = None,
    event_overrides: list[dict[str, Any]] | None = None,
    forbidden_overrides: list[str] | None = None,
    expected_content_sha256: str = "",
    expected_dataset_hash: str = "",
    round_id: str = "",
) -> dict[str, Any]:
    if action not in {"approve", "reject"}:
        raise ReviewError("action 必须是 approve 或 reject。")
    if not isinstance(reviewer_id, str) or not 1 <= len(reviewer_id.strip()) <= 120:
        raise ReviewError("reviewer_id 必须是不超过 120 字符的非空字符串。")
    if not isinstance(notes, str) or len(notes) > 1000:
        raise ReviewError("review_notes 必须是不超过 1000 字符的字符串。")
    if not isinstance(reviewed_at, str):
        raise ReviewError("reviewed_at 必须是带时区的 ISO 时间字符串。")
    root = Path(dataset_dir).resolve()
    manifest_path = root / "dataset.json"
    ledger_path = (
        Path(ledger) if ledger is not None else root / "annotation-reviews.jsonl"
    )
    with cross_process_lock(manifest_path, timeout=10), ExitStack() as stack:
        initial = _recovery_dataset(root)
        stack.enter_context(_pin_file(manifest_path))
        manifest_info = manifest_path.stat()
        if (
            manifest_info.st_dev,
            manifest_info.st_ino,
        ) != initial["manifest_identity"] or sha256_file(manifest_path) != initial[
            "manifest_hash"
        ]:
            raise ReviewError("数据集清单在审核恢复前发生变化。")
        recovery_protection = _protection(initial)
        recovery_protection["ledger_path"] = ledger_path.absolute()
        recovery_protection["ledger_parent_guard"] = _parent_guard(ledger_path)
        stack.enter_context(_pin_directory(root))
        stack.enter_context(
            _pin_directory(Path(recovery_protection["ledger_parent_guard"][0]))
        )
        ledger_path = _prepare_ledger_path(ledger_path, recovery_protection["paths"])
        _recover_ledger(ledger_path, initial, recovery_protection)
        if sha256_file(manifest_path) != initial["manifest_hash"]:
            raise ReviewError("数据集清单在审核恢复期间发生变化。")
        dataset = load_dataset(root)
        case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
        if case is None:
            raise ReviewError(f"数据集中不存在用例 {case_id}。")
        if expected_dataset_hash and expected_dataset_hash != dataset["dataset_hash"]:
            raise ReviewError("数据集哈希已变化，请重新计算审核一致性。")
        protection = _protection(dataset)
        annotation_path = Path(case["annotation_path"])
        annotation_info = annotation_path.stat()
        protection["annotation_path"] = annotation_path
        protection["annotation_identity"] = (
            annotation_info.st_dev,
            annotation_info.st_ino,
        )
        protection["ledger_path"] = recovery_protection["ledger_path"]
        protection["ledger_parent_guard"] = recovery_protection["ledger_parent_guard"]
        annotation_path = Path(case["annotation_path"])
        original = annotation_path.read_bytes()
        if sha256_file(annotation_path) != case["annotation_hash"]:
            raise ReviewError("标注已在数据集加载后变化，请重新加载后审核。")
        try:
            raw = json.loads(original.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReviewError(f"标注 JSON 无法读取或解析：{exc}") from exc
        if not isinstance(raw, dict):
            raise ReviewError("标注必须是 JSON 对象。")
        if "review" in raw and not isinstance(raw["review"], dict):
            raise ReviewError("标注 review 必须是对象。")
        try:
            original_spec = video_events.validate_annotation(raw)
        except video_events.AnnotationError as exc:
            raise ReviewError(f"标注校验失败：{exc}") from exc
        if (
            expected_content_sha256
            and expected_content_sha256 != original_spec["review"]["content_sha256"]
        ):
            raise ReviewError("标注内容哈希已变化，请重新计算审核一致性。")
        if event_overrides is not None:
            raw["events"] = event_overrides
        if forbidden_overrides is not None:
            raw["forbidden_events"] = forbidden_overrides
        try:
            current = video_events.validate_annotation(raw)
        except video_events.AnnotationError as exc:
            raise ReviewError(f"标注校验失败：{exc}") from exc
        content_hash = current["review"]["content_sha256"]
        timestamp = reviewed_at.strip() or datetime.now(UTC).isoformat(
            timespec="seconds"
        )
        status = "approved" if action == "approve" else "rejected"
        fields = {
            "review_status": status,
            "reviewer_id": reviewer_id.strip(),
            "reviewed_at": timestamp,
            "reviewed_content_sha256": content_hash,
            "review_notes": notes,
        }
        if isinstance(raw.get("review"), dict):
            raw["review"].update(
                {
                    "status": status,
                    "reviewer_id": fields["reviewer_id"],
                    "reviewed_at": timestamp,
                    "reviewed_content_sha256": content_hash,
                    "review_notes": notes,
                }
            )
        else:
            raw.update(fields)
        try:
            updated = video_events.validate_annotation(raw)
        except video_events.AnnotationError as exc:
            raise ReviewError(f"审核后的标注校验失败：{exc}") from exc
        if updated["review"]["content_sha256"] != content_hash:
            raise ReviewError("审核操作意外改变了标注语义内容。")
        payload = (
            json.dumps(raw, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode("utf-8")
        if len(payload) > MAX_ANNOTATION_BYTES:
            raise ReviewError("审核后的标注超过 1MB 上限。")
        after_hash = hashlib.sha256(payload).hexdigest()
        record = {
            "schema_version": REVIEW_LEDGER_SCHEMA_VERSION,
            "review_id": uuid.uuid4().hex,
            "dataset_id": dataset["id"],
            "dataset_version": dataset["version"],
            "dataset_hash": dataset["dataset_hash"],
            "dataset_root": str(root.resolve()),
            "case_id": case_id,
            "round_id": round_id or "ad-hoc",
            "media_sha256": case["media_sha256"],
            "annotation_path": str(annotation_path.resolve()),
            "action": action,
            "reviewer_id": reviewer_id.strip(),
            "reviewed_at": timestamp,
            "review_notes": notes,
            "content_sha256": content_hash,
            "annotation_sha256_before": case["annotation_hash"],
            "annotation_sha256_after": after_hash,
            "annotation_before_b64": base64.b64encode(original).decode("ascii"),
            "annotation_review": updated["review"],
            "phase": "prepared",
        }
        try:
            _append_ledger(ledger_path, record, protection)
        except Exception as exc:
            raise ReviewError(f"审核账本意图写入失败，标注未改变：{exc}") from exc
        _verify_root(protection)
        _verify_parent_guard(
            protection["ledger_path"], protection["ledger_parent_guard"]
        )
        stack.enter_context(_pin_directory(ledger_path.parent))
        _verify_parent_guard(
            protection["ledger_path"], protection["ledger_parent_guard"]
        )
        current_info = annotation_path.stat()
        if (
            current_info.st_dev,
            current_info.st_ino,
        ) != protection["annotation_identity"]:
            raise ReviewError("标注文件在写入前被替换。")
        try:
            written_identity = _atomic_write(annotation_path, payload)
        except BaseException:
            try:
                try:
                    current_hash = sha256_file(annotation_path)
                except OSError:
                    current_hash = None
                if current_hash == after_hash:
                    _append_ledger(
                        ledger_path, _terminal_record(record, "committed"), protection
                    )
                elif current_hash == case["annotation_hash"]:
                    _append_ledger(
                        ledger_path, _terminal_record(record, "aborted"), protection
                    )
                else:
                    _atomic_write(annotation_path, original)
                    _append_ledger(
                        ledger_path, _terminal_record(record, "aborted"), protection
                    )
            except Exception:
                pass
            raise
        with _pin_file(annotation_path):
            _verify_root(protection)
            written_info = annotation_path.stat()
            identity_mismatch = (
                written_info.st_dev,
                written_info.st_ino,
            ) != written_identity
        if identity_mismatch:
            try:
                _atomic_write(annotation_path, original)
                _append_ledger(
                    ledger_path, _terminal_record(record, "aborted"), protection
                )
            except Exception as rollback_exc:
                raise ReviewError(
                    f"标注写后身份异常且回滚失败：{rollback_exc}"
                ) from rollback_exc
            raise ReviewError("标注文件在写入后被替换，已恢复原标注。")
        stack.enter_context(_pin_file(annotation_path))
        pinned_info = annotation_path.stat()
        if (pinned_info.st_dev, pinned_info.st_ino) != written_identity:
            raise ReviewError("标注文件在提交前被替换。")
        if sha256_file(annotation_path) != after_hash:
            raise ReviewError("标注写入后的哈希与审核意图不一致。")
        try:
            _append_ledger(
                ledger_path, _terminal_record(record, "committed"), protection
            )
        except Exception as exc:
            raise ReviewError(
                f"标注已更新但审核账本提交失败，保留 prepared 记录供下次恢复：{exc}"
            ) from exc
        refreshed = load_dataset(root)
    return {
        "changed": True,
        "dataset_id": refreshed["id"],
        "dataset_version": refreshed["version"],
        "dataset_hash_before": dataset["dataset_hash"],
        "dataset_hash_after": refreshed["dataset_hash"],
        "case_id": case_id,
        "action": action,
        "annotation_review": updated["review"],
        "gold_eligible": updated["review"]["gold_eligible"],
        "ledger_path": str(ledger_path),
    }


def apply_adjudication(
    dataset_dir: str | Path,
    case_id: str,
    *,
    min_reviewers: int = 2,
    min_agreement: float = 0.8,
    submissions_dir: str | Path | None = None,
    round_id: str | None = None,
    ledger: str | Path | None = None,
    reviewed_at: str = "",
) -> dict[str, Any]:
    from .video_review_agreement import build_adjudication

    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        candidate = build_adjudication(
            dataset_dir,
            case_id,
            min_reviewers=min_reviewers,
            min_agreement=min_agreement,
            submissions_dir=submissions_dir,
            round_id=round_id,
            reviewed_at=reviewed_at,
        )
        result = apply_review(
            dataset_dir,
            case_id,
            "approve",
            "adjudication",
            notes=candidate["notes"],
            reviewed_at=candidate["candidate"]["reviewed_at"],
            ledger=ledger,
            event_overrides=candidate["events"],
            forbidden_overrides=candidate["forbidden_events"],
            expected_content_sha256=candidate["report"]["annotation_content_sha256"],
            expected_dataset_hash=candidate["report"]["dataset_hash"],
            round_id=round_id or "",
        )
    result["agreement"] = candidate["report"]
    return result


def render_list(report: dict[str, Any]) -> str:
    gold_cases = sum(1 for row in report["cases"] if row["gold_eligible"])
    lines = [
        f"【视频标注审核｜{report['dataset_id']}@{report['dataset_version']}】",
        f"用例 {len(report['cases'])}｜金标准 {gold_cases}/{len(report['cases'])}",
    ]
    for row in report["cases"]:
        review = row["annotation_review"]
        gold_label = "是" if row["gold_eligible"] else "否"
        lines.append(
            f"{row['case_id']}｜{row['annotation_kind']}｜{review['status']}｜"
            f"金标准 {gold_label}｜{review['content_sha256'][:12]}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="列出、独立审核、计算一致性、仲裁、统计可靠性或生成视频标注审核证据包。"
    )
    parser.add_argument(
        "--dataset", help="数据集目录，包含 dataset.json；verify-export 不需要。"
    )
    parser.add_argument(
        "--ledger", help="审核账本 JSONL，默认 <数据集>/annotation-reviews.jsonl。"
    )
    parser.add_argument(
        "--submissions",
        help="独立审核目录，默认 <数据集>/independent-reviews。",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    list_parser = commands.add_parser("list", help="只读列出审核状态。")
    list_parser.add_argument("--json", action="store_true", help="输出 JSON。")
    packet_parser = commands.add_parser(
        "packet", help="生成离线人工审核证据包，不调用视觉模型。"
    )
    packet_parser.add_argument("--output", required=True, help="新的证据包输出目录。")
    packet_parser.add_argument(
        "--max-frames-per-case",
        type=int,
        default=24,
        help="每用例抽帧上限，默认 24，最大 60。",
    )
    round_create_parser = commands.add_parser(
        "round-create", help="创建指派审核员的审核轮次。"
    )
    round_create_parser.add_argument("--case", required=True, help="用例 ID。")
    round_create_parser.add_argument(
        "--reviewers", required=True, help="逗号分隔的审核者 ID。"
    )
    round_create_parser.add_argument("--min-reviewers", type=int, default=2)
    round_create_parser.add_argument("--min-agreement", type=float, default=0.8)
    round_create_parser.add_argument("--created-by", default="")
    round_list_parser = commands.add_parser("round-list", help="列出审核轮次。")
    round_list_parser.add_argument("--case", help="可选用例 ID 过滤。")
    round_close_parser = commands.add_parser("round-close", help="关闭审核轮次。")
    round_close_parser.add_argument("--round", required=True, help="轮次 ID。")
    submit_parser = commands.add_parser(
        "submit", help="提交独立审核，不覆盖其他审核者。"
    )
    submit_parser.add_argument("--case", required=True, help="用例 ID。")
    submit_parser.add_argument("--reviewer", required=True, help="审核者标识。")
    submit_parser.add_argument("--input", required=True, help="独立审核 JSON 文件。")
    submit_parser.add_argument("--round", help="审核轮次 ID，缺省为 ad-hoc。")
    agreement_parser = commands.add_parser(
        "agreement", help="按事件计算多审核员一致率。"
    )
    agreement_parser.add_argument("--case", required=True, help="用例 ID。")
    agreement_parser.add_argument("--min-reviewers", type=int, default=2)
    agreement_parser.add_argument("--min-agreement", type=float, default=0.8)
    agreement_parser.add_argument("--round", help="审核轮次 ID，缺省为 ad-hoc。")
    adjudicate_parser = commands.add_parser(
        "adjudicate", help="按多数一致结果生成或写回金标准标注。"
    )
    adjudicate_parser.add_argument("--case", required=True, help="用例 ID。")
    adjudicate_parser.add_argument("--min-reviewers", type=int, default=2)
    adjudicate_parser.add_argument("--min-agreement", type=float, default=0.8)
    adjudicate_parser.add_argument(
        "--apply", action="store_true", help="写回当前标注。"
    )
    adjudicate_parser.add_argument("--round", help="审核轮次 ID，缺省为 ad-hoc。")
    reliability_parser = commands.add_parser(
        "reliability", help="按当前仲裁金标准统计审核员可靠性。"
    )
    reliability_parser.add_argument("--case", required=True, help="用例 ID。")
    reliability_parser.add_argument("--round", help="只统计指定审核轮次。")
    reliability_parser.add_argument(
        "--leave-one-out", action="store_true", help="用其余审核者多数作为临时金标准。"
    )
    reliability_parser.add_argument("--min-agreement", type=float, default=0.8)
    report_parser = commands.add_parser(
        "report", help="生成只读审核管理 HTML/JSON 报告。"
    )
    report_parser.add_argument("--output", required=True, help="新的报告输出目录。")
    report_parser.add_argument("--round", help="只包含指定审核轮次。")
    export_parser = commands.add_parser(
        "export", help="导出带 SHA-256 校验的审核审计 ZIP。"
    )
    export_parser.add_argument("--output", required=True, help="新的审计 ZIP 路径。")
    verify_export_parser = commands.add_parser(
        "verify-export", help="校验审核审计 ZIP 的结构与哈希。"
    )
    verify_export_parser.add_argument("--input", required=True, help="审计 ZIP 路径。")
    import_export_parser = commands.add_parser(
        "import-export", help="校验并恢复审核审计 ZIP 到新目录。"
    )
    import_export_parser.add_argument("--input", required=True, help="审计 ZIP 路径。")
    import_export_parser.add_argument("--output", required=True, help="新的恢复目录。")
    restore_media_parser = commands.add_parser(
        "restore-media", help="从原始数据集补齐恢复目录缺失媒体。"
    )
    restore_media_parser.add_argument(
        "--restored", required=True, help="import-export 恢复出的数据集目录。"
    )
    restore_media_parser.add_argument(
        "--source", required=True, help="原始数据集目录。"
    )
    for name in ("approve", "reject"):
        command = commands.add_parser(
            name, help="批准标注。" if name == "approve" else "驳回标注。"
        )
        command.add_argument("--case", required=True, help="用例 ID。")
        command.add_argument("--reviewer", required=True, help="审核者标识。")
        command.add_argument("--notes", default="", help="审核说明。")
        command.add_argument(
            "--reviewed-at", default="", help="带时区的 ISO 审核时间。"
        )
    args = parser.parse_args(argv)
    if (
        args.command
        not in {
            "verify-export",
            "import-export",
            "restore-media",
        }
        and not args.dataset
    ):
        parser.error(
            "除 verify-export/import-export/restore-media 外必须提供 --dataset。"
        )
    try:
        if args.command == "packet":
            manifest = build_packet(
                args.dataset,
                args.output,
                max_frames_per_case=args.max_frames_per_case,
            )
            print(
                json.dumps(
                    {
                        "output": str(Path(args.output).resolve()),
                        "cases": len(manifest["cases"]),
                        "schema_version": manifest["schema_version"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "list":
            report = list_reviews(args.dataset)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print(render_list(report))
            return 0
        if args.command == "round-create":
            from .video_review_rounds import create_round

            reviewers = [
                value.strip() for value in args.reviewers.split(",") if value.strip()
            ]
            result = create_round(
                args.dataset,
                args.case,
                reviewers,
                min_reviewers=args.min_reviewers,
                min_agreement=args.min_agreement,
                created_by=args.created_by,
                submissions_dir=args.submissions,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "round-list":
            from .video_review_rounds import list_rounds

            result = list_rounds(
                args.dataset,
                case_id=args.case,
                submissions_dir=args.submissions,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "round-close":
            from .video_review_rounds import close_round

            result = close_round(
                args.dataset,
                args.round,
                submissions_dir=args.submissions,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "submit":
            from .video_review_agreement import submit_review

            path = Path(args.input)
            if path.stat().st_size > 1024 * 1024:
                raise ReviewError("独立审核输入超过 1MB 上限。")
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ReviewError("独立审核输入必须是 JSON 对象。")
            raw["reviewer_id"] = args.reviewer
            result = submit_review(
                args.dataset,
                args.case,
                raw,
                submissions_dir=args.submissions,
                round_id=args.round,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "agreement":
            from .video_review_agreement import compute_agreement

            report = compute_agreement(
                args.dataset,
                args.case,
                min_reviewers=args.min_reviewers,
                min_agreement=args.min_agreement,
                submissions_dir=args.submissions,
                round_id=args.round,
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "adjudicate":
            from .video_review_agreement import build_adjudication

            if args.apply:
                result = apply_adjudication(
                    args.dataset,
                    args.case,
                    min_reviewers=args.min_reviewers,
                    min_agreement=args.min_agreement,
                    submissions_dir=args.submissions,
                    round_id=args.round,
                    ledger=args.ledger,
                )
            else:
                result = build_adjudication(
                    args.dataset,
                    args.case,
                    min_reviewers=args.min_reviewers,
                    min_agreement=args.min_agreement,
                    submissions_dir=args.submissions,
                    round_id=args.round,
                )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "restore-media":
            from .video_review_export import restore_media

            result = restore_media(args.restored, args.source)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["complete"] else 1
        if args.command == "import-export":
            from .video_review_export import import_bundle

            result = import_bundle(args.input, args.output)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "verify-export":
            from .video_review_export import verify_bundle

            result = verify_bundle(args.input)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "export":
            from .video_review_export import build_bundle

            result = build_bundle(
                args.dataset,
                args.output,
                submissions_dir=args.submissions,
                ledger=args.ledger,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "report":
            from .video_review_report import build_report

            result = build_report(
                args.dataset,
                args.output,
                round_id=args.round,
                submissions_dir=args.submissions,
                ledger=args.ledger,
            )
            print(
                json.dumps(
                    {
                        "output": str(Path(args.output).resolve()),
                        "cases": len(result["cases"]),
                        "schema_version": result["schema_version"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "reliability":
            from .video_review_reliability import compute_reliability

            result = compute_reliability(
                args.dataset,
                args.case,
                round_id=args.round,
                submissions_dir=args.submissions,
                ledger=args.ledger,
                leave_one_out=args.leave_one_out,
                min_agreement=args.min_agreement,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        result = apply_review(
            args.dataset,
            args.case,
            args.command,
            args.reviewer,
            notes=args.notes,
            reviewed_at=args.reviewed_at,
            ledger=args.ledger,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (
        DatasetError,
        PacketError,
        ReviewError,
        OSError,
        TypeError,
        ValueError,
    ) as exc:
        print(f"标注审核无法运行：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
