"""Descriptive reviewer reliability against the current adjudicated annotation."""

from __future__ import annotations

import base64
import json
import math
import os
import statistics
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from . import video_events, video_review_rounds
from . import video_review_statistics as review_stats
from .video_event_benchmark import load_dataset
from .video_review_agreement import (
    _case_directory,
    _read_record,
)

RELIABILITY_SCHEMA_VERSION = "video-reviewer-reliability-v1"
MAX_SUBMISSIONS = 10_000
MAX_LEDGER_BYTES = 50 * 1024 * 1024


class ReliabilityError(ValueError):
    pass


def _load_submissions(
    root: Path,
    dataset: dict[str, Any],
    case: dict[str, Any],
    base: Path,
    round_id: str | None,
) -> list[dict[str, Any]]:
    directories = [_case_directory(base, case["id"])]
    legacy = _case_directory(base / "independent-reviews", case["id"])
    if legacy != directories[0] and legacy.exists():
        directories.append(legacy)
    records = []
    seen = set()
    identities = set()
    for directory in directories:
        if not directory.exists():
            continue
        if (
            directory.is_symlink()
            or getattr(os.lstat(directory), "st_file_attributes", 0) & 0x400
        ):
            raise ReliabilityError("独立审核目录不能是链接。")
        for path in sorted(directory.glob("*.json")):
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            record = _read_record(path)
            if (
                record.get("dataset_id") != dataset["id"]
                or record.get("dataset_version") != dataset["version"]
                or record.get("case_id") != case["id"]
                or record.get("media_sha256") != case["media_sha256"]
            ):
                continue
            if round_id is not None and record.get("round_id", "ad-hoc") != round_id:
                continue
            reviewer = record.get("reviewer_id")
            events = record.get("events")
            if (
                not isinstance(reviewer, str)
                or not reviewer.strip()
                or not isinstance(events, list)
            ):
                raise ReliabilityError("独立审核记录缺少审核者或事件。")
            reviewer = reviewer.strip()
            record["reviewer_id"] = reviewer
            identity = (
                record.get("round_id", "ad-hoc"),
                reviewer,
                record.get("annotation_content_sha256"),
            )
            if identity in identities:
                raise ReliabilityError("独立审核存在重复投票。")
            identities.add(identity)
            expected_names = [event["name"] for event in case["annotation"]["events"]]
            actual_names = []
            for event in events:
                if not isinstance(event, dict) or event.get("decision") not in {
                    "confirm",
                    "correct",
                    "reject",
                }:
                    raise ReliabilityError("独立审核事件决策无效。")
                try:
                    actual_names.append(
                        video_events.normalize_event_name(event.get("name"))
                    )
                except video_events.AnnotationError as exc:
                    raise ReliabilityError(str(exc)) from exc
                if event["decision"] == "correct":
                    stamp = event.get("timestamp_s")
                    if (
                        isinstance(stamp, bool)
                        or not isinstance(stamp, (int, float))
                        or not math.isfinite(float(stamp))
                    ):
                        raise ReliabilityError("独立审核修正时间无效。")
            if len(events) == len(expected_names) and actual_names != expected_names:
                raise ReliabilityError("独立审核事件顺序与当前标注不一致。")
            records.append(record)
            if len(records) > MAX_SUBMISSIONS:
                raise ReliabilityError("独立审核记录数量超过上限。")
    return records


def _read_ledger_readonly(
    path: Path, protection: dict[str, Any]
) -> list[dict[str, Any]]:
    from .video_annotation_review import _ledger_lock, _verify_ledger_handle

    if not path.exists():
        return []
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    with _ledger_lock(path):
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as handle:
            _verify_ledger_handle(handle, path, protection)
            raw = handle.read(MAX_LEDGER_BYTES + 1)
    if len(raw) > MAX_LEDGER_BYTES:
        raise ReliabilityError("审核账本超过 50MB 上限。")
    if raw and not raw.endswith(b"\n"):
        tail = raw[raw.rfind(b"\n") + 1 :]
        try:
            json.loads(tail)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raw = raw[: raw.rfind(b"\n") + 1]
    records = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReliabilityError("审核账本存在损坏记录。") from exc
        if isinstance(record, dict):
            records.append(record)
    return records


