"""跨域杂项路由：存活探针 / 待确认队列 / PTC 桥接写 / trace / 代码根状态 / 编排。

从 api.py 迁出 15 条不属于单一业务域的端点。行为与迁移前逐字一致：
路径、方法、请求模型字段、状态码不变；相对注册顺序保持原样。

`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`_agent_for` / `list_pending_edits` / `bridge_write_context` / `agent_trace` /
`orchestration` 等），保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class PendingId(BaseModel):
    id: str


class BridgeWriteReq(BaseModel):
    id: str
    session: str = ""


class OrchestrateReq(BaseModel):
    tasks: list = []
    synth: bool = True
    replan: bool = True
    max_replans: int = -1
    max_parallel: int = 0


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def trace_ep(limit: int = 50):
        """逐轮 trace 账本：最近 limit 条回合记录 + 全局聚合（token/延迟/中止/错误）。"""
        lim = max(1, min(int(limit or 50), 1000))
        return {"ok": True, "items": ctx.agent_trace.recent(lim),
                "summary": ctx.agent_trace.summary()}

    async def trace_clear_ep():
        return {"ok": ctx.agent_trace.clear()}

    async def code_root_status_ep():
        """【只读】当前代码根 + 它与当前项目 root 是否一致（治标第二件）。

        `docs/known-defect-code-root-scope-too-coarse.md` §5 要求"让人能发现自己
        搜错地方"。`/api/config` 只给一个 `code_root`，看不出它是不是**全局残留**；
        这里补上三层来源与一致性判断，前端据此在界面上标出来。

        三层（与 `config.get_runtime` 的优先级一致）：
            会话级 > 请求上下文（按项目） > 全局顶层

        只读，不改任何状态；任何一步读不到都如实回报，不猜。
        """
        from config import (get_runtime, _CTX_SESSION_CODE_ROOT, _CTX_CODE_ROOT,
                            _RUNTIME)
        import projects

        sess = str(_CTX_SESSION_CODE_ROOT.get() or "").strip()
        ctx_root = str(_CTX_CODE_ROOT.get() or "").strip()
        # ⚠⚠ **真顶层必须读 `_RUNTIME`**，不能用 `get_runtime_excluding_session`。
        # 后者在请求上下文存在时返回的是**上下文值**（它的语义就是"不含会话级、
        # 仍含项目级"），于是"全局残留"永远测不出来 —— 实测 TestClient 走中间件时
        # 它返回项目 root，而 `_RUNTIME["code_root"]` 才是真正的全局那个值。
        top = str(_RUNTIME.get("code_root") or "").strip()
        effective = str(get_runtime("code_root") or "").strip()

        pid = ctx._request_project_id() or ""
        proot = ""
        if pid:
            proot = str((projects.get_project(pid) or {}).get("root") or "").strip()

        # 哪一层最终说了算
        if sess:
            source = "session"
        elif ctx_root:
            source = "project_context"
        else:
            source = "global"

        # 顶层与项目不一致 = 全局残留的形状（治标要响一声的就是这个）
        mismatch = bool(top and proot and top != proot)

        return {
            "ok": True,
            "effective": effective,
            "source": source,
            "layers": {"session": sess, "project_context": ctx_root, "global": top},
            "project_id": pid,
            "project_root": proot,
            # 顶层与项目不一致时为 True —— 前端据此提示"检索可能跑在旧目录"
            "mismatch_top_vs_project": mismatch,
            # 不一致时给出建议值（以项目为准），但**不自动改**：那是显式动作
            "suggested": proot or "",
            "reconcile_available": bool(proot),
            "hint": ("顶层 code_root 与当前项目不一致；按 docs/known-defect-"
                     "code-root-scope-too-coarse.md §5，以项目为准。"
                     if mismatch else ""),
        }

    async def orchestrate_ep(req: OrchestrateReq):
        """多代理编排：按任务图并行调度受限子代理，返回结构化结果。

        含 waves / 各任务结论 / merged 合成 / replans 重规划次数。
        同会话、同项目、未扩权且未超限的直接子任务同步执行并返回 ok/failed；
        高风险任务返回 pending 和 plan_id，任务图与各节点结果持久化到 .docmind/orchestrations。
        批准后按节点恢复，已完成节点不重跑；全部结束后重新汇总和合成。
        拒绝分支的下游标记 skipped；GET /api/orchestrate/{plan_id} 可读取恢复进度与最终报告。
        `replan=True`（默认）时任务失败会自动追加补救任务（受 `max_replans` 限制）。
        """
        a = ctx._agent_for(req.session_id or "default")
        rep = await run_in_threadpool(
            a.orchestrate, {"tasks": req.tasks}, req.synth,
            (req.max_parallel or None), None, req.replan,
            (None if req.max_replans < 0 else req.max_replans),
        )
        return {"ok": bool(rep.get("ok")), "plan_id": rep.get("plan_id", ""),
                "final": bool(rep.get("final", True)), "report": rep}

    async def orchestrate_status_ep(plan_id: str):
        """读取持久化 DAG；进程重启后也可恢复同一最终报告。"""
        from agent_runtime import orchestration
        record = await run_in_threadpool(orchestration.get, plan_id)
        if record is None:
            return JSONResponse({"ok": False, "error": "未找到编排计划"}, status_code=404)
        report = record.get("report") or {"tasks": record.get("tasks") or [],
                                          "results": record.get("results") or {}}
        return {"ok": bool(report.get("ok")), "plan_id": plan_id,
                "status": record.get("status"), "final": bool(record.get("final")),
                "report": report}

    async def pending_edits():
        return {"pending": ctx.list_pending_edits(), "edit_confirm": ctx.edit_confirm_enabled()}

    async def pending_execs():
        return {"pending": ctx.list_pending_execs(), "exec_approval": ctx.exec_approval_enabled()}

    async def health_ep():
        """纯存活探针：只回答「后端进程是否在」，绝不探测 Ollama。

        前端 probeBackend（2.5s 超时）与桌面启动器的就绪等待都打这个端点。
        历史上这里同步调用 check_ollama，而 Ollama 未运行时在部分 Windows
        环境里连「连接被拒绝」都要 1~4 秒，探针超时后前端误判后端离线、
        退化成示例演示模式——用户体感就是「必须先启动 Ollama 才能打开页面」。
        Ollama 可达性/模型就绪状态请走 /api/config（ollama_status）或
        GET /api/ollama/probe。
        """
        return {"ok": True, "service": "docmind"}

    async def confirm_edit(req: PendingId):
        ok, msg = ctx.apply_pending_edit(req.id)
        return {"ok": ok, "message": msg}

    async def reject_edit(req: PendingId):
        removed = ctx.drop_pending_edit(req.id)
        return {"ok": removed, "message": "已拒绝并丢弃该修改。" if removed else f"未找到待确认修改 #{req.id}。"}

    async def confirm_exec(req: PendingId):
        ok, msg = ctx.apply_pending_exec(req.id)
        return {"ok": ok, "message": msg}

    async def reject_exec_ep(req: PendingId):
        removed = ctx.drop_pending_exec(req.id)
        return {"ok": removed, "message": "已拒绝并丢弃该待执行代码。" if removed else f"未找到待确认执行 #{req.id}。"}

    async def bridge_writes_ep(session: str = ""):
        _sid = (session or "").strip() or "default"
        _pid = ctx._request_project_id() or ""
        return {"pending": ctx.list_bridge_writes(_sid, project_id=_pid),
                "write_bridge": bool(ctx._ptc_bridge_write_enabled())}

    async def confirm_bridge_write_ep(req: BridgeWriteReq):
        _sid = (req.session or "").strip() or "default"
        _pid = ctx._request_project_id() or ""
        agent = ctx._agent_for(_sid, _pid)
        try:
            ok, msg = agent.ptc_bridge_write_confirm(req.id, _sid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "桥接写确认异常：%s（未确认成功）。" % type(e).__name__}
        ctx.logger.info("ptc_bridge_write confirm session=%s pid=%s ok=%s", _sid, req.id, bool(ok))
        return {"ok": bool(ok), "message": msg}

    async def reject_bridge_write_ep(req: BridgeWriteReq):
        _sid = (req.session or "").strip() or "default"
        _pid = ctx._request_project_id() or ""
        owner = ctx.bridge_write_context(req.id, session_id=_sid, project_id=_pid)
        removed = ctx.reject_bridge_write(req.id, session_id=_sid, project_id=_pid)
        if removed and owner and owner.get("run_id"):
            if ctx.pending_bridge_write_count(owner["run_id"], owner.get("session"), _pid) == 0:
                try:
                    store = ctx.RunStore()
                    settled = store.settle_turn_if_inactive(
                        owner["run_id"],
                        outcome=("completed" if ctx.bridge_write_run_passed(
                            owner["run_id"]) else "failed"))
                    if settled:
                        ctx.clear_bridge_write_outcomes(owner["run_id"])
                except Exception:
                    pass
        ctx.logger.info("ptc_bridge_write reject session=%s pid=%s removed=%s", _sid, req.id, bool(removed))
        return {"ok": removed,
                "message": "已拒绝并丢弃该待确认写。" if removed else f"未找到待确认写 #{req.id}（或不属于本会话）。"}

    return {
        "trace_ep": trace_ep,
        "trace_clear_ep": trace_clear_ep,
        "code_root_status_ep": code_root_status_ep,
        "orchestrate_ep": orchestrate_ep,
        "orchestrate_status_ep": orchestrate_status_ep,
        "pending_edits": pending_edits,
        "pending_execs": pending_execs,
        "health_ep": health_ep,
        "confirm_edit": confirm_edit,
        "reject_edit": reject_edit,
        "confirm_exec": confirm_exec,
        "reject_exec_ep": reject_exec_ep,
        "bridge_writes_ep": bridge_writes_ep,
        "confirm_bridge_write_ep": confirm_bridge_write_ep,
        "reject_bridge_write_ep": reject_bridge_write_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/trace", "GET", "trace_ep"),
    ("/api/trace/clear", "POST", "trace_clear_ep"),
    ("/api/code_root_status", "GET", "code_root_status_ep"),
    ("/api/orchestrate", "POST", "orchestrate_ep"),
    ("/api/orchestrate/{plan_id}", "GET", "orchestrate_status_ep"),
    ("/api/pending_edits", "GET", "pending_edits"),
    ("/api/pending_execs", "GET", "pending_execs"),
    ("/api/health", "GET", "health_ep"),
    ("/api/confirm_edit", "POST", "confirm_edit"),
    ("/api/reject_edit", "POST", "reject_edit"),
    ("/api/confirm_exec", "POST", "confirm_exec"),
    ("/api/reject_exec", "POST", "reject_exec_ep"),
    ("/api/bridge_writes", "GET", "bridge_writes_ep"),
    ("/api/confirm_bridge_write", "POST", "confirm_bridge_write_ep"),
    ("/api/reject_bridge_write", "POST", "reject_bridge_write_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配杂项路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["misc"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "BridgeWriteReq",
    "OrchestrateReq",
    "PendingId",
    "build_router",
    "make_handlers",
]
