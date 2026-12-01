"""Subtitle and transcript alignment for timestamped video keyframes."""

from __future__ import annotations

import json
import math
import re
from typing import Any

_TIME_RE = re.compile(
    r"(?P<h>\d{1,2}:)?(?P<m>\d{1,2}):(?P<s>\d{1,2})(?P<ms>[.,]\d{1,3})?"
)


def _seconds(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (OverflowError, TypeError, ValueError):
            return None
        if not math.isfinite(number) or number < 0:
            return None
        return number
    match = _TIME_RE.fullmatch(str(value or "").strip())
    if not match:
        return None
    hours = int((match.group("h") or "0:")[:-1])
    minutes = int(match.group("m"))
    seconds = int(match.group("s"))
    millis = int((match.group("ms") or ".0")[1:].ljust(3, "0"))
    return hours * 3600 + minutes * 60 + seconds + millis / 1000.0


def _cue(start: Any, end: Any, text: Any) -> dict[str, Any] | None:
    start_s, end_s = _seconds(start), _seconds(end)
    body = str(text or "").strip()
    if start_s is None or end_s is None or end_s <= start_s or not body:
        return None
    return {"start": round(start_s, 3), "end": round(end_s, 3), "text": body[:1000]}


def parse_srt(text: str) -> list[dict[str, Any]]:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if "-->" not in line:
                continue
            left, right = line.split("-->", 1)
            right = right.strip()
            if not right:
                continue
            right = right.split()[0]
            row = _cue(left, right, "\n".join(lines[index + 1 :]))
            if row:
                out.append(row)
            break
    return out


def parse_vtt(text: str) -> list[dict[str, Any]]:
    cleaned = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"^WEBVTT[^\n]*\n", "", cleaned, count=1)
    cleaned = re.sub(r"\n(NOTE|STYLE|REGION)\b[\s\S]*?(?=\n\s*\n|$)", "\n", cleaned)
    return parse_srt(cleaned)


def parse_json(text: str) -> list[dict[str, Any]]:
    value = json.loads(str(text or ""))
    if isinstance(value, dict):
        value = value.get("segments") or value.get("cues") or value.get("items") or []
    if not isinstance(value, list):
        raise TypeError("转写 JSON 必须是数组或含 segments/cues 的对象")
    out = []
    for row in value:
        if not isinstance(row, dict):
            continue
        item = _cue(
            row.get("start", row.get("start_time")),
            row.get("end", row.get("end_time")),
            row.get("text", row.get("content", row.get("caption"))),
        )
        if item:
            out.append(item)
    return out


def parse_cues(text: str, format: str = "") -> list[dict[str, Any]]:
    kind = str(format or "").lower().lstrip(".")
    if not kind:
        stripped = str(text or "").lstrip()
        kind = (
            "json"
            if stripped.startswith(("{", "["))
            else ("vtt" if stripped.upper().startswith("WEBVTT") else "srt")
        )
    if kind == "srt":
        return parse_srt(text)
    if kind == "vtt":
        return parse_vtt(text)
    if kind in {"json", "transcript"}:
        return parse_json(text)
    raise ValueError(f"不支持的字幕格式：{kind}")


def align_cues(
    cues: list[dict[str, Any]], timestamps: list[float], *, window_s: float = 1.0
) -> dict[str, Any]:
    rows = sorted(
        (dict(row) for row in cues if isinstance(row, dict)),
        key=lambda row: float(row.get("start") or 0),
    )
    stamps = sorted(float(value) for value in timestamps)
    by_frame = []
    matched_ids: set[int] = set()
    distances = []
    for stamp in stamps:
        hits = []
        for index, row in enumerate(rows):
            if (
                float(row.get("start") or 0) - 0.25
                <= stamp
                <= float(row.get("end") or 0) + 0.25
            ):
                hits.append((index, row))
                matched_ids.add(index)
                distances.append(0.0)
        if not hits and rows:
            index, row = min(
                enumerate(rows),
                key=lambda pair: min(
                    abs(stamp - float(pair[1].get("start") or 0)),
                    abs(stamp - float(pair[1].get("end") or 0)),
                ),
            )
            distance = min(
                abs(stamp - float(row.get("start") or 0)),
                abs(stamp - float(row.get("end") or 0)),
            )
            if distance <= window_s:
                hits.append((index, row))
                matched_ids.add(index)
                distances.append(distance)
        by_frame.append(
            {"timestamp": round(stamp, 3), "cues": [dict(row) for _index, row in hits]}
        )
    orphans = [dict(row) for index, row in enumerate(rows) if index not in matched_ids]
    return {
        "available": bool(rows),
        "cue_count": len(rows),
        "frames": by_frame,
        "orphan_cues": orphans,
        "coverage": round(len(matched_ids) / len(rows), 4) if rows else 0.0,
        "max_distance_s": round(max(distances or [0.0]), 3),
    }


def annotate_timeline(
    timeline: dict[str, Any], alignment: dict[str, Any]
) -> dict[str, Any]:
    result = dict(timeline)
    cue_map = {row["timestamp"]: row["cues"] for row in alignment.get("frames") or []}
    observations = []
    for row in timeline.get("observations") or []:
        item = dict(row)
        cues = cue_map.get(item.get("timestamp")) or []
        item["subtitle"] = " ".join(str(cue.get("text") or "") for cue in cues)
        item["subtitle_cues"] = cues
        observations.append(item)
    result["observations"] = observations
    result["subtitle_alignment"] = alignment
    return result


__all__ = [
    "align_cues",
    "annotate_timeline",
    "parse_cues",
    "parse_json",
    "parse_srt",
    "parse_vtt",
]