def _load_snapshots(
    root: Path, ledger: str | Path | None, dataset: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    from .video_annotation_review import (
        _parent_guard,
        _pin_directory,
        _prepare_ledger_path,
        _protection,
        _recovery_dataset,
    )

    ledger_path = (
        Path(ledger) if ledger is not None else root / "annotation-reviews.jsonl"
    )
    with ExitStack() as stack:
        initial = _recovery_dataset(root)
        protection = _protection(initial)
        protection["ledger_path"] = ledger_path.absolute()
        protection["ledger_parent_guard"] = _parent_guard(ledger_path)
        stack.enter_context(_pin_directory(root))
        stack.enter_context(_pin_directory(Path(protection["ledger_parent_guard"][0])))
        ledger_path = _prepare_ledger_path(ledger_path, protection["paths"])
        records = _read_ledger_readonly(ledger_path, protection)
    prepared = {
        row.get("review_id"): row
        for row in records
        if row.get("phase") == "prepared"
        and row.get("annotation_before_b64")
        and row.get("dataset_id") == dataset["id"]
        and row.get("dataset_version") == dataset["version"]
        and row.get("dataset_root") == str(root.resolve())
    }
    snapshots = {}
    for row in records:
        if (
            row.get("phase") != "committed"
            or row.get("dataset_id") != dataset["id"]
            or row.get("dataset_version") != dataset["version"]
            or row.get("dataset_root") != str(root.resolve())
        ):
            continue
        intent = prepared.get(row.get("review_id"))
        if not intent:
            continue
        try:
            raw = json.loads(
                base64.b64decode(intent["annotation_before_b64"], validate=True)
            )
            spec = video_events.validate_annotation(raw)
        except (
            ValueError,
            TypeError,
            json.JSONDecodeError,
            video_events.AnnotationError,
        ):
            continue
        snapshots.setdefault(
            (row.get("case_id"), spec["review"]["content_sha256"]), spec
        )
    return snapshots


def _align_events(
    left: list[dict[str, Any]], right: list[dict[str, Any]]
) -> dict[int, int]:
    rows = len(left) + 1
    cols = len(right) + 1
    scores = [[(0, 0.0)] * cols for _ in range(rows)]
    for i in range(len(left) - 1, -1, -1):
        for j in range(len(right) - 1, -1, -1):
            best = max(scores[i + 1][j], scores[i][j + 1])
            if left[i]["name"] == right[j]["name"]:
                left_time = left[i].get("timestamp_s")
                right_time = right[j].get("timestamp_s")
                distance = (
                    abs(float(left_time) - float(right_time))
                    if left_time is not None and right_time is not None
                    else 0.0
                )
                previous = scores[i + 1][j + 1]
                candidate = (previous[0] + 1, previous[1] - distance)
                if candidate >= best:
                    best = candidate
            scores[i][j] = best
    mapping = {}
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i]["name"] == right[j]["name"]:
            left_time = left[i].get("timestamp_s")
            right_time = right[j].get("timestamp_s")
            distance = (
                abs(float(left_time) - float(right_time))
                if left_time is not None and right_time is not None
                else 0.0
            )
            previous = scores[i + 1][j + 1]
            if scores[i][j] == (previous[0] + 1, previous[1] - distance):
                mapping[i] = j
                i += 1
                j += 1
                continue
        if scores[i + 1][j] >= scores[i][j + 1]:
            i += 1
        else:
            j += 1
    return mapping


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _leave_one_out_stats(
    submissions: list[dict[str, Any]],
    snapshots: dict[str, dict[str, Any]],
    min_agreement: float,
) -> dict[str, dict[str, Any]]:
    groups = defaultdict(list)
    for submission in submissions:
        groups[
            (
                submission.get("round_id", "ad-hoc"),
                submission.get("annotation_content_sha256"),
            )
        ].append(submission)
    stats: dict[str, dict[str, Any]] = {}
    case_id = submissions[0]["case_id"] if submissions else ""
    for (_round, content_hash), group in groups.items():
        snapshot = snapshots.get((case_id, content_hash))
        if not snapshot or len(group) < 3:
            continue
        original = snapshot["events"]
        original_names = [event["name"] for event in original]
        expected_sets = [
            [
                video_events.normalize_event_name(event.get("name"))
                for event in row["events"]
            ]
            for row in group
        ]
        if any(names != original_names for names in expected_sets):
            raise ReliabilityError("独立审核事件顺序与原始标注不一致。")
        for submission in group:
            reviewer = submission["reviewer_id"].strip()
            others = [row for row in group if row is not submission]
            if len(others) < 2:
                continue
            row = stats.setdefault(
                reviewer,
                {
                    "available": True,
                    "groups": 0,
                    "reviewer_counts": set(),
                    "comparison_counts": set(),
                    "tp": 0,
                    "fp": 0,
                    "fn": 0,
                    "tn": 0,
                    "unresolved": 0,
                    "timestamp_errors": [],
                    "within_tolerance": 0,
                },
            )
            row["groups"] += 1
            row["reviewer_counts"].add(len(group))
            row["comparison_counts"].add(len(others))
            for index, expected in enumerate(original):
                other_votes = [other["events"][index] for other in others]
                accept_rate = sum(
                    1 for vote in other_votes if vote["decision"] != "reject"
                ) / len(other_votes)
                reject_rate = 1 - accept_rate
                if accept_rate >= min_agreement:
                    retained = True
                elif reject_rate >= min_agreement:
                    retained = False
                else:
                    row["unresolved"] += 1
                    continue
                vote = submission["events"][index]
                accepted = vote["decision"] != "reject"
                if accepted and retained:
                    row["tp"] += 1
                elif accepted:
                    row["fp"] += 1
                elif retained:
                    row["fn"] += 1
                else:
                    row["tn"] += 1
                if accepted and retained:
                    accepted_times = [
                        other["events"][index]["timestamp_s"]
                        if other["events"][index]["decision"] == "correct"
                        else expected["timestamp_s"]
                        for other in others
                        if other["events"][index]["decision"] != "reject"
                    ]
                    if not accepted_times:
                        continue
                    reviewer_time = (
                        vote["timestamp_s"]
                        if vote["decision"] == "correct"
                        else expected["timestamp_s"]
                    )
                    error = abs(
                        float(reviewer_time) - statistics.median(accepted_times)
                    )
                    row["timestamp_errors"].append(error)
                    if error <= float(expected["tolerance_s"]) + 1e-12:
                        row["within_tolerance"] += 1
    result = {}
    for reviewer, row in stats.items():
        total = row["tp"] + row["fp"] + row["fn"] + row["tn"]
        precision = _ratio(row["tp"], row["tp"] + row["fp"])
        recall = _ratio(row["tp"], row["tp"] + row["fn"])
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None and precision + recall
            else None
        )
        errors = row["timestamp_errors"]
        result[reviewer] = {
            "available": total > 0,
            "groups": row["groups"],
            "reviewer_counts": sorted(row["reviewer_counts"]),
            "comparison_reviewer_counts": sorted(row["comparison_counts"]),
            "confusion": {
                "true_accept": row["tp"],
                "false_accept": row["fp"],
                "false_reject": row["fn"],
                "true_reject": row["tn"],
            },
            "unresolved": row["unresolved"],
            "accuracy": _ratio(row["tp"] + row["tn"], total),
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "timestamp_mae_s": statistics.mean(errors) if errors else None,
            "timestamp_within_tolerance_rate": _ratio(
                row["within_tolerance"], len(errors)
            ),
        }
        if total == 0:
            result[reviewer]["reason"] = "其余审核者未形成多数可判定事件。"
    return result


