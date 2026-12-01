"""Repeatable batch benchmarks for timestamped video-event annotations."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import video_alignment, video_dataset_lint, video_event_history, video_events

DATASET_SCHEMA_VERSION = "video-event-dataset-v1"
RESULT_SCHEMA_VERSION = "video-event-benchmark-v1"
BASELINE_DIFF_SCHEMA_VERSION = "video-event-baseline-diff-v1"
MAX_CASES = 500
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ANNOTATION_BYTES = 1024 * 1024
MAX_SUBTITLE_BYTES = 1024 * 1024
MAX_BASELINE_BYTES = 50 * 1024 * 1024
MEDIA_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".gif"}
SUBTITLE_EXTENSIONS = {".srt", ".vtt", ".json"}
_HASH_RE = re.compile(r"[0-9a-f]{64}")


class DatasetError(ValueError):
    pass


class BaselineError(ValueError):
    pass


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _dataset_fingerprint(
    dataset_id: str, version: str, manifest_hash: str, cases: list[dict[str, Any]]
) -> str:
    payload = {
        "id": dataset_id,
        "version": version,
        "manifest_hash": manifest_hash,
        "cases": [
            {
                "id": row["id"],
                "media_sha256": row["media_sha256"],
                "annotation_sha256": row["annotation_hash"],
                "subtitle_sha256": row.get("subtitle_hash", ""),
                "source": (
                    {
                        "sha256": row["source"]["sha256"],
                        "start_s": row["source"]["start_s"],
                        "end_s": row["source"]["end_s"],
                    }
                    if row.get("source")
                    else None
                ),
            }
            for row in cases
        ],
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _safe_file(root: Path, relative: Any, label: str) -> Path:
    value = str(relative or "").strip()
    if not value:
        raise DatasetError(f"{label} 不能为空。")
    candidate = Path(value)
    if candidate.is_absolute():
        raise DatasetError(f"{label} 必须使用数据集内的相对路径。")
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root):
        raise DatasetError(f"{label} 越出数据集目录。")
    if not resolved.is_file():
        raise DatasetError(f"{label} 指向的文件不存在。")
    return resolved


def _source_interval(
    root: Path, raw: Any, label: str, duration: float
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise DatasetError(f"{label} 必须是对象。")
    media_path = _safe_file(root, raw.get("media"), f"{label}.media")
    if media_path.suffix.lower() not in MEDIA_EXTENSIONS:
        raise DatasetError(f"{label}.media 扩展名不受支持。")
    declared_hash = raw.get("sha256")
    if not isinstance(declared_hash, str):
        raise DatasetError(f"{label}.sha256 必须是 64 位十六进制哈希。")
    declared_hash = declared_hash.strip().lower()
    if not _HASH_RE.fullmatch(declared_hash):
        raise DatasetError(f"{label}.sha256 必须是 64 位十六进制哈希。")
    if declared_hash != sha256_file(media_path):
        raise DatasetError(f"{label}.sha256 与源媒体不一致。")
    start_raw, end_raw = raw.get("start_s"), raw.get("end_s")
    if (
        isinstance(start_raw, bool)
        or isinstance(end_raw, bool)
        or not isinstance(start_raw, (int, float))
        or not isinstance(end_raw, (int, float))
    ):
        raise DatasetError(f"{label} 起止时间必须是数字。")
    try:
        start = float(start_raw)
        end = float(end_raw)
    except (OverflowError, TypeError, ValueError) as exc:
        raise DatasetError(f"{label} 起止时间必须是数字。") from exc
    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
        raise DatasetError(f"{label} 起止时间无效。")
    if abs((end - start) - duration) > 0.1:
        raise DatasetError(f"{label} 源区间长度与标注时长不一致。")
    return {
        "media_path": media_path,
        "sha256": declared_hash,
        "start_s": start,
        "end_s": end,
    }


def _threshold(raw: Any, key: str, default: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DatasetError(f"thresholds.{key} 必须是数字。")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise DatasetError(f"thresholds.{key} 必须是有限数字。") from exc
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise DatasetError(f"thresholds.{key} 必须在 0 到 1 之间。")
    return number


def load_dataset(
    dataset_dir: str | Path, manifest_name: str = "dataset.json"
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    if not root.is_dir():
        raise DatasetError("数据集目录不存在。")
    manifest_path = _safe_file(root, manifest_name, "清单文件")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise DatasetError("数据集清单超过 1MB 上限。")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DatasetError(f"数据集清单无法读取或解析：{exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != DATASET_SCHEMA_VERSION:
        raise DatasetError(f"数据集版本必须是 {DATASET_SCHEMA_VERSION}。")
    dataset_id = str(raw.get("id") or "").strip()
    version = str(raw.get("version") or "").strip()
    if not dataset_id or len(dataset_id) > 120 or not version or len(version) > 40:
        raise DatasetError("数据集 id/version 必须是非空且在长度上限内。")
    rows = raw.get("cases")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_CASES:
        raise DatasetError(f"cases 必须是非空数组且不超过 {MAX_CASES} 项。")
    thresholds_raw = raw.get("thresholds", {})
    if not isinstance(thresholds_raw, dict):
        raise DatasetError("thresholds 必须是对象。")
    thresholds = {
        "min_precision": _threshold(thresholds_raw, "min_precision", 0.8),
        "min_recall": _threshold(thresholds_raw, "min_recall", 0.8),
        "min_f1": _threshold(thresholds_raw, "min_f1", 0.8),
    }
    max_inconclusive = thresholds_raw.get("max_inconclusive", 0)
    if (
        isinstance(max_inconclusive, bool)
        or not isinstance(max_inconclusive, int)
        or not 0 <= max_inconclusive <= len(rows)
    ):
        raise DatasetError("thresholds.max_inconclusive 必须是 0 到用例数之间的整数。")
    thresholds["max_inconclusive"] = max_inconclusive
    allow_source_overlap = raw.get("allow_source_overlap", True)
    if not isinstance(allow_source_overlap, bool):
        raise DatasetError("allow_source_overlap 必须是布尔值。")

    cases = []
    seen = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise DatasetError(f"cases[{index}] 必须是对象。")
        case_id = str(row.get("id") or "").strip()
        if not case_id or len(case_id) > 120 or case_id in seen:
            raise DatasetError(f"cases[{index}].id 缺失、过长或重复。")
        seen.add(case_id)
        media_path = _safe_file(root, row.get("media"), f"cases[{index}].media")
        annotation_path = _safe_file(
            root, row.get("annotation"), f"cases[{index}].annotation"
        )
        if media_path.suffix.lower() not in MEDIA_EXTENSIONS:
            raise DatasetError(f"cases[{index}].media 扩展名不受支持。")
        if annotation_path.suffix.lower() != ".json":
            raise DatasetError(f"cases[{index}].annotation 必须是 JSON。")
        if annotation_path.stat().st_size > MAX_ANNOTATION_BYTES:
            raise DatasetError(f"cases[{index}] 标注文件过大。")
        try:
            annotation = video_events.load_annotation(
                annotation_path.read_text(encoding="utf-8-sig")
            )
        except (OSError, UnicodeDecodeError, video_events.AnnotationError) as exc:
            raise DatasetError(f"cases[{index}] 标注无效：{exc}") from exc
        media_hash = sha256_file(media_path)
        declared_hash = str(row.get("media_sha256") or "").strip().lower()
        if not _HASH_RE.fullmatch(declared_hash):
            raise DatasetError(
                f"cases[{index}].media_sha256 必须是 64 位十六进制哈希。"
            )
        if declared_hash != media_hash:
            raise DatasetError(f"cases[{index}].media_sha256 与媒体文件不匹配。")
        annotation_hash = annotation.get("media_sha256")
        if annotation_hash and annotation_hash != media_hash:
            raise DatasetError(
                f"cases[{index}] 标注中的 media_sha256 与媒体文件不匹配。"
            )
        source = _source_interval(
            root,
            row.get("source"),
            f"cases[{index}].source",
            float(annotation["duration_s"]),
        )
        subtitle_path = None
        subtitle_hash = ""
        cues = []
        subtitle_value = row.get("subtitles")
        if subtitle_value not in (None, ""):
            subtitle_path = _safe_file(
                root, subtitle_value, f"cases[{index}].subtitles"
            )
            if subtitle_path.suffix.lower() not in SUBTITLE_EXTENSIONS:
                raise DatasetError(f"cases[{index}].subtitles 仅支持 SRT/VTT/JSON。")
            if subtitle_path.stat().st_size > MAX_SUBTITLE_BYTES:
                raise DatasetError(f"cases[{index}].subtitles 文件超过 1MB 上限。")
            try:
                cues = video_alignment.parse_cues(
                    subtitle_path.read_text(encoding="utf-8-sig"),
                    subtitle_path.suffix.lower(),
                )
            except (
                OSError,
                UnicodeDecodeError,
                TypeError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                raise DatasetError(f"cases[{index}] 字幕无法解析：{exc}") from exc
            if not cues:
                raise DatasetError(f"cases[{index}].subtitles 没有有效时间轴条目。")
            subtitle_hash = sha256_file(subtitle_path)
        cases.append(
            {
                "id": case_id,
                "media_path": media_path,
                "annotation_path": annotation_path,
                "annotation": annotation,
                "media_sha256": media_hash,
                "annotation_hash": sha256_file(annotation_path),
                "subtitle_path": subtitle_path,
                "subtitle_hash": subtitle_hash,
                "cues": cues,
                "source": source,
            }
        )
    if not allow_source_overlap:
        intervals_by_hash: dict[str, list[dict[str, Any]]] = {}
        for case in cases:
            source = case.get("source")
            if source:
                intervals_by_hash.setdefault(source["sha256"], []).append(source)
        for intervals in intervals_by_hash.values():
            intervals.sort(key=lambda row: row["start_s"])
            for previous, current in zip(intervals, intervals[1:]):
                if current["start_s"] < previous["end_s"]:
                    raise DatasetError("数据集禁止源媒体区间重叠。")
    return {
        "schema_version": DATASET_SCHEMA_VERSION,
        "id": dataset_id,
        "version": version,
        "root": root,
        "manifest_path": manifest_path,
        "manifest_hash": sha256_file(manifest_path),
        "dataset_hash": _dataset_fingerprint(
            dataset_id, version, sha256_file(manifest_path), cases
        ),
        "thresholds": thresholds,
        "cases": cases,
    }


def _reviews_quality(
    reviews: list[dict[str, Any]], dataset_cases: int | None = None
) -> dict[str, Any]:
    evaluated = len(reviews)
    total = evaluated if dataset_cases is None else dataset_cases
    all_evaluated = evaluated == total
    gold_cases = sum(1 for review in reviews if review["gold_eligible"])
    assisted = sum(
        1 for review in reviews if review["annotation_kind"] == "model_assisted"
    )
    reviewed = sum(1 for review in reviews if review["status"] == "approved")
    return {
        "gold_eligible": bool(evaluated) and all_evaluated and gold_cases == evaluated,
        "gold_eligible_cases": gold_cases,
        "model_assisted_cases": assisted,
        "reviewed_cases": reviewed,
        "evaluated_cases": evaluated,
        "dataset_cases": total,
        "all_cases_evaluated": all_evaluated,
    }


def _annotation_quality(dataset: dict[str, Any]) -> dict[str, Any]:
    return _reviews_quality([case["annotation"]["review"] for case in dataset["cases"]])


def require_gold_dataset(dataset: dict[str, Any]) -> dict[str, Any]:
    quality = _annotation_quality(dataset)
    if not quality["gold_eligible"]:
        raise BaselineError(
            "金标准基线要求全部用例通过人工审核且审核内容哈希仍然有效。"
        )
    return quality


def default_analyzer(
    media_path: str | Path, annotation: dict[str, Any], *, subtitles=None
) -> dict[str, Any]:
    import asset_gen
    from config import CHAT_VIDEO_MAX_FRAMES

    from .vision import analyze_video_keyframes

    frames, info = asset_gen.extract_keyframes(
        str(media_path), max_frames=CHAT_VIDEO_MAX_FRAMES, probe_fps=2.0
    )
    encoded = []
    for frame in frames:
        buffer = io.BytesIO()
        frame.save(buffer, format="JPEG", quality=82, optimize=True)
        encoded.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
    _images, _context, audit = analyze_video_keyframes(
        encoded,
        info.get("timestamps") or [],
        duration=info.get("duration") or 0.0,
        subtitles=list(subtitles or []),
    )
    timeline = (
        audit.get("timeline") if audit.get("mode") == "harness_video_timeline" else None
    )
    return video_events.evaluate_timeline(timeline, annotation)


def _metric(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} 必须是数字。")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"{label} 必须是有限数字。") from exc
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise ValueError(f"{label} 必须在 0 到 1 之间。")
    return number


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} 必须是非负整数。")
    return value


def _derived_metrics(
    true_positives: int, false_positives: int, false_negatives: int
) -> dict[str, float]:
    precision = _ratio(true_positives, true_positives + false_positives)
    recall = _ratio(true_positives, true_positives + false_negatives)
    f1 = (
        _ratio(2 * precision * recall, precision + recall)
        if precision + recall
        else 0.0
    )
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def _normalize_evaluation(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("评估结果必须是对象。")
    try:
        raw = json.loads(json.dumps(raw, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("评估结果不是 JSON 安全数据。") from exc
    status = raw.get("status")
    if status not in {"passed", "failed", "inconclusive"}:
        raise ValueError("评估状态无效。")
    passed = raw.get("passed")
    if not isinstance(passed, bool) or passed != (status == "passed"):
        raise ValueError("评估 passed 与状态不一致。")
    metrics = raw.get("metrics")
    if status == "inconclusive" and metrics in (None, {}):
        result = dict(raw)
        result["metrics"] = {}
        return result
    if not isinstance(metrics, dict):
        raise ValueError("评估 metrics 必须是对象。")
    true_positives = _count(metrics.get("true_positives"), "true_positives")
    false_positives = _count(metrics.get("false_positives"), "false_positives")
    false_negatives = _count(metrics.get("false_negatives"), "false_negatives")
    expected = _derived_metrics(true_positives, false_positives, false_negatives)
    for key, value in expected.items():
        if abs(_metric(metrics.get(key), key) - value) > 0.0001:
            raise ValueError(f"{key} 与 TP/FP/FN 计数不一致。")
    normalized_metrics = {
        **expected,
        "true_positives": true_positives,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
    }
    result = dict(raw)
    result["metrics"] = normalized_metrics
    return result


def run_case(
    case: dict[str, Any], analyzer: Callable[..., dict[str, Any]]
) -> dict[str, Any]:
    started = time.monotonic()
    subtitles = case.get("cues") or []
    kwargs = {"subtitles": subtitles} if subtitles else {}
    try:
        evaluation = _normalize_evaluation(
            analyzer(case["media_path"], case["annotation"], **kwargs)
        )
        status = evaluation["status"]
        return {
            "case_id": case["id"],
            "annotation_review": dict(case["annotation"]["review"]),
            "status": status,
            "passed": status == "passed",
            "media_sha256": case["media_sha256"],
            "subtitle_sha256": case.get("subtitle_hash", ""),
            "subtitle_cue_count": len(subtitles),
            "metrics": evaluation["metrics"],
            "evaluation": evaluation,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
    except Exception as exc:  # noqa: BLE001 - 单用例失败必须留痕且继续批量评估
        return {
            "case_id": case["id"],
            "annotation_review": dict(case["annotation"]["review"]),
            "status": "inconclusive",
            "passed": False,
            "media_sha256": case["media_sha256"],
            "subtitle_sha256": case.get("subtitle_hash", ""),
            "subtitle_cue_count": len(subtitles),
            "metrics": {},
            "reason": "analyzer_failed",
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 1.0


def run_dataset(
    dataset: dict[str, Any],
    analyzer: Callable[..., dict[str, Any]] = default_analyzer,
    *,
    fail_fast: bool = False,
) -> dict[str, Any]:
    results = []
    for case in dataset["cases"]:
        result = run_case(case, analyzer)
        results.append(result)
        if fail_fast and result["status"] == "failed":
            break
    conclusive = [row for row in results if row["status"] != "inconclusive"]
    true_positives = sum(row["metrics"]["true_positives"] for row in conclusive)
    false_positives = sum(row["metrics"]["false_positives"] for row in conclusive)
    false_negatives = sum(row["metrics"]["false_negatives"] for row in conclusive)
    if conclusive:
        derived = _derived_metrics(true_positives, false_positives, false_negatives)
        precision, recall, f1 = derived["precision"], derived["recall"], derived["f1"]
        macro = {
            key: round(
                sum(row["metrics"][key] for row in conclusive) / len(conclusive), 4
            )
            for key in ("precision", "recall", "f1")
        }
    else:
        precision = recall = f1 = None
        macro = {key: None for key in ("precision", "recall", "f1")}
    counts = {
        status: sum(1 for row in results if row["status"] == status)
        for status in ("passed", "failed", "inconclusive")
    }
    thresholds = dataset["thresholds"]
    checks = {
        "min_precision": precision is not None
        and precision >= thresholds["min_precision"],
        "min_recall": recall is not None and recall >= thresholds["min_recall"],
        "min_f1": f1 is not None and f1 >= thresholds["min_f1"],
        "max_inconclusive": counts["inconclusive"] <= thresholds["max_inconclusive"],
        "all_cases_executed": len(results) == len(dataset["cases"]),
    }
    metric_checks_ok = all(
        checks[key] for key in ("min_precision", "min_recall", "min_f1")
    )
    if counts["failed"] or (conclusive and not metric_checks_ok):
        status = "failed"
    elif (
        not conclusive
        or counts["inconclusive"] > thresholds["max_inconclusive"]
        or not checks["all_cases_executed"]
    ):
        status = "inconclusive"
    else:
        status = "passed"
    return {
        "schema_version": RESULT_SCHEMA_VERSION,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "annotation_quality": _reviews_quality(
            [row["annotation_review"] for row in results], len(dataset["cases"])
        ),
        "status": status,
        "passed": status == "passed",
        "thresholds": dict(thresholds),
        "checks": checks,
        "counts": counts,
        "metrics": {
            "micro": {
                "precision": precision,
                "recall": recall,
                "f1": f1,
                "true_positives": true_positives,
                "false_positives": false_positives,
                "false_negatives": false_negatives,
            },
            "macro": macro,
        },
        "cases": results,
    }


def _validate_annotation_quality(
    raw: Any, rows: list[dict[str, Any]], *, all_cases_executed: bool
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BaselineError("annotation_quality 必须是对象。")
    dataset_cases = raw.get("dataset_cases")
    if (
        isinstance(dataset_cases, bool)
        or not isinstance(dataset_cases, int)
        or not len(rows) <= dataset_cases <= MAX_CASES
    ):
        raise BaselineError("annotation_quality.dataset_cases 无效。")
    try:
        reviews = [
            video_events.validate_review_summary(row.get("annotation_review"))
            for row in rows
        ]
    except video_events.AnnotationError as exc:
        raise BaselineError(f"annotation_quality 审核摘要无效：{exc}") from exc
    expected = _reviews_quality(reviews, dataset_cases)
    if expected["all_cases_evaluated"] is not all_cases_executed:
        raise BaselineError("annotation_quality 评估范围与 all_cases_executed 不一致。")
    if raw != expected:
        raise BaselineError("annotation_quality 与用例审核状态不一致。")
    return expected


def _validate_gold_result(raw: dict[str, Any], dataset: dict[str, Any]) -> None:
    quality = _validate_annotation_quality(
        raw.get("annotation_quality"), raw["cases"], all_cases_executed=True
    )
    if quality["gold_eligible"] is not True:
        raise BaselineError("金标准基线要求全部用例通过有效人工审核。")
    expected_identity = {
        "dataset_id": dataset.get("id"),
        "dataset_version": dataset.get("version"),
        "dataset_hash": dataset.get("dataset_hash"),
    }
    for key, value in expected_identity.items():
        if raw.get(key) != value:
            raise BaselineError(f"金标准基线与当前数据集的 {key} 不一致。")
    if quality != _annotation_quality(dataset):
        raise BaselineError("金标准基线标注质量与当前数据集不一致。")
    cases = {case["id"]: case for case in dataset["cases"]}
    if len(cases) != len(raw["cases"]):
        raise BaselineError("金标准基线与当前数据集用例集合不一致。")
    for index, row in enumerate(raw["cases"]):
        case = cases.get(row.get("case_id"))
        if case is None:
            raise BaselineError(f"金标准基线 cases[{index}] 不属于当前数据集。")
        if row.get("media_sha256") != case["media_sha256"]:
            raise BaselineError(f"金标准基线 cases[{index}] 媒体哈希不一致。")
        if row.get("annotation_review") != case["annotation"]["review"]:
            raise BaselineError(f"金标准基线 cases[{index}] 审核摘要与当前标注不一致。")


def _validate_baseline_result(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("schema_version") != RESULT_SCHEMA_VERSION:
        raise BaselineError(f"基线版本必须是 {RESULT_SCHEMA_VERSION}。")
    if raw.get("status") != "passed" or raw.get("passed") is not True:
        raise BaselineError("基线必须来自通过的基准结果。")
    for key in ("dataset_id", "dataset_version", "dataset_hash"):
        if not str(raw.get(key) or "").strip():
            raise BaselineError(f"基线缺少 {key}。")
    if not _HASH_RE.fullmatch(str(raw.get("dataset_hash") or "").lower()):
        raise BaselineError("基线 dataset_hash 必须是 64 位十六进制哈希。")
    checks = raw.get("checks")
    required_checks = {
        "min_precision",
        "min_recall",
        "min_f1",
        "max_inconclusive",
        "all_cases_executed",
    }
    if (
        not isinstance(checks, dict)
        or not required_checks.issubset(checks)
        or any(value is not True for value in checks.values())
    ):
        raise BaselineError("基线 checks 必须包含完整门禁且全部通过。")
    rows = raw.get("cases")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_CASES:
        raise BaselineError("基线 cases 必须是非空数组且不超过 500 项。")
    counts = {status: 0 for status in ("passed", "failed", "inconclusive")}
    seen = set()
    conclusive = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BaselineError(f"基线 cases[{index}] 必须是对象。")
        case_id = str(row.get("case_id") or "").strip()
        status = row.get("status")
        if not case_id or case_id in seen or status not in counts:
            raise BaselineError(f"基线 cases[{index}] 标识或状态无效。")
        seen.add(case_id)
        if row.get("passed") is not (status == "passed"):
            raise BaselineError(f"基线 cases[{index}] passed 与状态不一致。")
        counts[status] += 1
        normalized = _normalize_evaluation(
            {
                "status": status,
                "passed": row.get("passed"),
                "metrics": row.get("metrics"),
            }
        )
        if status != "inconclusive":
            conclusive.append(normalized["metrics"])
    if counts["failed"] or counts["passed"] < 1 or sum(counts.values()) != len(rows):
        raise BaselineError("基线用例计数与状态不一致。")
    if raw.get("counts") != counts:
        raise BaselineError("基线汇总计数与用例不一致。")
    thresholds = raw.get("thresholds")
    if not isinstance(thresholds, dict):
        raise BaselineError("基线 thresholds 必须是对象。")
    max_inconclusive = thresholds.get("max_inconclusive")
    if (
        isinstance(max_inconclusive, bool)
        or not isinstance(max_inconclusive, int)
        or not 0 <= max_inconclusive <= len(rows)
        or counts["inconclusive"] > max_inconclusive
    ):
        raise BaselineError("基线无法确认用例数超过阈值。")
    true_positives = sum(row["true_positives"] for row in conclusive)
    false_positives = sum(row["false_positives"] for row in conclusive)
    false_negatives = sum(row["false_negatives"] for row in conclusive)
    expected_micro = {
        **_derived_metrics(true_positives, false_positives, false_negatives),
        "true_positives": true_positives,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
    }
    expected_macro = {
        key: round(sum(row[key] for row in conclusive) / len(conclusive), 4)
        for key in ("precision", "recall", "f1")
    }
    for key in ("precision", "recall", "f1"):
        try:
            threshold = _metric(thresholds.get(f"min_{key}"), f"thresholds.min_{key}")
        except ValueError as exc:
            raise BaselineError(str(exc)) from exc
        if threshold is None or not 0 <= threshold <= 1:
            raise BaselineError(f"基线 thresholds.min_{key} 必须在 0 到 1 之间。")
        if expected_micro[key] < threshold:
            raise BaselineError(f"基线微平均 {key} 未达到阈值。")
    metrics = raw.get("metrics")
    if not isinstance(metrics, dict):
        raise BaselineError("基线 metrics 必须是对象。")
    for scope, expected in (("micro", expected_micro), ("macro", expected_macro)):
        actual = metrics.get(scope)
        if not isinstance(actual, dict):
            raise BaselineError(f"基线 metrics.{scope} 必须是对象。")
        for key, value in expected.items():
            if key in {"true_positives", "false_positives", "false_negatives"}:
                if actual.get(key) != value:
                    raise BaselineError(f"基线 metrics.{scope}.{key} 与用例不一致。")
            elif abs(_metric(actual.get(key), key) - value) > 0.0001:
                raise BaselineError(f"基线 metrics.{scope}.{key} 与用例不一致。")
    quality = raw.get("annotation_quality")
    if (
        isinstance(quality, dict)
        and "dataset_cases" not in quality
        and "total_cases" in quality
    ):
        try:
            reviews = [
                video_events.validate_review_summary(row.get("annotation_review"))
                for row in rows
            ]
        except video_events.AnnotationError as exc:
            raise BaselineError(f"旧基线审核摘要无效：{exc}") from exc
        migrated = _reviews_quality(reviews, len(rows))
        for key in ("gold_eligible_cases", "model_assisted_cases", "total_cases"):
            if type(quality.get(key)) is not int:
                raise BaselineError(f"旧基线 annotation_quality.{key} 必须是整数。")
        for key in (
            "gold_eligible",
            "gold_eligible_cases",
            "model_assisted_cases",
            "total_cases",
        ):
            if quality.get(key) != migrated.get(
                "evaluated_cases" if key == "total_cases" else key
            ):
                raise BaselineError(f"旧基线 annotation_quality.{key} 与用例不一致。")
        raw = dict(raw)
        raw["annotation_quality"] = migrated
        quality = migrated
    if quality is not None:
        _validate_annotation_quality(quality, rows, all_cases_executed=True)
    return raw


def load_baseline(
    path: str | Path,
    *,
    require_gold: bool = False,
    dataset: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if require_gold and dataset is None:
        raise BaselineError(
            "加载金标准基线必须同时提供当前数据集以绑定标注与审核摘要。"
        )
    target = Path(path)
    if not target.is_file():
        raise BaselineError("基线文件不存在。")
    if target.stat().st_size > MAX_BASELINE_BYTES:
        raise BaselineError("基线文件超过 50MB 上限。")
    try:
        baseline = _validate_baseline_result(
            json.loads(target.read_text(encoding="utf-8-sig"))
        )
        if require_gold:
            _validate_gold_result(baseline, dataset)
        return baseline
    except BaselineError:
        raise
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        OverflowError,
    ) as exc:
        raise BaselineError(f"基线文件无法读取或校验：{exc}") from exc


def compare_baseline(
    result: dict[str, Any], baseline: dict[str, Any], *, max_regression: float = 0.02
) -> dict[str, Any]:
    if isinstance(max_regression, bool) or not isinstance(max_regression, (int, float)):
        raise BaselineError("max_regression 必须是数字。")
    try:
        tolerance = float(max_regression)
    except (OverflowError, TypeError, ValueError) as exc:
        raise BaselineError("max_regression 必须是有限数字。") from exc
    if not math.isfinite(tolerance) or not 0 <= tolerance <= 1:
        raise BaselineError("max_regression 必须在 0 到 1 之间。")
    for key in ("dataset_id", "dataset_version", "dataset_hash"):
        if result.get(key) != baseline.get(key):
            raise BaselineError(f"基线与当前数据集的 {key} 不一致。")
    checks = {}
    deltas = {}
    for scope in ("micro", "macro"):
        current_rows = (result.get("metrics") or {}).get(scope) or {}
        baseline_rows = (baseline.get("metrics") or {}).get(scope) or {}
        for key in ("precision", "recall", "f1"):
            name = f"{scope}_{key}"
            base_value = _metric(baseline_rows.get(key), name)
            current_value = current_rows.get(key)
            if current_value is None:
                checks[name] = False
                deltas[name] = None
                continue
            current_value = _metric(current_value, name)
            raw_delta = current_value - base_value
            deltas[name] = round(raw_delta, 4)
            checks[name] = raw_delta + 1e-12 >= -tolerance
    return {
        "schema_version": BASELINE_DIFF_SCHEMA_VERSION,
        "passed": all(checks.values()),
        "max_regression": tolerance,
        "checks": checks,
        "deltas": deltas,
    }


def apply_baseline(
    result: dict[str, Any], baseline: dict[str, Any], *, max_regression: float = 0.02
) -> dict[str, Any]:
    difference = compare_baseline(result, baseline, max_regression=max_regression)
    updated = dict(result)
    updated["baseline_diff"] = difference
    if not difference["passed"]:
        updated["status"] = "failed"
        updated["passed"] = False
    return updated


def render_report(result: dict[str, Any]) -> str:
    micro = result["metrics"]["micro"]
    macro = result["metrics"]["macro"]
    counts = result["counts"]
    passed_count = counts.get("passed", 0)
    failed_count = counts.get("failed", 0)
    inconclusive_count = counts.get("inconclusive", 0)
    lines = [
        f"【视频事件基准｜{result['status']}｜{result['dataset_id']}@{result['dataset_version']}】",
        f"用例：通过 {passed_count}｜失败 {failed_count}｜"
        f"无法确认 {inconclusive_count}",
        f"微平均：精确率 {(micro.get('precision') or 0):.4f}｜"
        f"召回率 {(micro.get('recall') or 0):.4f}｜F1 {(micro.get('f1') or 0):.4f}",
        f"宏平均：精确率 {(macro.get('precision') or 0):.4f}｜"
        f"召回率 {(macro.get('recall') or 0):.4f}｜F1 {(macro.get('f1') or 0):.4f}",
    ]
    quality = result.get("annotation_quality")
    if isinstance(quality, dict):
        lines.append(
            f"金标准：{quality.get('gold_eligible_cases', 0)}/"
            f"{quality.get('evaluated_cases', 0)}｜"
            f"已评估 {quality.get('evaluated_cases', 0)}/"
            f"{quality.get('dataset_cases', 0)}｜"
            f"模型辅助 {quality.get('model_assisted_cases', 0)}"
        )
    baseline_diff = result.get("baseline_diff")
    if isinstance(baseline_diff, dict):
        lines.append(
            f"基线回归：{'通过' if baseline_diff.get('passed') else '未通过'}"
            f"（最大允许下降 {baseline_diff.get('max_regression', 0):.4f}）"
        )
    for row in result["cases"]:
        if row["status"] != "passed":
            reason = (
                row.get("reason")
                or row.get("evaluation", {}).get("reason")
                or "阈值或事件不匹配"
            )
            lines.append(f"{row['case_id']}｜{row['status']}｜{reason}")
    return "\n".join(lines)


def _write_json(path: str | Path, payload: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(temporary, target)
    except (OSError, TypeError, ValueError):
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _same_file(left: str, right: str) -> bool:
    if Path(left).resolve() == Path(right).resolve():
        return True
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="运行 video-event-dataset-v1 批量事件基准。"
    )
    parser.add_argument(
        "--dataset", required=True, help="数据集目录，包含 dataset.json。"
    )
    parser.add_argument("--output", help="可选的结果 JSON 输出路径。")
    parser.add_argument(
        "--lint-only",
        action="store_true",
        help="只质检数据集标注与字幕，不运行视觉模型。",
    )
    parser.add_argument(
        "--history", help="可选的 JSONL 历史文件，追加本次摘要并显示趋势。"
    )
    parser.add_argument(
        "--trend-limit", type=int, default=5, help="显示最近历史条数，默认 5。"
    )
    parser.add_argument("--baseline", help="可选的通过基线 JSON 路径。")
    parser.add_argument("--gold-baseline", help="可选的人工审核金标准基线 JSON 路径。")
    parser.add_argument("--save-baseline", help="仅在当前基准通过时保存基线 JSON。")
    parser.add_argument(
        "--save-gold-baseline",
        help="仅在全部用例通过有效人工审核且基准通过时保存金标准基线。",
    )
    parser.add_argument(
        "--max-regression",
        type=float,
        default=0.02,
        help="允许的最大指标下降，默认 0.02。",
    )
    parser.add_argument("--fail-fast", action="store_true", help="首个失败用例后停止。")
    args = parser.parse_args(argv)
    try:
        file_args = [
            (label, value)
            for label, value in (
                ("--output", args.output),
                ("--history", args.history),
                ("--baseline", args.baseline),
                ("--gold-baseline", args.gold_baseline),
                ("--save-baseline", args.save_baseline),
                ("--save-gold-baseline", args.save_gold_baseline),
            )
            if value
        ]
        for index, (left_label, left) in enumerate(file_args):
            for right_label, right in file_args[index + 1 :]:
                if _same_file(left, right):
                    raise BaselineError(
                        f"{left_label} 与 {right_label} 不能指向同一文件。"
                    )
        dataset = load_dataset(args.dataset)
        quality = (
            require_gold_dataset(dataset)
            if args.gold_baseline or args.save_gold_baseline
            else _annotation_quality(dataset)
        )
        protected = {dataset["manifest_path"].resolve()}
        protected.update(case["media_path"].resolve() for case in dataset["cases"])
        protected.update(case["annotation_path"].resolve() for case in dataset["cases"])
        protected.update(
            case["source"]["media_path"].resolve()
            for case in dataset["cases"]
            if case.get("source")
        )
        protected.update(
            case["subtitle_path"].resolve()
            for case in dataset["cases"]
            if case.get("subtitle_path")
        )
        for label, value in file_args:
            if any(_same_file(value, str(path)) for path in protected):
                raise BaselineError(f"{label} 不能覆盖数据集清单、媒体或标注文件。")
        if args.lint_only:
            if (
                args.baseline
                or args.gold_baseline
                or args.history
                or args.save_baseline
                or args.save_gold_baseline
            ):
                raise BaselineError("--lint-only 不能与基线或历史参数同时使用。")
            report = video_dataset_lint.audit_dataset(dataset)
            if args.output:
                _write_json(args.output, report)
            print(video_dataset_lint.render_lint(report))
            return 0 if report["passed"] else 1
        result = run_dataset(dataset, fail_fast=args.fail_fast)
        if args.baseline:
            result = apply_baseline(
                result, load_baseline(args.baseline), max_regression=args.max_regression
            )
        if args.gold_baseline:
            result = apply_baseline(
                result,
                load_baseline(args.gold_baseline, require_gold=True, dataset=dataset),
                max_regression=args.max_regression,
            )
        if args.output:
            _write_json(args.output, result)
        if args.save_baseline:
            if not result["passed"]:
                raise BaselineError("只有通过基线和阈值门的结果才能保存为基线。")
            _write_json(args.save_baseline, result)
        if args.save_gold_baseline:
            if not result["passed"] or not quality["gold_eligible"]:
                raise BaselineError(
                    "只有全部用例通过有效人工审核且基准通过才能保存金标准基线。"
                )
            _validate_gold_result(result, dataset)
            _write_json(args.save_gold_baseline, result)
        trend_text = ""
        if args.history:
            video_event_history.append_history(args.history, result)
            loaded = video_event_history.load_history(
                args.history, dataset_id=dataset["id"], limit=None
            )
            trend_text = video_event_history.render_trend(
                loaded["entries"], display_limit=args.trend_limit
            )
            if loaded["invalid_lines"]:
                print(
                    f"历史文件有 {len(loaded['invalid_lines'])} 条损坏记录，已跳过。",
                    file=sys.stderr,
                )
    except (
        DatasetError,
        BaselineError,
        video_event_history.HistoryError,
        OSError,
        TypeError,
        ValueError,
    ) as exc:
        print(f"基准无法运行：{exc}", file=sys.stderr)
        return 2
    print(render_report(result))
    if trend_text:
        print(trend_text)
    return 0 if result["passed"] else 1


__all__ = [
    "BASELINE_DIFF_SCHEMA_VERSION",
    "BaselineError",
    "DATASET_SCHEMA_VERSION",
    "DatasetError",
    "apply_baseline",
    "compare_baseline",
    "default_analyzer",
    "load_baseline",
    "load_dataset",
    "main",
    "render_report",
    "run_case",
    "run_dataset",
    "sha256_file",
]


if __name__ == "__main__":
    raise SystemExit(main())
