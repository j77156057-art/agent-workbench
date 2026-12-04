"""Deterministic dataset linting for video-event annotations and subtitles."""

from __future__ import annotations

from typing import Any

from . import video_events

LINT_SCHEMA_VERSION = "video-event-dataset-lint-v1"


class LintError(ValueError):
    pass


def _distance_to_interval(timestamp: float, start: float, end: float) -> float:
    if start <= timestamp <= end:
        return 0.0
    return min(abs(timestamp - start), abs(timestamp - end))


def audit_case(case: dict[str, Any]) -> dict[str, Any]:
    annotation = case["annotation"]
    duration = float(annotation["duration_s"])
    events = list(annotation.get("events") or [])
    cues = list(case.get("cues") or [])
    forbidden = set(annotation.get("forbidden_events") or [])
    review = video_events.validate_annotation(annotation)["review"]
    issues = []

    if review["status"] == "approved" and not review["valid"]:
        issues.append(
            {
                "kind": "annotation_review_stale",
                "severity": "error",
                "message": "标注内容已在审核后变化，必须重新审核。",
            }
        )

    conflicts = [dict(row) for row in events if row["name"] in forbidden]
    for row in conflicts:
        issues.append(
            {
                "kind": "forbidden_event_conflict",
                "severity": "error",
                "event": row["name"],
                "timestamp_s": row["timestamp_s"],
                "message": "同一事件既被标注为预期事件，又被列为禁止事件。",
            }
        )

    outside = [
        dict(row)
        for row in cues
        if float(row["start"]) > duration + 0.001
        or float(row["end"]) > duration + 0.001
    ]
    for row in outside:
        issues.append(
            {
                "kind": "subtitle_outside_duration",
                "severity": "error",
                "start": row["start"],
                "end": row["end"],
                "message": "字幕时间轴超出标注视频时长。",
            }
        )

    required = [row for row in events if row.get("required", True)]
    missing = []
    matched_cue_ids: set[int] = set()
    orphan_cues = []
    if cues:
        for event in required:
            candidates = [
                (
                    _distance_to_interval(
                        float(event["timestamp_s"]),
                        float(cue["start"]),
                        float(cue["end"]),
                    ),
                    index,
                )
                for index, cue in enumerate(cues)
            ]
            distance, index = min(candidates)
            if distance <= float(event["tolerance_s"]) + 1e-12:
                matched_cue_ids.add(index)
            else:
                missing.append(dict(event))
        for row in missing:
            issues.append(
                {
                    "kind": "required_event_without_subtitle",
                    "severity": "error",
                    "event": row["name"],
                    "timestamp_s": row["timestamp_s"],
                    "message": "必选事件在容差范围内没有字幕/转写证据。",
                }
            )
        for index, cue in enumerate(cues):
            if index in matched_cue_ids:
                continue
            supported = any(
                _distance_to_interval(
                    float(event["timestamp_s"]), float(cue["start"]), float(cue["end"])
                )
                <= float(event["tolerance_s"]) + 1e-12
                for event in events
            )
            if not supported:
                orphan_cues.append(dict(cue))
                issues.append(
                    {
                        "kind": "subtitle_without_event",
                        "severity": "error",
                        "start": cue["start"],
                        "end": cue["end"],
                        "text": cue["text"],
                        "message": "字幕/转写条目没有对应的事件标注。",
                    }
                )

    checks = {
        "no_forbidden_conflicts": not conflicts,
        "subtitles_within_duration": not outside,
        "required_events_have_subtitles": not missing,
        "subtitles_have_events": not orphan_cues,
        "review_not_stale": review["status"] != "approved" or review["valid"],
    }
    # 结构自洽 ≠ 画面已核实：issues 全是结构检查，没有一条对照过视频画面。
    # 无字幕证据（cues 为空）时，必选事件的「位置/存在」从未被任何东西核对过，
    # 只能靠人对着抽帧画面逐条确认。未人工审核的这类用例必须显式标出，
    # 否则 lint 全绿会被误读成「标注正确」。approved 或字幕覆盖全部必选事件
    # 才算有间接/直接核证据。
    has_subtitle_evidence = bool(cues) and not missing and bool(required)
    review_approved = review["status"] == "approved" and review["valid"]
    visual_verified = has_subtitle_evidence or review_approved
    visual_verification = {
        "verified": visual_verified,
        "basis": (
            "approved" if review_approved
            else "subtitle" if has_subtitle_evidence
            else "none"
        ),
        "required_events": len(required),
    }
    if not visual_verified:
        if required:
            visual_verification["message"] = (
                "结构检查通过，但画面未被核实：无字幕证据且未人工审核，"
                "必选事件是否真实发生在标注时间点，只能靠人对着抽帧画面确认。"
            )
        else:
            # 0 必选事件的负样本：要核实的是「画面里确实没有禁止事件」，
            # 而不是「事件位置对不对」——文案必须与用例形态一致。
            visual_verification["message"] = (
                "结构检查通过，但画面未被核实：此为无必选事件的负样本，"
                "是否确实不存在禁止事件仍需人对着画面确认（核的是不误报，不是事件位置）。"
            )
    return {
        "case_id": case["id"],
        "annotation_kind": annotation.get("annotation_kind"),
        "annotation_review": review,
        "gold_eligible": review["gold_eligible"],
        "status": "passed" if all(checks.values()) else "failed",
        "passed": all(checks.values()),
        "checks": checks,
        "visual_verification": visual_verification,
        "duration_s": duration,
        "event_count": len(events),
        "required_event_count": len(required),
        "subtitle_cue_count": len(cues),
        "subtitle_coverage": (
            round((len(required) - len(missing)) / len(required), 4)
            if cues and required
            else None
        ),
        "cue_coverage": (
            round((len(cues) - len(orphan_cues)) / len(cues), 4) if cues else None
        ),
        "forbidden_conflicts": conflicts,
        "subtitles_outside_duration": outside,
        "required_events_without_subtitle": missing,
        "subtitles_without_event": orphan_cues,
        "issues": issues,
    }