def _compute_reliability_loaded(
    dataset: dict[str, Any],
    case: dict[str, Any],
    submissions: list[dict[str, Any]],
    snapshots: dict[str, dict[str, Any]],
    round_rows: list[dict[str, Any]],
    round_id: str | None,
    *,
    leave_one_out: bool = False,
    min_agreement: float = 0.8,
) -> dict[str, Any]:
    if round_id is not None:
        round_rows = [row for row in round_rows if row["round_id"] == round_id]
    assigned = defaultdict(set)
    for row in round_rows:
        for reviewer in row["assigned_reviewers"]:
            assigned[reviewer].add(row["round_id"])
    stats = {}
    for reviewer in assigned:
        stats[reviewer] = {
            "reviewer_id": reviewer,
            "ballots": 0,
            "rounds": set(),
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "tn": 0,
            "timestamp_errors": [],
            "within_tolerance": 0,
            "timestamp_comparisons": 0,
            "snapshot_ballots": 0,
        }
    gold = case["annotation"]["events"]
    for submission in submissions:
        reviewer = submission["reviewer_id"].strip()
        row = stats.setdefault(
            reviewer,
            {
                "reviewer_id": reviewer,
                "ballots": 0,
                "rounds": set(),
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "tn": 0,
                "timestamp_errors": [],
                "within_tolerance": 0,
                "timestamp_comparisons": 0,
                "snapshot_ballots": 0,
            },
        )
        row["ballots"] += 1
        row["rounds"].add(submission.get("round_id", "ad-hoc"))
        snapshot = snapshots.get(
            (case["id"], submission.get("annotation_content_sha256"))
        )
        if snapshot:
            row["snapshot_ballots"] += 1
            original = snapshot["events"]
            if len(original) != len(submission["events"]):
                raise ReliabilityError("审核提交与原始标注事件数量不一致。")
            mapping = _align_events(original, gold)
        else:
            original = None
            left = [
                {
                    "name": video_events.normalize_event_name(event["name"]),
                    "timestamp_s": event.get("timestamp_s")
                    if event["decision"] == "correct"
                    else None,
                }
                for event in submission["events"]
            ]
            mapping = _align_events(left, gold)
        matched_gold = set()
        for index, vote in enumerate(submission["events"]):
            gold_index = mapping.get(index)
            if gold_index is not None:
                matched_gold.add(gold_index)
            gold_event = gold[gold_index] if gold_index is not None else None
            accepted = vote["decision"] != "reject"
            if accepted and gold_event is not None:
                row["tp"] += 1
            elif accepted:
                row["fp"] += 1
            elif gold_event is not None:
                row["fn"] += 1
            else:
                row["tn"] += 1
            if accepted and gold_event is not None:
                if vote["decision"] == "correct":
                    error = abs(
                        float(vote["timestamp_s"]) - float(gold_event["timestamp_s"])
                    )
                elif original is not None:
                    error = abs(
                        float(original[index]["timestamp_s"])
                        - float(gold_event["timestamp_s"])
                    )
                else:
                    continue
                row["timestamp_errors"].append(error)
                row["timestamp_comparisons"] += 1
                tolerance = float(
                    original[index]["tolerance_s"]
                    if original
                    else gold_event["tolerance_s"]
                )
                if error <= tolerance + 1e-12:
                    row["within_tolerance"] += 1
        row["fn"] += len(gold) - len(matched_gold)
    reviewers = []
    for reviewer in sorted(stats):
        row = stats[reviewer]
        total = row["tp"] + row["fp"] + row["fn"] + row["tn"]
        precision = _ratio(row["tp"], row["tp"] + row["fp"])
        recall = _ratio(row["tp"], row["tp"] + row["fn"])
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None and precision + recall
            else None
        )
        errors = row["timestamp_errors"]
        assigned_rounds = assigned.get(reviewer, set())
        submitted_assigned = row["rounds"] & assigned_rounds
        accuracy_wilson = review_stats.rounded_interval(
            review_stats.wilson_interval(row["tp"] + row["tn"], total)
        )
        false_accept_wilson = review_stats.rounded_interval(
            review_stats.wilson_interval(row["fp"], row["tp"] + row["fp"])
        )
        false_reject_wilson = review_stats.rounded_interval(
            review_stats.wilson_interval(row["fn"], row["fn"] + row["tn"])
        )
        reviewers.append(
            {
                "reviewer_id": reviewer,
                "ballots": row["ballots"],
                "rounds": sorted(row["rounds"]),
                "assigned_rounds": sorted(assigned_rounds),
                "assignment_completion_rate": _ratio(
                    len(submitted_assigned), len(assigned_rounds)
                ),
                "snapshot_ballots": row["snapshot_ballots"],
                "confusion": {
                    "true_accept": row["tp"],
                    "false_accept": row["fp"],
                    "false_reject": row["fn"],
                    "true_reject": row["tn"],
                },
                "accuracy": _ratio(row["tp"] + row["tn"], total),
                "accuracy_wilson_95": accuracy_wilson,
                "precision": precision,
                "recall": recall,
                "f1": f1,
                "false_accept_rate": _ratio(row["fp"], row["tp"] + row["fp"]),
                "false_accept_rate_wilson_95": false_accept_wilson,
                "false_reject_rate": _ratio(row["fn"], row["fn"] + row["tn"]),
                "false_reject_rate_wilson_95": false_reject_wilson,
                "timestamp_mae_s": statistics.mean(errors) if errors else None,
                "timestamp_median_error_s": statistics.median(errors)
                if errors
                else None,
                "timestamp_within_tolerance_rate": _ratio(
                    row["within_tolerance"], row["timestamp_comparisons"]
                ),
            }
        )
    if leave_one_out:
        if not 0.5 < min_agreement <= 1:
            raise ReliabilityError("min_agreement 必须大于 0.5 且不超过 1。")
        leave_one_out_rows = _leave_one_out_stats(submissions, snapshots, min_agreement)
        for row in reviewers:
            row["leave_one_out"] = leave_one_out_rows.get(
                row["reviewer_id"],
                {
                    "available": False,
                    "reason": "至少需要 3 名同轮审核者及原始标注快照。",
                },
            )
    return {
        "schema_version": RELIABILITY_SCHEMA_VERSION,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "case_id": case["id"],
        "round_id": round_id or "all",
        "min_agreement": min_agreement,
        "gold_annotation_content_sha256": case["annotation"]["review"][
            "content_sha256"
        ],
        "gold_reviewer_id": case["annotation"]["review"]["reviewer_id"],
        "self_inclusion_possible": True,
        "note": (
            "指标描述审核者与当前仲裁标注的一致性；"
            "当前金标准可能包含本人投票，不构成独立校准。"
        ),
        "submission_count": len(submissions),
        "reviewers": reviewers,
    }


