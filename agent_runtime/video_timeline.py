"""Deterministic timeline checks for timestamped video-frame observations."""
from __future__ import annotations

import json
import math
import re
from typing import Any


def normalize_observation(raw: Any, timestamp: float) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    state = str(raw.get("state") or "").strip()[:240]
    evidence = str(raw.get("evidence") or "").strip()[:500]
    event = raw.get("event")
    if event is not None:
        event = str(event).strip()[:160] or None
    confidence = raw.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
            or not math.isfinite(float(confidence)) or not 0 <= float(confidence) <= 1:
        return None
    if not state or not evidence:
        return None
    return {"timestamp": round(float(timestamp), 3), "state": state,
            "event": event, "confidence": round(float(confidence), 3),
            "evidence": evidence}


def parse_observation(text: str, timestamp: float) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", str(text or ""), re.DOTALL)
    if not match:
        return None
    try:
        return normalize_observation(json.loads(match.group(0)), timestamp)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def build_timeline(observations: list[Any], timestamps: list[float], *,
                   duration: float, max_gap_s: float = 5.0,
                   frame_errors: list[str | None] | None = None) -> dict[str, Any]:
    rows = []
    errors = []
    for index, stamp in enumerate(timestamps):
        raw = observations[index] if index < len(observations) else None
        row = normalize_observation(raw, stamp)
        if row is None:
            detail = None
            if frame_errors is not None and index < len(frame_errors):
                detail = frame_errors[index]
            entry = {"frame": index, "timestamp": round(float(stamp), 3),
                     "reason": "observation_missing_or_invalid"}
            if detail:
                # 透出真实失败原因（如「认证失败」「返回不可解析」），便于定位，
                # 而不是笼统的「无法判定」。原因已在调用侧脱敏/截断。
                entry["detail"] = detail
            errors.append(entry)
        else:
            rows.append(row)
    rows.sort(key=lambda row: row["timestamp"])
    input_ordered = all(float(timestamps[i]) < float(timestamps[i + 1])
                        for i in range(len(timestamps) - 1))
    events = []
    previous_event = None
    for row in rows:
        event = row.get("event")
        if event and event != previous_event:
            events.append({"timestamp": row["timestamp"], "event": event,
                           "evidence": row["evidence"], "confidence": row["confidence"]})
        previous_event = event
    start_ok = bool(rows) and rows[0]["timestamp"] <= 1.0
    end_ok = bool(rows) and rows[-1]["timestamp"] >= max(0.0, float(duration) - 1.0)
    gaps = [round(rows[i + 1]["timestamp"] - rows[i]["timestamp"], 3)
            for i in range(len(rows) - 1)]
    max_gap = max(gaps or [0.0])
    gap_ok = max_gap <= max_gap_s
    checks = {
        "all_frames_observed": len(rows) == len(timestamps),
        "timestamps_ordered": input_ordered,
        "start_covered": start_ok,
        "end_covered": end_ok,
        "max_gap_within_contract": gap_ok,
    }
    failed = any(not ok for name, ok in checks.items()
                 if name != "all_frames_observed")
    status = "failed" if failed else ("inconclusive" if errors else "passed")
    return {
        "status": status,
        "passed": status == "passed",
        "checks": checks,
        "observations": rows,
        "events": events,
        "event_count": len(events),
        "gaps_s": gaps,
        "max_gap_s": max_gap,
        "errors": errors,
    }


def evaluate_expectations(timeline: dict[str, Any], *, expected_count: int | None = None,
                          expected_order: list[str] | None = None) -> dict[str, Any]:
    checks = dict(timeline.get("checks") or {})
    if expected_count is not None:
        checks["expected_event_count"] = timeline.get("event_count") == expected_count
    if expected_order is not None:
        observed = [str(row.get("event") or "") for row in timeline.get("events") or []]
        checks["expected_event_order"] = observed == list(expected_order)
    failed = any(not ok for ok in checks.values())
    return {"passed": not failed and bool(timeline.get("passed")),
            "checks": checks, "event_count": timeline.get("event_count"),
            "events": timeline.get("events") or []}


def render_timeline(timeline: dict[str, Any]) -> str:
    lines = [f"【视频时间线｜{timeline.get('status')}｜事件 {timeline.get('event_count', 0)} 个】"]
    for row in timeline.get("observations") or []:
        event = f"｜事件={row['event']}" if row.get("event") else ""
        lines.append(f"{row['timestamp']:.3f}s｜{row['state']}{event}｜证据：{row['evidence']}")
    if timeline.get("errors"):
        lines.append("无法判定的帧：" + "、".join(
            f"{row['timestamp']:.3f}s" for row in timeline["errors"]))
        details = []
        for row in timeline["errors"]:
            detail = row.get("detail")
            if detail and detail not in details:
                details.append(detail)
        if details:
            lines.append("失败原因：" + "；".join(details))
    return "\n".join(lines)


__all__ = ["build_timeline", "evaluate_expectations", "normalize_observation",
           "parse_observation", "render_timeline"]
