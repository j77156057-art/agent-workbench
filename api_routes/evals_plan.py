"""评估协议与 Plan 长跑路由。

从 api.py 按域迁出：
- 统一评估协议（/api/evals、/api/evals/datasets、/api/evals/baselines、
  /api/evals/{eval_id} 及其 events）；
- Plan 长跑（/api/plan/start|resume|decide|stop|status|log，仅开发台）。

行为与迁移前逐字一致：路径、方法、请求模型字段、状态码与异常语义不变；
相对注册顺序保持原样（静态路径在前、`{eval_id}` 在后）。`ctx` 即 `api` 模块，
处理器运行期一律经 `ctx.<name>` 动态取用服务、状态与打桩点
（`_ACTIVE_RUN` / `_agent_key` / `_session_lease_path` / `WORKFLOWS` / `LLMClient` 等）。
"""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool


class EvalRequestReq(BaseModel):
    subject_type: str = "golden"
    subject_ref: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    dataset_hash: str = ""
    case_id: str = ""
    subject_snapshot_hash: str = ""
    evaluator_id: str = "rules"
    evaluator_version: str = "1"
    evaluator_kind: str = "rule"
    evaluator_config_hash: str = ""
    baseline_ref: str = ""
    thresholds: dict[str, Any] = Field(default_factory=dict)
    repo_commit: str = ""
    dirty_hash: str = ""
    tool_registry_hash: str = ""
    policy_pack_hash: str = ""
    model: str = ""
    sampling: dict[str, Any] = Field(default_factory=dict)
    prompt_hash: str = ""
    memory_scope: str = ""
    network_mode: str = ""
    sandbox_mode: str = ""
    record: dict[str, Any] = Field(default_factory=dict)
    state: dict[str, Any] = Field(default_factory=dict)
    use_judge: bool = False
    judge_provider: str = ""
    judge_model: str = ""


class PlanStartReq(BaseModel):
    session_id: str = ""
    goal: str = ""
    review_interval_minutes: int = 30
    max_iterations: int = 200


class PlanStopReq(BaseModel):
    session_id: str = ""
    confirm: bool = False


class PlanResumeReq(BaseModel):
    session_id: str = ""