def audit_dataset(dataset: dict[str, Any]) -> dict[str, Any]:
    rows = dataset.get("cases") if isinstance(dataset, dict) else None
    if not isinstance(rows, list) or not rows:
        raise LintError("数据集 cases 必须是非空数组。")
    cases = [audit_case(case) for case in rows]
    failed = sum(1 for row in cases if not row["passed"])
    gold_eligible = sum(1 for row in cases if row["gold_eligible"])
    assisted = sum(1 for row in cases if row["annotation_kind"] == "model_assisted")
    reviewed = sum(
        1 for row in cases if row["annotation_review"]["status"] == "approved"
    )
    visual_unverified = sum(
        1 for row in cases if not row["visual_verification"]["verified"]
    )
    return {
        "schema_version": LINT_SCHEMA_VERSION,
        "dataset_id": dataset.get("id"),
        "dataset_version": dataset.get("version"),
        "dataset_hash": dataset.get("dataset_hash"),
        "annotation_quality": {
            "gold_eligible": gold_eligible == len(cases),
            "gold_eligible_cases": gold_eligible,
            "model_assisted_cases": assisted,
            "reviewed_cases": reviewed,
            "evaluated_cases": len(cases),
            "dataset_cases": len(cases),
            "all_cases_evaluated": True,
            # 结构通过 ≠ 画面被核实：这个数字告诉用户还有多少用例「看着没问题，
            # 但没人真的对着画面核对过事件」。
            "visual_unverified_cases": visual_unverified,
        },
        "status": "failed" if failed else "passed",
        "passed": failed == 0,
        "counts": {
            "cases": len(cases),
            "passed": len(cases) - failed,
            "failed": failed,
            "issues": sum(len(row["issues"]) for row in cases),
        },
        "cases": cases,
    }


def render_lint(report: dict[str, Any]) -> str:
    counts = report["counts"]
    lines = [
        f"【视频事件数据集质检｜{report['status']}｜"
        f"{report['dataset_id']}@{report['dataset_version']}】",
        f"用例：通过 {counts['passed']}｜失败 {counts['failed']}｜"
        f"问题 {counts['issues']}",
        f"金标准：{report['annotation_quality']['gold_eligible_cases']}/"
        f"{report['annotation_quality']['evaluated_cases']}｜"
        f"模型辅助 {report['annotation_quality']['model_assisted_cases']}",
    ]
    unverified = report["annotation_quality"].get("visual_unverified_cases", 0)
    if unverified:
        lines.append(
            f"画面未核实：{unverified} 个用例结构通过、但无字幕证据且未人工审核，"
            "事件是否真实发生在标注时间点需人对着抽帧画面确认。"
        )
    for case in report["cases"]:
        if case["passed"]:
            continue
        lines.append(f"{case['case_id']}｜失败")
        for issue in case["issues"]:
            lines.append(f"  {issue['kind']}：{issue['message']}")
    return "\n".join(lines)


__all__ = [
    "LINT_SCHEMA_VERSION",
    "LintError",
    "audit_case",
    "audit_dataset",
    "render_lint",
]
