"""Read-only HTML/JSON management reports for video-annotation review."""

from __future__ import annotations

import html
import json
import os
import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from file_locks import cross_process_lock

from .video_event_benchmark import load_dataset
from .video_review_packet import (
    _directory_identity,
    _pin_directory,
    _publish_noreplace,
    _reject_output_links,
)
from .video_review_reliability import (
    _compute_reliability_loaded,
    _load_snapshots,
    _load_submissions,
)
from .video_review_rounds import (
    get_round,
    list_rounds,
    resolve_submissions_root,
    validate_round_for_reporting,
)

REPORT_SCHEMA_VERSION = "video-review-management-report-v1"


class ReportError(ValueError):
    pass


def _number(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _render_html(report: dict[str, Any]) -> str:
    escape = html.escape
    summary = report["summary"]
    sections = []
    for case in report["cases"]:
        review = case["annotation_review"]
        event_rows = "".join(
            "<tr>"
            f"<td>{escape(str(event['name']))}</td><td>{event['timestamp_s']:.3f}</td>"
            f"<td>{event['tolerance_s']:.3f}</td>"
            f"<td>{'必选' if event['required'] else '可选'}</td></tr>"
            for event in case["events"]
        )
        round_rows = "".join(
            "<tr>"
            f"<td><code>{escape(row['round_id'])}</code></td>"
            f"<td>{escape(row['status'])}</td>"
            f"<td>{escape(', '.join(row['assigned_reviewers']))}</td>"
            f"<td>{row['min_reviewers']}</td><td>{row['min_agreement']:.2f}</td>"
            f"<td>{escape(row['created_at'])}</td></tr>"
            for row in case["rounds"]
        )
        reviewer_rows = "".join(
            "<tr>"
            f"<td>{escape(row['reviewer_id'])}</td><td>{row['ballots']}</td>"
            f"<td>{_number(row['f1'])}</td><td>{_number(row['accuracy'])}</td>"
            f"<td>{_number(row['false_accept_rate'])}</td>"
            f"<td>{_number(row['false_reject_rate'])}</td>"
            f"<td>{_number(row['timestamp_mae_s'])}</td>"
            f"<td>{_number(row['assignment_completion_rate'])}</td></tr>"
            for row in case["reliability"]["reviewers"]
        )
        round_empty = '<tr><td colspan="6">无</td></tr>'
        reviewer_empty = '<tr><td colspan="8">无提交</td></tr>'
        note = (
            '<p class="note">可靠性指标描述与当前仲裁标注的一致性；'
            "金标准可能包含本人投票，不构成独立校准。</p>"
        )
        sections.append(
            "<section>"
            f"<h2>{escape(case['case_id'])}</h2>"
            f"<h3>{escape(case['title'])}</h3>"
            f"<p>来源：{escape(case['annotation_kind'])}｜审核：{escape(review['status'])}｜"
            f"审核者：{escape(review['reviewer_id'] or '—')}｜"
            f"金标准：{'是' if case['gold_eligible'] else '否'}</p>"
            f"<p>提交 {case['submission_count']}｜"
            f"审核者 {len(case['reliability']['reviewers'])}｜"
            f"轮次 {len(case['rounds'])}</p>"
            "<h3>事件</h3><table><thead><tr><th>事件</th><th>时间</th><th>容差</th>"
            f"<th>级别</th></tr></thead><tbody>{event_rows}</tbody></table>"
            "<h3>审核轮次</h3><table><thead><tr><th>轮次</th><th>状态</th>"
            "<th>指派审核者</th><th>最低人数</th><th>一致率</th><th>创建时间</th>"
            f"</tr></thead><tbody>{round_rows or round_empty}</tbody></table>"
            "<h3>审核员可靠性</h3><table><thead><tr><th>审核者</th><th>票数</th>"
            "<th>F1</th><th>准确率</th><th>误接受</th><th>误拒绝</th><th>时间 MAE</th>"
            f"<th>指派完成率</th></tr></thead><tbody>"
            f"{reviewer_rows or reviewer_empty}</tbody></table>"
            f"{note}"
            "</section>"
        )
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        "<title>视频标注审核管理报告</title><style>"
        "body{font:16px/1.6 system-ui,sans-serif;max-width:1280px;margin:32px auto;"
        "padding:0 20px;color:#17202a;background:#f6f8fa}"
        "section{background:white;border:1px solid #d9e0e7;border-radius:12px;"
        "padding:20px;margin:24px 0}.cards{display:grid;"
        "grid-template-columns:repeat(auto-fit,"
        "minmax(150px,1fr));gap:12px}.card{background:white;border:1px solid #d9e0e7;"
        "border-radius:10px;padding:14px}.card b{display:block;font-size:24px}"
        "table{border-collapse:collapse;width:100%;margin:8px 0 20px}"
        "th,td{border:1px solid "
        "#d9e0e7;padding:8px;text-align:left}code{background:#eef2f6;padding:2px 6px;"
        "border-radius:4px}.note{color:#52616b;font-size:14px}</style>"
        "<h1>视频标注审核管理报告</h1>"
        f"<p>{escape(report['dataset_id'])}@{escape(report['dataset_version'])}｜"
        f"<code>{escape(report['dataset_hash'])}</code></p>"
        '<div class="cards">'
        f'<div class="card">用例<b>{summary["cases"]}</b></div>'
        f'<div class="card">金标准<b>{summary["gold_cases"]}</b></div>'
        f'<div class="card">开放轮次<b>{summary["open_rounds"]}</b></div>'
        f'<div class="card">提交<b>{summary["submissions"]}</b></div>'
        f'<div class="card">审核者<b>{summary["reviewers"]}</b></div>'
        "</div>" + "".join(sections) + "</html>"
    )


