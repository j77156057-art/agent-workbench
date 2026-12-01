"""Versioned event annotations and deterministic video-timeline evaluation."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from typing import Any

SCHEMA_VERSION = "video-events-v1"
MAX_ANNOTATION_EVENTS = 500
_NAME_RE = re.compile(r"[\W_]+", re.UNICODE)


class AnnotationError(ValueError):
    pass


def normalize_event_name(value: Any) -> str:
    name = (
        _NAME_RE.sub("_", str(value or "").strip().lower()).strip("_")[:120].strip("_")
    )
    if not name:
        raise AnnotationError("事件名不能为空。")
    return name


def _number(
    value: Any, label: str, *, minimum: float = 0.0, maximum: float | None = None
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AnnotationError(f"{label}必须是数字。")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise AnnotationError(f"{label}必须是可表示的有限数字。") from exc
    if not math.isfinite(number) or number < minimum:
        raise AnnotationError(f"{label}必须是有限且不小于 {minimum} 的数。")
    if maximum is not None and number > maximum:
        raise AnnotationError(f"{label}不能超过 {maximum}。")
    return number


def _content_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_review_summary(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AnnotationError("审核摘要必须是对象。")
    status = raw.get("status")
    kind = raw.get("annotation_kind")
    if status not in {"unreviewed", "approved", "rejected"}:
        raise AnnotationError("审核状态无效。")
    if kind not in {"human", "synthetic", "model_assisted", "unspecified"}:
        raise AnnotationError("审核摘要的 annotation_kind 无效。")
    reviewer_id = raw.get("reviewer_id", "")
    reviewed_at = raw.get("reviewed_at", "")
    reviewed_hash = raw.get("reviewed_content_sha256", "")
    content_hash = raw.get("content_sha256")
    notes = raw.get("review_notes", "")
    if not isinstance(reviewer_id, str) or len(reviewer_id.strip()) > 120:
        raise AnnotationError("reviewer_id 必须是不超过 120 字符的字符串。")
    if not isinstance(reviewed_at, str):
        raise AnnotationError("reviewed_at 必须是带时区的 ISO 时间字符串。")
    if reviewed_at:
        try:
            parsed = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise AnnotationError(
                "reviewed_at 必须是带时区的 ISO 时间字符串。"
            ) from exc
        if parsed.tzinfo is None:
            raise AnnotationError("reviewed_at 必须包含时区。")
    if not isinstance(reviewed_hash, str) or not isinstance(content_hash, str):
        raise AnnotationError("审核内容哈希必须是字符串。")
    reviewed_hash = reviewed_hash.strip().lower()
    content_hash = content_hash.strip().lower()
    if reviewed_hash and not re.fullmatch(r"[0-9a-f]{64}", reviewed_hash):
        raise AnnotationError("reviewed_content_sha256 必须是 64 位十六进制哈希。")
    if not re.fullmatch(r"[0-9a-f]{64}", content_hash):
        raise AnnotationError("content_sha256 必须是 64 位十六进制哈希。")
    if not isinstance(notes, str) or len(notes) > 1000:
        raise AnnotationError("review_notes 必须是不超过 1000 字符的字符串。")
    if status == "approved" and not (
        reviewer_id.strip() and reviewed_at and reviewed_hash
    ):
        raise AnnotationError(
            "approved 审核必须提供 reviewer_id、reviewed_at 和内容哈希。"
        )
    valid = raw.get("valid")
    gold = raw.get("gold_eligible")
    expected_valid = status == "approved" and reviewed_hash == content_hash
    expected_gold = expected_valid and kind in {"human", "model_assisted"}
    if not isinstance(valid, bool) or not isinstance(gold, bool):
        raise AnnotationError("审核 valid/gold_eligible 必须是布尔值。")
    if valid is not expected_valid or gold is not expected_gold:
        raise AnnotationError("审核状态与内容哈希不一致。")
    return {
        "status": status,
        "annotation_kind": kind,
        "reviewer_id": reviewer_id.strip(),
        "reviewed_at": reviewed_at,
        "reviewed_content_sha256": reviewed_hash,
        "review_notes": notes,
        "content_sha256": content_hash,
        "valid": valid,
        "gold_eligible": gold,
    }


def _review(raw: dict[str, Any], content_hash: str, kind: str) -> dict[str, Any]:
    nested = raw.get("review")
    fields = nested if isinstance(nested, dict) else raw
    status_raw = fields.get(
        "status" if isinstance(nested, dict) else "review_status", "unreviewed"
    )
    if not isinstance(status_raw, str):
        raise AnnotationError("review_status 必须是字符串。")
    status = status_raw.strip().lower()
    reviewed_hash = fields.get("reviewed_content_sha256", "")
    valid = (
        status == "approved"
        and isinstance(reviewed_hash, str)
        and reviewed_hash.strip().lower() == content_hash
    )
    return validate_review_summary(
        {
            "status": status,
            "annotation_kind": kind,
            "reviewer_id": fields.get("reviewer_id", ""),
            "reviewed_at": fields.get("reviewed_at", ""),
            "reviewed_content_sha256": reviewed_hash,
            "review_notes": fields.get("review_notes", ""),
            "content_sha256": content_hash,
            "valid": valid,
            "gold_eligible": valid and kind in {"human", "model_assisted"},
        }
    )


def validate_annotation(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AnnotationError("事件标注必须是 JSON 对象。")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise AnnotationError(f"事件标注版本必须是 {SCHEMA_VERSION}。")
    annotation_id = str(raw.get("id") or "").strip()
    if not annotation_id or len(annotation_id) > 120:
        raise AnnotationError("标注 id 必须是非空且不超过 120 字符。")
    title = str(raw.get("title") or "").strip()
    if not title or len(title) > 240:
        raise AnnotationError("标注 title 必须是非空且不超过 240 字符。")
    duration = _number(
        raw.get("duration_s"), "duration_s", minimum=0.001, maximum=86400.0
    )
    kind = str(raw.get("annotation_kind") or "unspecified").strip().lower()
    if kind not in {"human", "synthetic", "model_assisted", "unspecified"}:
        raise AnnotationError(
            "annotation_kind 仅支持 human/synthetic/model_assisted/unspecified。"
        )
    media_hash = str(raw.get("media_sha256") or "").strip().lower()
    if media_hash and not re.fullmatch(r"[0-9a-f]{64}", media_hash):
        raise AnnotationError("media_sha256 必须是 64 位十六进制哈希。")
    min_confidence = _number(
        raw.get("min_confidence", 0.0), "min_confidence", minimum=0.0, maximum=1.0
    )
    allow_extra = raw.get("allow_unannotated_events", False)
    if not isinstance(allow_extra, bool):
        raise AnnotationError("allow_unannotated_events 必须是布尔值。")

    rows = raw.get("events")
    if not isinstance(rows, list) or len(rows) > MAX_ANNOTATION_EVENTS:
        raise AnnotationError(f"events 必须是数组且不超过 {MAX_ANNOTATION_EVENTS} 项。")
    events = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise AnnotationError(f"events[{index}] 必须是对象。")
        name = normalize_event_name(row.get("name") or row.get("event"))
        stamp = _number(
            row.get("timestamp_s", row.get("timestamp")),
            f"events[{index}].timestamp_s",
            minimum=0.0,
        )
        if stamp >= duration:
            raise AnnotationError(f"events[{index}] 时间戳必须小于视频时长。")
        tolerance = _number(
            row.get("tolerance_s", 0.75),
            f"events[{index}].tolerance_s",
            minimum=0.001,
            maximum=duration,
        )
        required = row.get("required", True)
        if not isinstance(required, bool):
            raise AnnotationError(f"events[{index}].required 必须是布尔值。")
        event_confidence = _number(
            row.get("min_confidence", min_confidence),
            f"events[{index}].min_confidence",
            minimum=0.0,
            maximum=1.0,
        )
        if events and stamp <= events[-1]["timestamp_s"]:
            raise AnnotationError("事件标注时间戳必须严格递增。")
        events.append(
            {
                "name": name,
                "timestamp_s": stamp,
                "tolerance_s": tolerance,
                "required": required,
                "min_confidence": event_confidence,
            }
        )

    forbidden_raw = raw.get("forbidden_events", [])
    if not isinstance(forbidden_raw, list) or len(forbidden_raw) > 100:
        raise AnnotationError("forbidden_events 必须是数组且不超过 100 项。")
    forbidden = sorted({normalize_event_name(value) for value in forbidden_raw})
    spec = {
        "schema_version": SCHEMA_VERSION,
        "id": annotation_id,
        "title": title,
        "annotation_kind": kind,
        "media_sha256": media_hash,
        "duration_s": duration,
        "min_confidence": min_confidence,
        "allow_unannotated_events": allow_extra,
        "events": events,
        "forbidden_events": forbidden,
    }
    spec["review"] = _review(raw, _content_sha256(spec), kind)
    return spec


def load_annotation(text: str) -> dict[str, Any]:
    try:
        return validate_annotation(json.loads(str(text or "")))
    except json.JSONDecodeError as exc:
        raise AnnotationError(f"事件标注 JSON 无法解析：{exc}") from exc


def _observed_events(
    timeline: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = []
    invalid = []
    raw_events = timeline.get("events", [])
    if not isinstance(raw_events, list):
        return rows, [{"reason": "events_invalid"}]
    for index, raw in enumerate(raw_events):
        if not isinstance(raw, dict):
            invalid.append({"index": index, "reason": "event_invalid"})
            continue
        try:
            name = normalize_event_name(raw.get("event"))
        except AnnotationError:
            invalid.append({"index": index, "reason": "event_name_invalid"})
            continue
        stamp = raw.get("timestamp")
        confidence = raw.get("confidence")
        if (
            isinstance(stamp, bool)
            or not isinstance(stamp, (int, float))
            or isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
        ):
            invalid.append({"index": index, "reason": "numeric_field_invalid"})
            continue
        try:
            stamp_value = float(stamp)
            confidence_value = float(confidence)
        except (OverflowError, TypeError, ValueError):
            invalid.append({"index": index, "reason": "numeric_field_invalid"})
            continue
        if not math.isfinite(stamp_value) or stamp_value < 0:
            invalid.append({"index": index, "reason": "timestamp_invalid"})
            continue
        if not math.isfinite(confidence_value) or not 0 <= confidence_value <= 1:
            invalid.append({"index": index, "reason": "confidence_invalid"})
            continue
        rows.append(
            {
                "event": name,
                "timestamp": stamp_value,
                "confidence": confidence_value,
                "evidence": str(raw.get("evidence") or "")[:500],
            }
        )
    rows.sort(key=lambda row: row["timestamp"])
    return rows, invalid


def _match_events(
    expected: list[dict[str, Any]], observed: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], set[int]]:
    """Prioritize required matches, then optional matches, then shorter distance."""
    scores = [
        [(0, 0, 0.0) for _ in range(len(observed) + 1)]
        for _ in range(len(expected) + 1)
    ]
    choices = [
        ["skip_expected" for _ in range(len(observed) + 1)]
        for _ in range(len(expected) + 1)
    ]
    for i in range(1, len(expected) + 1):
        choices[i][0] = "skip_expected"
    for j in range(1, len(observed) + 1):
        choices[0][j] = "skip_observed"
    for i in range(1, len(expected) + 1):
        want = expected[i - 1]
        for j in range(1, len(observed) + 1):
            got = observed[j - 1]
            best = scores[i - 1][j]
            choice = "skip_expected"
            skipped = scores[i][j - 1]
            if skipped > best:
                best, choice = skipped, "skip_observed"
            distance = abs(got["timestamp"] - want["timestamp_s"])
            if (
                got["event"] == want["name"]
                and got["confidence"] >= want["min_confidence"]
                and distance <= want["tolerance_s"]
            ):
                previous = scores[i - 1][j - 1]
                required = 1 if want["required"] else 0
                optional = 0 if want["required"] else 1
                candidate = (
                    previous[0] + required,
                    previous[1] + optional,
                    previous[2] - distance,
                )
                if candidate > best:
                    best, choice = candidate, "match"
            scores[i][j] = best
            choices[i][j] = choice
    matches = []
    matched_ids = set()
    i, j = len(expected), len(observed)
    while i and j:
        choice = choices[i][j]
        if choice == "match":
            want, got = expected[i - 1], observed[j - 1]
            matched_ids.add(j - 1)
            matches.append(
                {
                    "expected_index": i - 1,
                    "observed_index": j - 1,
                    "expected": dict(want),
                    "observed": dict(got),
                    "distance_s": round(abs(got["timestamp"] - want["timestamp_s"]), 6),
                }
            )
            i -= 1
            j -= 1
        elif choice == "skip_expected":
            i -= 1
        else:
            j -= 1
    matches.reverse()
    return matches, matched_ids


def evaluate_timeline(
    timeline: dict[str, Any] | None, annotation: Any
) -> dict[str, Any]:
    spec = validate_annotation(annotation)
    if not isinstance(timeline, dict):
        return {
            "status": "inconclusive",
            "passed": False,
            "reason": "timeline_unavailable",
            "annotation_id": spec["id"],
            "annotation_kind": spec["annotation_kind"],
            "annotation_review": dict(spec["review"]),
            "gold_eligible": spec["review"]["gold_eligible"],
        }
    observed, invalid = _observed_events(timeline)
    matched, matched_ids = _match_events(spec["events"], observed)
    matched_expected_ids = {row["expected_index"] for row in matched}
    missed = [
        dict(row)
        for index, row in enumerate(spec["events"])
        if row["required"] and index not in matched_expected_ids
    ]
    optional_missed = [
        dict(row)
        for index, row in enumerate(spec["events"])
        if not row["required"] and index not in matched_expected_ids
    ]

    required_matched_ids = {
        row["observed_index"] for row in matched if row["expected"]["required"]
    }
    unexpected = [
        dict(row)
        for index, row in enumerate(observed)
        if index not in required_matched_ids
    ]
    unannotated = [
        dict(row) for index, row in enumerate(observed) if index not in matched_ids
    ]
    forbidden = [
        dict(row) for row in observed if row["event"] in spec["forbidden_events"]
    ]
    low_confidence = [
        dict(row) for row in observed if row["confidence"] < spec["min_confidence"]
    ]
    required_count = sum(1 for row in spec["events"] if row["required"])
    optional_count = len(spec["events"]) - required_count
    required_matched = sum(1 for row in matched if row["expected"]["required"])
    optional_matched = len(matched) - required_matched
    true_positives = required_matched
    false_positives = len(unexpected)
    false_negatives = len(missed)
    precision = (
        true_positives / (true_positives + false_positives)
        if true_positives + false_positives
        else 1.0
    )
    recall = (
        true_positives / (true_positives + false_negatives)
        if true_positives + false_negatives
        else 1.0
    )
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    checks = {
        "timeline_passed": bool(timeline.get("passed"))
        and timeline.get("status") == "passed",
        "required_events_matched": not missed,
        "no_unannotated_events": spec["allow_unannotated_events"] or not unannotated,
        "no_forbidden_events": not forbidden,
        "confidence_floor": not low_confidence,
        "observed_events_valid": not invalid,
    }
    if timeline.get("status") == "inconclusive":
        status = "inconclusive"
    else:
        status = "passed" if all(checks.values()) else "failed"
    return {
        "status": status,
        "passed": status == "passed",
        "annotation_id": spec["id"],
        "annotation_kind": spec["annotation_kind"],
        "annotation_review": dict(spec["review"]),
        "gold_eligible": spec["review"]["gold_eligible"],
        "checks": checks,
        "metrics": {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "true_positives": true_positives,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "optional_matched": optional_matched,
            "optional_missed": len(optional_missed),
        },
        "expected_required_count": required_count,
        "expected_optional_count": optional_count,
        "observed_count": len(observed),
        "matched": matched,
        "missed": missed,
        "optional_missed": optional_missed,
        "unexpected": unexpected,
        "unannotated": unannotated,
        "forbidden": forbidden,
        "low_confidence": low_confidence,
        "invalid_observed_events": invalid,
    }


def render_evaluation(evaluation: dict[str, Any]) -> str:
    metrics = evaluation.get("metrics") or {}
    status = evaluation.get("status")
    annotation_id = evaluation.get("annotation_id")
    precision = metrics.get("precision", 0)
    recall = metrics.get("recall", 0)
    f1 = metrics.get("f1", 0)
    lines = [
        f"【视频事件评估｜{status}｜标注 {annotation_id}】",
        f"精确率 {precision:.3f}｜召回率 {recall:.3f}｜F1 {f1:.3f}",
    ]
    for row in evaluation.get("missed") or []:
        name = row["name"]
        stamp = row["timestamp_s"]
        tolerance = row["tolerance_s"]
        lines.append(f"漏报：{name} @ {stamp:.3f}s ±{tolerance:.3f}s")
    for row in evaluation.get("unexpected") or []:
        lines.append(f"非必选预测：{row['event']} @ {row['timestamp']:.3f}s")
    for row in evaluation.get("unannotated") or []:
        lines.append(f"未标注误报：{row['event']} @ {row['timestamp']:.3f}s")
    for row in evaluation.get("forbidden") or []:
        lines.append(f"禁止事件：{row['event']} @ {row['timestamp']:.3f}s")
    return "\n".join(lines)


__all__ = [
    "AnnotationError",
    "SCHEMA_VERSION",
    "evaluate_timeline",
    "load_annotation",
    "normalize_event_name",
    "render_evaluation",
    "validate_annotation",
    "validate_review_summary",
]
