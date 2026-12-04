"""视频事件标注审核的网页入口：看板与审核投票。

数据集固定在当前项目的 ``.docmind/video-review`` 目录（含 ``dataset.json``）。
所有端点都把数据集路径限定在该固定目录下，不接受任意外部路径，避免越权读取
或写入项目外的文件。

读端点：用例审核状态、多审核员一致率、审核员可靠性、轮次列表。
写端点：提交独立投票、创建/关闭轮次——均要求 ``X-DocMind-Surface: workbench``，
与 Plan 长跑同一写门；审核员标识由请求体声明，不替代身份认证（金标准门验证的
是审核记录、内容绑定与流程一致性，而不是操作者真实身份）。
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from agent_runtime import (
    video_annotation_review as annotation_review,
    video_dataset_lint as dataset_lint,
    video_review_agreement as agreement,
    video_review_export as export,
    video_review_packet as packet,
    video_review_reliability as reliability,
    video_review_report as report_builder,
    video_review_rounds as rounds,
)
from agent_runtime.video_event_benchmark import load_dataset

REVIEW_DIR = ".docmind/video-review"
BUNDLE_DIR = "audit-bundles"
REPORT_DIR = "reports"


def _review_root(ctx) -> Path:
    try:
        project_root = ctx._project_root_or_error()
    except Exception:  # noqa: BLE001 - 无项目时视为未就绪
        raise HTTPException(status_code=409, detail="未选择项目，无法定位审核数据集。")
    if not project_root:
        raise HTTPException(status_code=409, detail="未选择项目，无法定位审核数据集。")
    root = (Path(project_root) / REVIEW_DIR).resolve()
    project = Path(project_root).resolve()
    if not root.is_relative_to(project):
        raise HTTPException(status_code=400, detail="审核数据集目录越出项目根。")
    if not (root / "dataset.json").is_file():
        raise HTTPException(
            status_code=404,
            detail=f"项目内没有审核数据集：{REVIEW_DIR}/dataset.json。",
        )
    return root


def _require_surface(request: Request) -> None:
    if (
        str(request.headers.get("x-docmind-surface") or "").strip().lower()
        != "workbench"
    ):
        raise HTTPException(status_code=403, detail="审核写操作只在开发台开放")


_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")


def _bundle_dir(root: Path) -> Path:
    """审计包固定存放在数据集内的 audit-bundles/，不接收客户端任意路径。"""
    target = (root / BUNDLE_DIR).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=400, detail="审计包目录越出数据集根。")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _bundle_path(root: Path, name: str) -> Path:
    """把客户端给的名字归到 audit-bundles/ 下的单个 .zip，拒绝路径穿越。"""
    if not _SAFE_NAME.match(name or ""):
        raise HTTPException(status_code=400, detail="审计包名非法。")
    path = (_bundle_dir(root) / f"{name}.zip").resolve()
    if not path.is_relative_to(_bundle_dir(root)) or not path.is_file():
        raise HTTPException(status_code=404, detail="审计包不存在。")
    return path


def _new_output_path(root: Path, prefix: str, suffix: str) -> Path:
    """服务端生成不冲突的输出路径（时间戳 + 序号），不接受客户端路径。"""
    base = _bundle_dir(root)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    for index in range(1000):
        candidate = base / f"{prefix}-{stamp}-{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise HTTPException(status_code=409, detail="输出路径分配失败，请稍后重试。")


def _report_dir(root: Path) -> Path:
    """审核报告固定存放在数据集内 reports/，不接收客户端任意路径。"""
    target = (root / REPORT_DIR).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=400, detail="报告目录越出数据集根。")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _report_path(root: Path, name: str) -> Path:
    """把客户端给的名字归到 reports/ 下的单个报告目录，拒绝路径穿越。"""
    if not _SAFE_NAME.match(name or ""):
        raise HTTPException(status_code=400, detail="报告名非法。")
    base = _report_dir(root)
    path = (base / name).resolve()
    if not path.is_relative_to(base) or not path.is_dir():
        raise HTTPException(status_code=404, detail="报告不存在。")
    return path


def _new_report_dir(root: Path) -> Path:
    """服务端生成不冲突的报告目录（时间戳 + 序号）。"""
    base = _report_dir(root)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    for index in range(1000):
        candidate = base / f"report-{stamp}-{index}"
        if not candidate.exists():
            return candidate
    raise HTTPException(status_code=409, detail="报告目录分配失败，请稍后重试。")


MAX_PREVIEW_FRAMES = 24


def _case_frames(root: Path, case_id: str, max_frames: int) -> dict[str, Any]:
    """按事件时间点抽取用例关键帧，返回 Base64 JPEG，供审核时对照画面。

    复用证据包的抽帧口径（_extract_frames_from_path 自带媒体哈希校验），
    避免另造一套与被审内容不一致的取帧逻辑。事件过多超出帧上限时，
    退化为「每个事件只取时间点一帧（不取前后边界）」，仍保留首尾——
    保证密集事件的用例也能拿到画面，而不是整段空手而归。
    """
    import base64
    import io

    dataset = load_dataset(root)
    case = next((row for row in dataset["cases"] if row["id"] == case_id), None)
    if case is None:
        raise ValueError(f"数据集中不存在用例 {case_id}。")
    annotation = case["annotation"]
    media_path = Path(case["media_path"])
    media_sha256 = case["media_sha256"]
    try:
        frames, info = packet._extract_frames_from_path(
            media_path, annotation, max_frames, media_sha256
        )
    except packet.PacketError as exc:
        # 仅在「超过帧上限」时降采样重试；其它抽帧失败照旧上报。
        if "超过上限" not in str(exc):
            raise
        # 把每个事件的容差置 0 → _frame_plan 只生成事件时间点帧（无前后边界）。
        # 媒体哈希校验用的是 media_sha256，与标注容差无关，降采样不破坏绑定。
        dense = dict(annotation)
        dense["events"] = [
            {**event, "tolerance_s": 0.0} for event in annotation.get("events", [])
        ]
        try:
            frames, info = packet._extract_frames_from_path(
                media_path, dense, max_frames, media_sha256
            )
        except packet.PacketError as exc2:
            # 事件绝对数量太多（降采样后事件+首尾仍超上限）：再从事件里按时间
            # 均匀挑选 max_frames-2 个（保留首尾两帧），保证仍能拿到画面分布，
            # 而不是整段空手。被跳过的中间事件不丢——它们在事件一致率区仍逐条列出。
            if "超过上限" not in str(exc2):
                raise
            events = sorted(
                annotation.get("events", []),
                key=lambda e: float(e["timestamp_s"]),
            )
            budget = max(1, max_frames - 2)
            if len(events) > budget:
                step = len(events) / budget
                picked = [events[int(i * step)] for i in range(budget)]
            else:
                picked = events
            thinned = dict(annotation)
            thinned["events"] = [
                {**event, "tolerance_s": 0.0} for event in picked
            ]
            frames, info = packet._extract_frames_from_path(
                media_path, thinned, max_frames, media_sha256
            )
    encoded = []
    for frame in frames:
        buf = io.BytesIO()
        frame["image"].save(buf, format="JPEG", quality=82, optimize=True)
        encoded.append(
            {
                "requested_s": frame["requested_s"],
                "actual_s": frame["actual_s"],
                "labels": frame["labels"],
                "image_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
            }
        )
    return {
        "ok": True,
        "case_id": case_id,
        "duration_s": info.get("duration_s"),
        "frames": encoded,
    }


class Ballot(BaseModel):
    case_id: str = Field(min_length=1, max_length=120)
    reviewer_id: str = Field(min_length=1, max_length=120)
    decision: str = "approve"
    events: list[dict[str, Any]]
    forbidden_events: list[str] | None = None
    notes: str = ""
    round_id: str | None = None


def _build_ballot(root: Path, body: Ballot) -> dict[str, Any]:
    """服务端从数据集补齐绑定字段，浏览器只需给出逐事件判断。

    数据集身份、媒体哈希与标注内容哈希由当前数据集计算，避免浏览器伪造或
    计算错误；禁止事件未显式提供时回填当前标注的禁止事件（不默认清空），
    审核员标识仍由请求声明（非身份认证）。
    """
    dataset = load_dataset(root)
    case = next((row for row in dataset["cases"] if row["id"] == body.case_id), None)
    if case is None:
        raise ValueError(f"数据集中不存在用例 {body.case_id}。")
    forbidden = body.forbidden_events
    if forbidden is None:
        forbidden = list(case["annotation"].get("forbidden_events") or [])
    return {
        "schema_version": agreement.SUBMISSION_SCHEMA_VERSION,
        "dataset_id": dataset["id"],
        "dataset_version": dataset["version"],
        "dataset_hash": dataset["dataset_hash"],
        "case_id": case["id"],
        "media_sha256": case["media_sha256"],
        "annotation_content_sha256": case["annotation"]["review"]["content_sha256"],
        "reviewer_id": body.reviewer_id,
        "submitted_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "decision": body.decision,
        "events": body.events,
        "forbidden_events": forbidden,
        "notes": body.notes,
    }


class RoundRequest(BaseModel):
    case_id: str
    reviewers: list[str]
    min_reviewers: int = 2
    min_agreement: float = 0.8
    created_by: str = ""
    round_id: str | None = None


class AdjudicationRequest(BaseModel):
    min_reviewers: int = 2
    min_agreement: float = 0.8
    round_id: str | None = None


def build_router(ctx) -> APIRouter:
    router = APIRouter(prefix="/api/video-review", tags=["video-review"])

    @router.get("/cases")
    async def list_cases():
        root = _review_root(ctx)
        try:
            return await run_in_threadpool(annotation_review.list_reviews, root)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @router.get("/cases/{case_id}/frames")
    async def case_frames(case_id: str, max_frames: int = MAX_PREVIEW_FRAMES):
        root = _review_root(ctx)
        if (
            isinstance(max_frames, bool)
            or not 1 <= max_frames <= MAX_PREVIEW_FRAMES
        ):
            return JSONResponse(
                {"ok": False, "error": f"max_frames 必须在 1 到 {MAX_PREVIEW_FRAMES} 之间。"},
                status_code=400,
            )
        try:
            return await run_in_threadpool(_case_frames, root, case_id, max_frames)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except packet.PacketError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)

    @router.get("/agreement/{case_id}")
    async def case_agreement(case_id: str, round_id: str | None = None):
        root = _review_root(ctx)
        try:
            return await run_in_threadpool(
                agreement.compute_agreement, root, case_id, round_id=round_id
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @router.get("/reliability/{case_id}")
    async def case_reliability(case_id: str, round_id: str | None = None):
        root = _review_root(ctx)
        try:
            return await run_in_threadpool(
                reliability.compute_reliability, root, case_id, round_id=round_id
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @router.get("/rounds")
    async def list_rounds(case_id: str | None = None):
        root = _review_root(ctx)
        try:
            rows = await run_in_threadpool(rounds.list_rounds, root, case_id=case_id)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "rounds": rows}

    @router.post("/ballots")
    async def submit_ballot(request: Request, body: Ballot):
        _require_surface(request)
        root = _review_root(ctx)
        try:
            payload = await run_in_threadpool(_build_ballot, root, body)
            record = await run_in_threadpool(
                agreement.submit_review,
                root,
                body.case_id,
                payload,
                round_id=body.round_id,
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "ballot": record}

    @router.post("/rounds")
    async def create_round(request: Request, body: RoundRequest):
        _require_surface(request)
        root = _review_root(ctx)
        try:
            created = await run_in_threadpool(
                rounds.create_round,
                root,
                body.case_id,
                body.reviewers,
                min_reviewers=body.min_reviewers,
                min_agreement=body.min_agreement,
                created_by=body.created_by,
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "round": created}

    @router.post("/rounds/{round_id}/close")
    async def close_round(request: Request, round_id: str):
        _require_surface(request)
        root = _review_root(ctx)
        try:
            closed = await run_in_threadpool(rounds.close_round, root, round_id)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "round": closed}

    @router.get("/lint")
    async def dataset_lint_report():
        root = _review_root(ctx)
        try:
            dataset = await run_in_threadpool(load_dataset, root)
            result = await run_in_threadpool(dataset_lint.audit_dataset, dataset)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "lint": result}

    @router.get("/adjudication/{case_id}")
    async def preview_adjudication(
        case_id: str,
        min_reviewers: int = 2,
        min_agreement: float = 0.8,
        round_id: str | None = None,
    ):
        root = _review_root(ctx)
        try:
            result = await run_in_threadpool(
                agreement.build_adjudication,
                root,
                case_id,
                min_reviewers=min_reviewers,
                min_agreement=min_agreement,
                round_id=round_id,
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "adjudication": result}

    @router.post("/adjudication/{case_id}/apply")
    async def apply_adjudication_ep(
        request: Request, case_id: str, body: AdjudicationRequest
    ):
        _require_surface(request)
        root = _review_root(ctx)
        try:
            result = await run_in_threadpool(
                annotation_review.apply_adjudication,
                root,
                case_id,
                min_reviewers=body.min_reviewers,
                min_agreement=body.min_agreement,
                round_id=body.round_id,
            )
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "applied": result}

    @router.get("/bundles")
    async def list_bundles():
        root = _review_root(ctx)
        base = _bundle_dir(root)
        items = sorted(
            (
                {"name": path.stem, "bytes": path.stat().st_size}
                for path in base.glob("*.zip")
                if path.is_file()
            ),
            key=lambda row: row["name"],
            reverse=True,
        )
        return {"ok": True, "bundles": items}

    @router.post("/bundles")
    async def export_bundle(request: Request):
        _require_surface(request)
        root = _review_root(ctx)
        output = _new_output_path(root, "audit-bundle", ".zip")
        try:
            result = await run_in_threadpool(export.build_bundle, root, output)
        except ValueError as exc:
            try:
                output.unlink()
            except OSError:
                pass
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {
            "ok": True,
            "bundle": {
                "name": output.stem,
                "path": result["path"],
                "sha256": result["sha256"],
                "summary": result.get("summary"),
            },
        }

    @router.post("/bundles/{name}/verify")
    async def verify_bundle_ep(request: Request, name: str):
        _require_surface(request)
        root = _review_root(ctx)
        path = _bundle_path(root, name)
        try:
            result = await run_in_threadpool(export.verify_bundle, path)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "verify": result}

    @router.post("/bundles/{name}/import")
    async def import_bundle_ep(request: Request, name: str):
        _require_surface(request)
        root = _review_root(ctx)
        path = _bundle_path(root, name)
        output = _new_output_path(root, f"{name}-restored", "")
        try:
            result = await run_in_threadpool(export.import_bundle, path, output)
        except ValueError as exc:
            # import_bundle 失败时自己清理临时目录，这里只清理可能出现的空输出目录。
            shutil.rmtree(output, ignore_errors=True)
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {
            "ok": True,
            "imported": {
                "name": output.name,
                "path": str(output),
                "result": result,
            },
        }

    @router.get("/reports")
    async def list_reports():
        root = _review_root(ctx)
        base = _report_dir(root)
        items = sorted(
            (
                {"name": path.name, "has_html": (path / "index.html").is_file()}
                for path in base.iterdir()
                if path.is_dir() and (path / "report.json").is_file()
            ),
            key=lambda row: row["name"],
            reverse=True,
        )
        return {"ok": True, "reports": items}

    @router.post("/reports")
    async def create_report(request: Request, round_id: str | None = None):
        _require_surface(request)
        root = _review_root(ctx)
        output = _new_report_dir(root)
        try:
            result = await run_in_threadpool(
                report_builder.build_report, root, output, round_id=round_id
            )
        except ValueError as exc:
            shutil.rmtree(output, ignore_errors=True)
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {
            "ok": True,
            "report": {
                "name": output.name,
                "dataset_id": result.get("dataset_id"),
                "dataset_version": result.get("dataset_version"),
                "cases": len(result.get("cases") or []),
                "summary": result.get("summary"),
            },
        }

    @router.get("/reports/{name}")
    async def report_json(name: str):
        root = _review_root(ctx)
        path = _report_path(root, name)
        report_file = path / "report.json"
        try:
            return JSONResponse(json.loads(report_file.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            return JSONResponse(
                {"ok": False, "error": "报告 JSON 读取失败。"}, status_code=500
            )

    @router.get("/reports/{name}/html")
    async def report_html(name: str):
        root = _review_root(ctx)
        path = _report_path(root, name)
        html_file = path / "index.html"
        if not html_file.is_file():
            raise HTTPException(status_code=404, detail="报告没有 HTML 视图。")
        try:
            content = html_file.read_text(encoding="utf-8")
        except OSError:
            return JSONResponse(
                {"ok": False, "error": "报告 HTML 读取失败。"}, status_code=500
            )
        return Response(content=content, media_type="text/html; charset=utf-8")

    return router


__all__ = ["build_router"]