class PlanDecisionReq(BaseModel):
    session_id: str = ""
    approved: bool
    response: str = ""


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def eval_datasets(request: Request):
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        from agent_runtime.workflow_eval import dataset_cases
        golden_count = 0
        try:
            golden_count = len(await run_in_threadpool(ctx._read_json_file, "golden/questions_v2.json"))
        except (OSError, ValueError):
            golden_count = 0
        return {"ok": True, "datasets": [
            {"id": "golden-v2", "kind": "golden", "count": golden_count,
             "baseline": "golden/results_baseline.jsonl"},
            {"id": "docmind-game-workflows", "kind": "workflow",
             "count": len(dataset_cases()), "baseline": ".github/workflow-eval-baseline.json"},
        ]}

    async def eval_baselines(request: Request):
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        return {"ok": True, "baselines": [
            {"id": "golden-v2", "path": "golden/results_baseline.jsonl",
             "exists": os.path.isfile("golden/results_baseline.jsonl")},
            {"id": "docmind-game-workflows", "path": ".github/workflow-eval-baseline.json",
             "exists": os.path.isfile(".github/workflow-eval-baseline.json")},
        ]}

    async def create_eval(req: EvalRequestReq, request: Request):
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        subject_type = str(req.subject_type or "golden").strip().lower()
        if subject_type not in {"golden", "workflow"}:
            return JSONResponse({"ok": False, "error": "subject_type 仅支持 golden/workflow"}, status_code=400)
        if subject_type == "golden" and not req.record:
            return JSONResponse({"ok": False, "error": "golden 评估缺少 record"}, status_code=400)
        if subject_type == "workflow" and not req.state and not req.subject_ref:
            return JSONResponse({"ok": False, "error": "workflow 评估缺少 state 或 subject_ref"}, status_code=400)
        if req.use_judge:
            ctx._require_workbench_surface(request)
        eval_request = ctx.EvalRequest(
            subject_ref=req.subject_ref,
            project_id=ctx._request_project_id() or "",
            project_root=ctx._project_root_or_error() or "",
            dataset_id=(req.dataset_id or (
                req.baseline_ref if req.baseline_ref in {
                    "golden-v2", "docmind-game-workflows"} else "")),
            dataset_version=req.dataset_version,
            dataset_hash=req.dataset_hash,
            case_id=(req.case_id or (
                str((req.record or {}).get("id") or "") if subject_type == "golden"
                else str(req.subject_ref or ""))),
            subject_snapshot_hash=req.subject_snapshot_hash,
            evaluator_id=req.evaluator_id,
            evaluator_version=req.evaluator_version,
            evaluator_kind=req.evaluator_kind,
            evaluator_config_hash=req.evaluator_config_hash,
            baseline_ref=req.baseline_ref,
            thresholds=req.thresholds,
            repo_commit=req.repo_commit,
            dirty_hash=req.dirty_hash,
            tool_registry_hash=ctx.tool_registry_hash(),
            policy_pack_hash=ctx.policy_pack_hash(),
            model=req.model,
            sampling=req.sampling,
            prompt_hash=req.prompt_hash,
            memory_scope=req.memory_scope,
            network_mode=req.network_mode,
            sandbox_mode=req.sandbox_mode,
        )
        try:
            store = ctx.EvalStore()
            if subject_type == "workflow":
                state = req.state or ctx.WORKFLOWS.get(req.subject_ref)
                from api_routes.agent import workflow_belongs_to_project
                if not workflow_belongs_to_project(
                        state, ctx._project_root_or_error() or "", ctx._request_project_id() or ""):
                    return JSONResponse({"ok": False, "error": "workflow 不属于当前项目"}, status_code=404)
                if not eval_request.case_id:
                    eval_request = ctx.replace(
                        eval_request, case_id=str(state.get("workflow_id") or ""))
                baseline, baseline_error = ctx.resolve_baseline(eval_request, store)
                result = await run_in_threadpool(
                    ctx.evaluate_workflow_state, state, eval_request,
                    baseline=baseline, baseline_error=baseline_error)
            else:
                baseline, baseline_error = ctx.resolve_baseline(eval_request, store)
                llm = None
                if req.use_judge:
                    llm = await run_in_threadpool(
                        lambda: ctx.LLMClient(provider=req.judge_provider or None, model=req.judge_model or None))
                result = await run_in_threadpool(
                    ctx.evaluate_legacy_record, req.record, eval_request,
                    llm=llm, use_judge=req.use_judge,
                    baseline=baseline, baseline_error=baseline_error)
            await run_in_threadpool(store.save, result)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"评估失败：{type(exc).__name__}"}, status_code=500)
        return {"ok": True, "result": result.to_dict()}

    async def list_evals(limit: int = 50, request: Request = None):
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        try:
            items = await run_in_threadpool(
                ctx.EvalStore().list, limit=limit, project_id=ctx._request_project_id() or "")
        except Exception:
            return JSONResponse({"ok": False, "error": "评估存储不可用。"}, status_code=503)
        return {"ok": True, "items": items}

    async def get_eval(eval_id: str, request: Request = None):
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        try:
            result = await run_in_threadpool(ctx.EvalStore().get, eval_id)
        except Exception:
            return JSONResponse({"ok": False, "error": "评估存储不可用。"}, status_code=503)
        if result is None or not ctx._eval_project_matches(result):
            return JSONResponse({"ok": False, "error": "评估不存在。"}, status_code=404)
        return {"ok": True, "result": result.to_dict()}

    async def get_eval_events(eval_id: str, after: int = 0, request: Request = None):
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        try:
            result = await run_in_threadpool(ctx.EvalStore().get, eval_id)
        except Exception:
            return JSONResponse({"ok": False, "error": "评估存储不可用。"}, status_code=503)
        if result is None or not ctx._eval_project_matches(result):
            return JSONResponse({"ok": False, "error": "评估不存在。"}, status_code=404)
        events = [event for event in result.events if int(event.get("seq") or 0) > max(0, int(after or 0))]
        return {"ok": True, "eval_id": eval_id, "events": events,
                "last_event_seq": len(result.events), "status": result.status}

    async def plan_start_ep(req: PlanStartReq, request: Request):
        ctx._require_workbench_surface(request)
        if not ctx.get_memory_v2():
            raise HTTPException(status_code=409, detail="Plan 长跑依赖分层记忆 v2")
        session_id = str(req.session_id or "").strip()
        if not session_id:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        project = ctx._request_project_id() or (ctx.projects.current_project_id() or "default")
        key = ctx._agent_key(session_id, ctx._ctx_project_id() or None)
        active_run = ctx._ACTIVE_RUN.get(key)
        if active_run is not None and active_run.get("thread") is not None and active_run["thread"].is_alive():
            raise HTTPException(status_code=409, detail="该会话正在执行普通回合，不能同时启动 Plan")
        from agent_runtime import plan_runner
        if plan_runner.is_active(project, session_id):
            raise HTTPException(status_code=409, detail="该会话已有 Plan 在运行")
        selected = ctx._agent_for(session_id, project)
        llm = getattr(selected, "llm", None)
        if callable(getattr(llm, "clone", None)):
            try:
                llm = llm.clone()
            except Exception:  # noqa: BLE001
                pass
        code_root = ""
        try:
            code_root = (ctx.projects.get_project(project) or {}).get("root") or ""
        except Exception:  # noqa: BLE001
            pass
        result = plan_runner.start(
            project, session_id, req.goal, llm=llm, code_root=code_root,
            review_interval_minutes=req.review_interval_minutes,
            max_iterations=req.max_iterations,
            session_lease_path=str(ctx._session_lease_path(key)))
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error") or "启动失败")
        return result

    async def plan_resume_ep(req: PlanResumeReq, request: Request):
        ctx._require_workbench_surface(request)
        if not ctx.get_memory_v2():
            raise HTTPException(status_code=409, detail="Plan 长跑依赖分层记忆 v2")
        session_id = str(req.session_id or "").strip()
        if not session_id:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        project = ctx._request_project_id() or (ctx.projects.current_project_id() or "default")
        key = ctx._agent_key(session_id, ctx._ctx_project_id() or None)
        active_run = ctx._ACTIVE_RUN.get(key)
        if active_run is not None and active_run.get("thread") is not None and active_run["thread"].is_alive():
            raise HTTPException(status_code=409, detail="该会话正在执行普通回合，不能同时恢复 Plan")
        from agent_runtime import plan_runner
        if plan_runner.is_active(project, session_id):
            raise HTTPException(status_code=409, detail="该会话已有 Plan 在运行")
        selected = ctx._agent_for(session_id, project)
        llm = getattr(selected, "llm", None)
        if callable(getattr(llm, "clone", None)):
            try:
                llm = llm.clone()
            except Exception:  # noqa: BLE001
                pass
        try:
            code_root = (ctx.projects.get_project(project) or {}).get("root") or ""
        except Exception:  # noqa: BLE001
            code_root = ""
        result = plan_runner.resume(project, session_id, llm=llm, code_root=code_root,
                                    session_lease_path=str(ctx._session_lease_path(key)))
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error") or "恢复失败")
        return result

    async def plan_decide_ep(req: PlanDecisionReq, request: Request):
        ctx._require_workbench_surface(request)
        if not ctx.get_memory_v2():
            raise HTTPException(status_code=409, detail="Plan 长跑依赖分层记忆 v2")
        session_id = str(req.session_id or "").strip()
        if not session_id:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        project = ctx._request_project_id() or (ctx.projects.current_project_id() or "default")
        key = ctx._agent_key(session_id, ctx._ctx_project_id() or None)
        active_run = ctx._ACTIVE_RUN.get(key)
        if active_run is not None and active_run.get("thread") is not None and active_run["thread"].is_alive():
            raise HTTPException(status_code=409, detail="该会话正在执行普通回合，不能同时处理 Plan 审批")
        from agent_runtime import plan_runner
        selected = ctx._agent_for(session_id, project)
        llm = getattr(selected, "llm", None)
        if callable(getattr(llm, "clone", None)):
            try:
                llm = llm.clone()
            except Exception:
                llm = getattr(selected, "llm", None)
        try:
            code_root = (ctx.projects.get_project(project) or {}).get("root") or ""
        except Exception:  # noqa: BLE001
            code_root = ""
        result = plan_runner.decide(
            project, session_id, approved=bool(req.approved),
            response=str(req.response or ""), llm=llm, code_root=code_root,
            session_lease_path=str(ctx._session_lease_path(key)))
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error") or "审批失败")
        return result

    async def plan_stop_ep(req: PlanStopReq, request: Request):
        ctx._require_workbench_surface(request)
        session_id = str(req.session_id or "").strip()
        if not session_id:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        if not req.confirm:
            raise HTTPException(status_code=400, detail="需要 confirm=true 才能停止 Plan")
        project = ctx._request_project_id() or (ctx.projects.current_project_id() or "default")
        from agent_runtime import plan_runner
        result = plan_runner.stop(project, session_id, by="user")
        if not result.get("ok"):
            raise HTTPException(status_code=404, detail=result.get("error") or "没有 Plan 记录")
        return result

    async def plan_status_ep(session_id: str = "", request: Request = None):
        ctx._require_workbench_surface(request)
        project = ctx._request_project_id() or (ctx.projects.current_project_id() or "default")
        from agent_runtime import plan_runner
        key = ctx._agent_key(session_id, ctx._ctx_project_id() or None)
        return plan_runner.status(
            project, session_id, session_lease_path=str(ctx._session_lease_path(key)))

    async def plan_log_ep(session_id: str = "", limit: int = 200, request: Request = None):
        ctx._require_workbench_surface(request)
        project = ctx._request_project_id() or (ctx.projects.current_project_id() or "default")
        from agent_runtime import plan_log
        return {"ok": True, "session_id": session_id,
                "items": plan_log.rows(project, session_id, limit=max(1, min(500, limit)))}

    return {
        "eval_datasets": eval_datasets,
        "eval_baselines": eval_baselines,
        "create_eval": create_eval,
        "list_evals": list_evals,
        "get_eval": get_eval,
        "get_eval_events": get_eval_events,
        "plan_start_ep": plan_start_ep,
        "plan_resume_ep": plan_resume_ep,
        "plan_decide_ep": plan_decide_ep,
        "plan_stop_ep": plan_stop_ep,
        "plan_status_ep": plan_status_ep,
        "plan_log_ep": plan_log_ep,
    }


# 与原 api.py 中的相对注册顺序一致（静态路径在前，{eval_id} 在后）。
_ROUTES = [
    ("/api/evals/datasets", "GET", "eval_datasets"),
    ("/api/evals/baselines", "GET", "eval_baselines"),
    ("/api/evals", "POST", "create_eval"),
    ("/api/evals", "GET", "list_evals"),
    ("/api/evals/{eval_id}", "GET", "get_eval"),
    ("/api/evals/{eval_id}/events", "GET", "get_eval_events"),
    ("/api/plan/start", "POST", "plan_start_ep"),
    ("/api/plan/resume", "POST", "plan_resume_ep"),
    ("/api/plan/decide", "POST", "plan_decide_ep"),
    ("/api/plan/stop", "POST", "plan_stop_ep"),
    ("/api/plan/status", "GET", "plan_status_ep"),
    ("/api/plan/log", "GET", "plan_log_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配评估与 Plan 路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["evals"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "EvalRequestReq",
    "PlanDecisionReq",
    "PlanResumeReq",
    "PlanStartReq",
    "PlanStopReq",
    "build_router",
    "make_handlers",
]
