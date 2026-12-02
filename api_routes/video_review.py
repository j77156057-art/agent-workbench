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

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from agent_runtime import (
    video_annotation_review as annotation_review,
    video_review_agreement as agreement,
    video_review_reliability as reliability,
    video_review_rounds as rounds,
)
from agent_runtime.video_event_benchmark import load_dataset

REVIEW_DIR = ".docmind/video-review"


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


def build_router(ctx) -> APIRouter:
    router = APIRouter(prefix="/api/video-review", tags=["video-review"])

    @router.get("/cases")
    async def list_cases():
        root = _review_root(ctx)
        try:
            return await run_in_threadpool(annotation_review.list_reviews, root)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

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

    return router


__all__ = ["build_router"]