def build_report(
    dataset_dir: str | Path,
    output_dir: str | Path,
    *,
    round_id: str | None = None,
    submissions_dir: str | Path | None = None,
    ledger: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(dataset_dir).resolve()
    raw_output = Path(output_dir)
    _reject_output_links(raw_output)
    output = raw_output.resolve()
    if output.exists() or output.is_symlink():
        raise ReportError("审核报告输出目录已存在，请换一个新目录。")
    output.parent.mkdir(parents=True, exist_ok=True)
    stack = ExitStack()
    temporary = None
    try:
        with cross_process_lock(root / "dataset.json", timeout=10):
            dataset = load_dataset(root)
            base = resolve_submissions_root(root, submissions_dir)
            if round_id is not None:
                row = get_round(root, round_id, submissions_dir=submissions_dir)
                cases_by_id = {case["id"]: case for case in dataset["cases"]}
                case = cases_by_id.get(row["case_id"])
                if case is None:
                    raise ReportError("审核轮次引用的用例不存在。")
                all_rounds = [
                    validate_round_for_reporting(dataset, case, round_id, base)
                ]
                selected_cases = [case]
                round_threshold = all_rounds[0]["min_agreement"]
            else:
                all_rounds = list_rounds(root, submissions_dir=submissions_dir)
                selected_cases = list(dataset["cases"])
                round_threshold = 0.8
            snapshots = _load_snapshots(root, ledger, dataset)
            submissions_by_case = {
                case["id"]: _load_submissions(root, dataset, case, base, round_id)
                for case in selected_cases
            }
        cases = []
        reviewers = set()
        for case in selected_cases:
            reliability = _compute_reliability_loaded(
                dataset,
                case,
                submissions_by_case[case["id"]],
                snapshots,
                [row for row in all_rounds if row["case_id"] == case["id"]],
                round_id,
                min_agreement=round_threshold,
            )
            reviewers.update(row["reviewer_id"] for row in reliability["reviewers"])
            cases.append(
                {
                    "case_id": case["id"],
                    "title": case["annotation"]["title"],
                    "annotation_kind": case["annotation"]["annotation_kind"],
                    "annotation_review": case["annotation"]["review"],
                    "gold_eligible": case["annotation"]["review"]["gold_eligible"],
                    "media_sha256": case["media_sha256"],
                    "events": case["annotation"]["events"],
                    "forbidden_events": case["annotation"]["forbidden_events"],
                    "rounds": [
                        row for row in all_rounds if row["case_id"] == case["id"]
                    ],
                    "submission_count": reliability["submission_count"],
                    "reliability": reliability,
                }
            )
        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "dataset_id": dataset["id"],
            "dataset_version": dataset["version"],
            "dataset_hash": dataset["dataset_hash"],
            "round_id": round_id or "all",
            "summary": {
                "cases": len(cases),
                "gold_cases": sum(1 for case in cases if case["gold_eligible"]),
                "open_rounds": sum(
                    1
                    for case in cases
                    for row in case["rounds"]
                    if row["status"] == "open"
                ),
                "closed_rounds": sum(
                    1
                    for case in cases
                    for row in case["rounds"]
                    if row["status"] == "closed"
                ),
                "submissions": sum(case["submission_count"] for case in cases),
                "reviewers": len(reviewers),
            },
            "cases": cases,
        }
        _reject_output_links(output)
        _reject_output_links(output.parent)
        if output.exists() or output.is_symlink():
            raise ReportError("审核报告输出目录在生成期间已存在。")
        parent_fd = stack.enter_context(_pin_directory(output.parent))
        if os.name == "nt":
            parent_identity = _directory_identity(output.parent)
        else:
            parent_info = os.fstat(parent_fd)
            parent_identity = (parent_info.st_dev, parent_info.st_ino)
        temporary = Path(tempfile.mkdtemp(prefix=output.name + ".", dir=output.parent))
        (temporary / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        (temporary / "index.html").write_text(_render_html(report), encoding="utf-8")
        if os.name == "nt":
            current_parent_identity = _directory_identity(output.parent)
        else:
            current_parent_info = os.fstat(parent_fd)
            current_parent_identity = (
                current_parent_info.st_dev,
                current_parent_info.st_ino,
            )
        if current_parent_identity != parent_identity:
            raise ReportError("审核报告输出父目录在生成期间发生变化。")
        _reject_output_links(output)
        _reject_output_links(output.parent)
        parent_path_info = os.lstat(output.parent)
        if (parent_path_info.st_dev, parent_path_info.st_ino) != parent_identity:
            raise ReportError("审核报告输出父目录在发布前被替换。")
        if output.exists() or output.is_symlink():
            raise ReportError("审核报告输出目录在发布前已存在。")
        _publish_noreplace(temporary, output, parent_fd=parent_fd)
        temporary = None
        return report
    except BaseException:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
        raise
    finally:
        stack.close()
