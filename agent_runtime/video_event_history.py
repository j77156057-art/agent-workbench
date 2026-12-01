"""Append-only history and trend reporting for video-event benchmarks."""

from __future__ import annotations

import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from . import video_events

HISTORY_SCHEMA_VERSION = "video-event-history-v1"
RESULT_SCHEMA_VERSION = "video-event-benchmark-v1"
MAX_HISTORY_LINE_BYTES = 1024 * 1024
MAX_CASES = 500


class HistoryError(ValueError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise HistoryError(f"{label} 必须是非负整数。")
    return value


def _annotation_review(raw: Any, label: str) -> dict[str, Any]:
    try:
        return video_events.validate_review_summary(raw)
    except video_events.AnnotationError as exc:
        raise HistoryError(f"{label} 无效：{exc}") from exc


def _metric(value: Any, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HistoryError(f"{label} 必须是数字或 null。")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise HistoryError(f"{label} 必须是有限数字或 null。") from exc
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise HistoryError(f"{label} 必须在 0 到 1 之间。")
    return number


def _derived_metrics(tp: int, fp: int, fn: int) -> dict[str, float]:
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}


def _case_metrics(raw: Any, label: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise HistoryError(f"{label} 必须是对象。")
    tp = _count(raw.get("true_positives"), f"{label}.true_positives")
    fp = _count(raw.get("false_positives"), f"{label}.false_positives")
    fn = _count(raw.get("false_negatives"), f"{label}.false_negatives")
    expected = _derived_metrics(tp, fp, fn)
    values = {}
    for key, value in expected.items():
        actual = _metric(raw.get(key), f"{label}.{key}")
        if actual is None or abs(actual - value) > 0.0001:
            raise HistoryError(f"{label}.{key} 与 TP/FP/FN 不一致。")
        values[key] = actual
    return {
        **values,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
    }


def _check_metric_rows(
    raw: Any, expected: dict[str, Any], label: str
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise HistoryError(f"{label} 必须是对象。")
    normalized = {}
    for key, value in expected.items():
        actual = raw.get(key)
        if value is None:
            if actual is not None:
                raise HistoryError(f"{label}.{key} 应为 null。")
            normalized[key] = None
        elif key in {"true_positives", "false_positives", "false_negatives"}:
            if _count(actual, f"{label}.{key}") != value:
                raise HistoryError(f"{label}.{key} 与用例不一致。")
            normalized[key] = value
        else:
            number = _metric(actual, f"{label}.{key}")
            if number is None or abs(number - value) > 0.0001:
                raise HistoryError(f"{label}.{key} 与用例不一致。")
            normalized[key] = number
    return normalized


def summarize_result(result: Any) -> dict[str, Any]:
    if (
        not isinstance(result, dict)
        or result.get("schema_version") != RESULT_SCHEMA_VERSION
    ):
        raise HistoryError(f"基准结果版本必须是 {RESULT_SCHEMA_VERSION}。")
    try:
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HistoryError("基准结果不是 JSON 安全数据。") from exc
    for key in ("dataset_id", "dataset_version", "dataset_hash"):
        if not str(result.get(key) or "").strip():
            raise HistoryError(f"基准结果缺少 {key}。")
    status = result.get("status")
    if status not in {"passed", "failed", "inconclusive"}:
        raise HistoryError("基准结果状态无效。")
    if result.get("passed") is not (status == "passed"):
        raise HistoryError("基准结果 passed 与状态不一致。")
    checks = result.get("checks")
    if not isinstance(checks, dict) or not checks:
        raise HistoryError("基准结果 checks 必须是非空对象。")
    baseline_diff = result.get("baseline_diff")
    if baseline_diff is not None:
        if not isinstance(baseline_diff, dict) or not isinstance(
            baseline_diff.get("passed"), bool
        ):
            raise HistoryError("基准结果 baseline_diff 无效。")

    rows = result.get("cases")
    if not isinstance(rows, list) or not rows or len(rows) > MAX_CASES:
        raise HistoryError(f"基准结果 cases 必须是非空数组且不超过 {MAX_CASES} 项。")
    counts = {key: 0 for key in ("passed", "failed", "inconclusive")}
    seen = set()
    case_metrics = []
    reviews = []
    review_complete = True
    conclusive = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise HistoryError(f"基准结果 cases[{index}] 必须是对象。")
        case_id = str(row.get("case_id") or "").strip()
        case_status = row.get("status")
        if not case_id or case_id in seen or case_status not in counts:
            raise HistoryError(f"基准结果 cases[{index}] 标识或状态无效。")
        seen.add(case_id)
        if row.get("passed") is not (case_status == "passed"):
            raise HistoryError(f"基准结果 cases[{index}] passed 与状态不一致。")
        counts[case_status] += 1
        review_raw = row.get("annotation_review")
        review = (
            _annotation_review(review_raw, f"cases[{index}].annotation_review")
            if review_raw is not None
            else None
        )
        if review is None:
            review_complete = False
        else:
            reviews.append(review)
        if case_status == "inconclusive":
            case_metrics.append(
                {
                    "case_id": case_id,
                    "status": case_status,
                    "passed": False,
                    "metrics": {},
                    **({"annotation_review": review} if review else {}),
                }
            )
            continue
        metrics = _case_metrics(row.get("metrics"), f"cases[{index}].metrics")
        conclusive.append(metrics)
        case_metrics.append(
            {
                "case_id": case_id,
                "status": case_status,
                "passed": case_status == "passed",
                "metrics": metrics,
                **({"annotation_review": review} if review else {}),
            }
        )
    if result.get("counts") != counts:
        raise HistoryError("基准结果 counts 与用例不一致。")
    if status == "passed" and (counts["failed"] or not counts["passed"]):
        raise HistoryError("通过状态的用例计数不一致。")
    if status == "failed" and not (
        counts["failed"]
        or any(value is not True for value in checks.values())
        or (baseline_diff is not None and not baseline_diff["passed"])
    ):
        raise HistoryError("失败状态缺少失败用例或失败门禁。")
    if status == "inconclusive" and not counts["inconclusive"]:
        raise HistoryError("无法确认状态缺少无法确认用例计数。")
    if status == "passed" and (
        any(value is not True for value in checks.values())
        or (baseline_diff is not None and not baseline_diff["passed"])
    ):
        raise HistoryError("通过状态与门禁结果不一致。")

    tp = sum(row["true_positives"] for row in conclusive)
    fp = sum(row["false_positives"] for row in conclusive)
    fn = sum(row["false_negatives"] for row in conclusive)
    if conclusive:
        micro_values = _derived_metrics(tp, fp, fn)
        macro_values = {
            key: sum(row[key] for row in conclusive) / len(conclusive)
            for key in ("precision", "recall", "f1")
        }
    else:
        micro_values = {"precision": None, "recall": None, "f1": None}
        macro_values = {"precision": None, "recall": None, "f1": None}
    expected_micro = {
        **micro_values,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
    }
    metrics = result.get("metrics")
    if not isinstance(metrics, dict):
        raise HistoryError("基准结果 metrics 必须是对象。")
    normalized_metrics = {
        "micro": _check_metric_rows(
            metrics.get("micro"), expected_micro, "metrics.micro"
        ),
        "macro": _check_metric_rows(
            metrics.get("macro"), macro_values, "metrics.macro"
        ),
    }
    thresholds = result.get("thresholds")
    if not isinstance(thresholds, dict):
        raise HistoryError("基准结果 thresholds 必须是对象。")
    normalized_thresholds = {}
    for key in ("min_precision", "min_recall", "min_f1"):
        value = _metric(thresholds.get(key), f"thresholds.{key}")
        if value is None:
            raise HistoryError(f"thresholds.{key} 不能为 null。")
        normalized_thresholds[key] = value
    max_inconclusive = thresholds.get("max_inconclusive")
    if (
        isinstance(max_inconclusive, bool)
        or not isinstance(max_inconclusive, int)
        or max_inconclusive < 0
    ):
        raise HistoryError("thresholds.max_inconclusive 必须是非负整数。")
    normalized_thresholds["max_inconclusive"] = max_inconclusive
    all_cases_executed = checks.get("all_cases_executed")
    if not isinstance(all_cases_executed, bool):
        raise HistoryError("基准结果 checks.all_cases_executed 必须是布尔值。")
    expected_checks = {
        "all_cases_executed": all_cases_executed,
        "min_precision": normalized_metrics["micro"]["precision"] is not None
        and normalized_metrics["micro"]["precision"]
        >= normalized_thresholds["min_precision"],
        "min_recall": normalized_metrics["micro"]["recall"] is not None
        and normalized_metrics["micro"]["recall"]
        >= normalized_thresholds["min_recall"],
        "min_f1": normalized_metrics["micro"]["f1"] is not None
        and normalized_metrics["micro"]["f1"] >= normalized_thresholds["min_f1"],
        "max_inconclusive": counts["inconclusive"] <= max_inconclusive,
    }
    for key, expected in expected_checks.items():
        if checks.get(key) is not expected:
            raise HistoryError(f"基准结果 checks.{key} 与指标或阈值不一致。")
    annotation_quality = None
    if review_complete:
        provided = result.get("annotation_quality")
        if not isinstance(provided, dict):
            raise HistoryError("基准结果缺少 annotation_quality。")
        dataset_cases = provided.get("dataset_cases")
        if (
            isinstance(dataset_cases, bool)
            or not isinstance(dataset_cases, int)
            or not len(reviews) <= dataset_cases <= MAX_CASES
        ):
            raise HistoryError("annotation_quality.dataset_cases 无效。")
        gold_cases = sum(1 for review in reviews if review["gold_eligible"])
        all_evaluated = len(reviews) == dataset_cases
        expected_quality = {
            "gold_eligible": all_evaluated and gold_cases == len(reviews),
            "gold_eligible_cases": gold_cases,
            "model_assisted_cases": sum(
                1 for review in reviews if review["annotation_kind"] == "model_assisted"
            ),
            "reviewed_cases": sum(
                1 for review in reviews if review["status"] == "approved"
            ),
            "evaluated_cases": len(reviews),
            "dataset_cases": dataset_cases,
            "all_cases_evaluated": all_evaluated,
        }
        if expected_quality["all_cases_evaluated"] is not all_cases_executed:
            raise HistoryError(
                "annotation_quality 评估范围与 all_cases_executed 不一致。"
            )
        if provided != expected_quality:
            raise HistoryError("基准结果 annotation_quality 与用例审核状态不一致。")
        annotation_quality = {
            "verified": False,
            "reported_gold_eligible": expected_quality["gold_eligible"],
            "reported_gold_eligible_cases": gold_cases,
            "model_assisted_cases": expected_quality["model_assisted_cases"],
            "reviewed_cases": expected_quality["reviewed_cases"],
            "evaluated_cases": len(reviews),
            "dataset_cases": dataset_cases,
            "all_cases_evaluated": all_evaluated,
        }
    elif result.get("annotation_quality") is not None:
        raise HistoryError("基准结果缺少用例审核状态，无法验证 annotation_quality。")
    return {
        "schema_version": HISTORY_SCHEMA_VERSION,
        "recorded_at": _now(),
        "dataset_id": str(result["dataset_id"]),
        "dataset_version": str(result["dataset_version"]),
        "dataset_hash": str(result["dataset_hash"]),
        "annotation_quality_contract": 1 if annotation_quality is not None else 0,
        "annotation_quality": annotation_quality,
        "status": status,
        "passed": status == "passed",
        "counts": counts,
        "metrics": normalized_metrics,
        "thresholds": normalized_thresholds,
        "baseline_diff": baseline_diff,
        "checks": dict(checks),
        "case_metrics": case_metrics,
    }


def _history_quality_to_result(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("verified") is not False:
        raise HistoryError("历史 annotation_quality 必须明确标记为未验证。")
    return {
        "gold_eligible": raw.get("reported_gold_eligible"),
        "gold_eligible_cases": raw.get("reported_gold_eligible_cases"),
        "model_assisted_cases": raw.get("model_assisted_cases"),
        "reviewed_cases": raw.get("reviewed_cases"),
        "evaluated_cases": raw.get("evaluated_cases"),
        "dataset_cases": raw.get("dataset_cases"),
        "all_cases_evaluated": raw.get("all_cases_evaluated"),
    }


def _validate_record(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("schema_version") != HISTORY_SCHEMA_VERSION:
        raise HistoryError("历史记录版本无效。")
    recorded_at = str(raw.get("recorded_at") or "").strip()
    if not recorded_at:
        raise HistoryError("历史记录缺少 recorded_at。")
    try:
        parsed = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HistoryError("历史记录 recorded_at 不是合法 ISO 时间。") from exc
    if parsed.tzinfo is None:
        raise HistoryError("历史记录 recorded_at 必须包含时区。")
    rows = raw.get("case_metrics")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise HistoryError("历史记录 case_metrics 必须全部为对象。")
    legacy_quality = raw.get("annotation_quality_contract") != 1
    if not legacy_quality and raw.get("annotation_quality") is None:
        raise HistoryError("新版历史记录缺少 annotation_quality。")
    cases = [
        {
            "case_id": row.get("case_id"),
            "status": row.get("status"),
            "passed": row.get("passed"),
            "metrics": row.get("metrics"),
            **(
                {"annotation_review": row.get("annotation_review")}
                if not legacy_quality and row.get("annotation_review") is not None
                else {}
            ),
        }
        for row in rows
    ]
    summary = summarize_result(
        {
            "schema_version": RESULT_SCHEMA_VERSION,
            "dataset_id": raw.get("dataset_id"),
            "dataset_version": raw.get("dataset_version"),
            "dataset_hash": raw.get("dataset_hash"),
            "annotation_quality": None
            if legacy_quality
            else _history_quality_to_result(raw.get("annotation_quality")),
            "status": raw.get("status"),
            "passed": raw.get("passed"),
            "counts": raw.get("counts"),
            "metrics": raw.get("metrics"),
            "thresholds": raw.get("thresholds"),
            "checks": raw.get("checks"),
            "baseline_diff": raw.get("baseline_diff"),
            "cases": cases,
        }
    )
    summary["recorded_at"] = recorded_at
    return summary


def append_history(path: str | Path, result: dict[str, Any]) -> dict[str, Any]:
    record = summarize_result(result)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with cross_process_lock(target, timeout=10):
        record["recorded_at"] = _now()
        encoded = (
            json.dumps(
                record, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
            + b"\n"
        )
        if len(encoded) > MAX_HISTORY_LINE_BYTES:
            raise HistoryError("历史记录超过 1MB 上限。")
        with open(target, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell():
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    handle.seek(0, os.SEEK_END)
                    handle.write(b"\n")
            handle.seek(0, os.SEEK_END)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
    return record


def _bounded_lines(handle):
    while True:
        raw = handle.readline(MAX_HISTORY_LINE_BYTES + 1)
        if not raw:
            return
        if len(raw) > MAX_HISTORY_LINE_BYTES:
            while raw and not raw.endswith(b"\n"):
                raw = handle.readline(64 * 1024)
            yield None
            continue
        yield raw


def load_history(
    path: str | Path, *, dataset_id: str = "", limit: int | None = 20
) -> dict[str, Any]:
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100
    ):
        raise HistoryError("limit 必须是 1 到 100 的整数或 null。")
    target = Path(path)
    if not target.is_file():
        return {"entries": [], "invalid_lines": [], "total": 0}
    entries = []
    invalid = []
    total = 0
    with cross_process_lock(target, timeout=10), open(target, "rb") as handle:
        for line_number, raw in enumerate(_bounded_lines(handle), start=1):
            if raw is None:
                invalid.append({"line": line_number, "reason": "line_too_large"})
                continue
            try:
                record = _validate_record(json.loads(raw.decode("utf-8-sig")))
            except (
                UnicodeDecodeError,
                json.JSONDecodeError,
                HistoryError,
                ValueError,
                RecursionError,
            ) as exc:
                invalid.append({"line": line_number, "reason": str(exc)[:160]})
                continue
            if dataset_id and record["dataset_id"] != dataset_id:
                continue
            total += 1
            entries.append(record)
    selected = entries if limit is None else entries[-limit:]
    return {"entries": selected, "invalid_lines": invalid, "total": total}


def trend_metrics(entries: list[dict[str, Any]]) -> dict[str, Any]:
    if len(entries) < 2:
        return {"deltas": {}, "regression_streaks": {}}
    previous, current = entries[-2], entries[-1]
    deltas = {}
    streaks = {}
    for scope in ("micro", "macro"):
        for key in ("precision", "recall", "f1"):
            name = f"{scope}_{key}"
            before = previous["metrics"][scope][key]
            after = current["metrics"][scope][key]
            deltas[name] = (
                round(after - before, 4)
                if before is not None and after is not None
                else None
            )
            streak = 0
            for index in range(len(entries) - 1, 0, -1):
                prior = entries[index - 1]["metrics"][scope][key]
                value = entries[index]["metrics"][scope][key]
                if prior is None or value is None or value >= prior:
                    break
                streak += 1
            streaks[name] = streak
    return {"deltas": deltas, "regression_streaks": streaks}


def render_trend(entries: list[dict[str, Any]], *, display_limit: int = 20) -> str:
    if (
        isinstance(display_limit, bool)
        or not isinstance(display_limit, int)
        or not 1 <= display_limit <= 100
    ):
        raise HistoryError("display_limit 必须是 1 到 100 的整数。")
    if not entries:
        return "【视频事件历史】无记录"
    trends = trend_metrics(entries)
    shown = entries[-display_limit:]
    start = len(entries) - len(shown)
    lines = ["【视频事件历史｜最近趋势】"]
    for offset, row in enumerate(shown):
        index = start + offset
        micro = row["metrics"]["micro"]
        macro = row["metrics"]["macro"]
        delta = ""
        if index:
            before = entries[index - 1]["metrics"]["micro"]["f1"]
            after = micro["f1"]
            if before is not None and after is not None:
                delta = f"｜微平均F1环比 {after - before:+.4f}"
        lines.append(
            f"{row['recorded_at']}｜{row['status']}｜"
            f"微平均F1 {micro['f1'] if micro['f1'] is not None else '无'}｜"
            f"宏平均F1 {macro['f1'] if macro['f1'] is not None else '无'}{delta}"
        )
    streaks = {
        key: value for key, value in trends["regression_streaks"].items() if value
    }
    if streaks:
        lines.append(
            "连续回退："
            + "、".join(f"{key} {value} 次" for key, value in streaks.items())
        )
    return "\n".join(lines)


__all__ = [
    "HISTORY_SCHEMA_VERSION",
    "HistoryError",
    "append_history",
    "load_history",
    "render_trend",
    "summarize_result",
    "trend_metrics",
]