def compute_reliability(
    dataset_dir: str | Path,
    case_id: str,
    *,
    round_id: str | None = None,
    submissions_dir: str | Path | None = None,
    ledger: str | Path | None = None,
    leave_one_out: bool = False,
    min_agreement: float = 0.8,
) -> dict[str, Any]:
    if (
        isinstance(min_agreement, bool)
        or not isinstance(min_agreement, (int, float))
        or not 0.5 < min_agreement <= 1
    ):
        raise ReliabilityError("min_agreement 必须大于 0.5 且不超过 1。")
    root = Path(dataset_dir).resolve()
    with cross_process_lock(root / "dataset.json", timeout=10):
        dataset = load_dataset(root)
        case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
        if case is None:
            raise ReliabilityError(f"数据集中不存在用例 {case_id}。")
        base = video_review_rounds.resolve_submissions_root(root, submissions_dir)
        submissions = _load_submissions(root, dataset, case, base, round_id)
        snapshots = _load_snapshots(root, ledger, dataset)
        effective_min_agreement = min_agreement
        if round_id not in (None, "ad-hoc"):
            round_data = video_review_rounds.get_round(
                root, round_id, submissions_dir=submissions_dir
            )
            effective_min_agreement = max(
                effective_min_agreement, round_data["min_agreement"]
            )
        if round_id is None:
            round_rows = video_review_rounds.list_rounds(
                root, case_id=case_id, submissions_dir=submissions_dir
            )
        elif round_id == "ad-hoc":
            round_rows = []
        else:
            round_rows = [
                video_review_rounds.validate_round_for_reporting(
                    dataset, case, round_id, base
                )
            ]
        return _compute_reliability_loaded(
            dataset,
            case,
            submissions,
            snapshots,
            round_rows,
            round_id,
            leave_one_out=leave_one_out,
            min_agreement=effective_min_agreement,
        )
