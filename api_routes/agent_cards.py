"""Agent 卡片墙 / 档案 / 反馈 / 代码库重置：收尾的一组只读与重置端点。

从 api.py 迁出 13 条路由（顺序与原文件一致）：
- `/api/agent/delegations`、`/api/agent/delegations/{node_id}/decision`：子代理委派树与裁决；
- `/api/agents`、`/api/agents/{agent_id}/conversation|memory|usage`：花名册 / 对话 / 记忆 / 用量；
- `/api/agent/task-assistant`：任务助手；
- `/api/agent/profile` GET/PATCH、`/api/agent/profile/learned/clear`：用户档案与「学到的习惯」；
- `/api/feedback/task` GET/POST：任务级星级反馈（记忆 v2 外部信号）；
- `/api/reset_code`：清空代码集合与代码库指针。

行为与迁移前逐字一致：路径、方法、状态码、请求/响应结构不变。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`_agent_for` / `_request_project_id` / `_memory_body` / `get_memory_v2` /
`projects` / `reset_collection` / `_SESSION_AGENTS` 等），
保证测试对 api 模块属性的 monkeypatch 继续生效。

`_request_user_id` 随本模块迁出后在 api.py 经 `globals().update(...)` 保留同名属性
（`api_routes/memory.py` 的上下文面板仍走 `ctx._request_user_id`）。
"""
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    def _request_user_id(request: Request | None = None) -> str:
        """Local profile identity; deployments may provide a stable authenticated id."""
        return ((request.headers.get("x-docmind-user") if request is not None else "")
                or "local-user").strip()[:120] or "local-user"

    async def agent_delegations_ep(session_id: str = ""):
        from agent_runtime import delegation
        return delegation.tree(str(session_id or "").strip() or "default")

    # ---------------------------------------------------------------- Agent 卡片墙（只读）
    # 花名册 / 对话记录 / 记忆 / 使用台账。全部读持久化数据，不依赖进程内实例。
    async def agents_roster_ep(session_id: str = "", include_restored: int = 0):
        import agent_workbench
        return agent_workbench.roster(
            ctx._request_project_id() or "",
            str(session_id or "").strip() or "default",
            include_restored=bool(include_restored),
        )

    async def agent_conversation_ep(agent_id: str, session_id: str = ""):
        import agent_workbench
        return agent_workbench.conversation(
            ctx._request_project_id() or "", str(session_id or "").strip() or "default", agent_id)

    async def agent_scoped_memory_ep(agent_id: str, session_id: str = ""):
        import agent_workbench
        return agent_workbench.memories(
            ctx._request_project_id() or "", str(session_id or "").strip() or "default", agent_id)

    async def agent_usage_ep(agent_id: str, session_id: str = "", limit: int = 200):
        import agent_workbench
        return agent_workbench.usage(
            ctx._request_project_id() or "", str(session_id or "").strip() or "default", agent_id, limit)

    async def agent_delegation_decision_ep(node_id: str, request: Request):
        from agent_runtime import delegation
        body = await ctx._memory_body(request)
        session = str(body.get("session_id") or "").strip() or "default"
        approved = body.get("approved") is True
        selected = ctx._agent_for(session, ctx._request_project_id() or "default")
        actor = str(body.get("approved_by") or _request_user_id(request))
        return await run_in_threadpool(delegation.decide, session, node_id, approved, selected, actor)

    async def agent_task_assistant_ep(request: Request):
        body = await ctx._memory_body(request)
        goal = str(body.get("goal") or "").strip()
        if not goal:
            raise HTTPException(status_code=400, detail="缺少任务目标")
        session = str(body.get("session_id") or "").strip() or "default"
        project = ctx._request_project_id() or "default"
        selected = ctx._agent_for(session, project)
        try:
            max_replans = max(0, min(3, int(body.get("max_replans", 1))))
        except (TypeError, ValueError):
            max_replans = 1
        return await run_in_threadpool(lambda: selected.task_assist(goal, max_replans=max_replans))

    async def agent_profile_get_ep(request: Request):
        import agent_memory
        return {"ok": True, "profile": agent_memory.get_profile(_request_user_id(request))}

    async def agent_profile_patch_ep(payload: dict, request: Request):
        import agent_memory
        try:
            if ctx.get_memory_v2():
                from agent_runtime.memory import profile as profile_store
                profile = profile_store.save(payload or {}, _request_user_id(request))
            else:
                profile = agent_memory.update_profile(_request_user_id(request), payload or {})
            return {"ok": True, "profile": profile}
        except (TypeError, ValueError) as exc:
            return ctx.JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def agent_profile_learned_clear_ep(request: Request):
        """一键清空「系统学到的使用习惯」，只清 learned 统计，绝不动用户显式填写的画像字段。"""
        import agent_memory
        profile = agent_memory.clear_learned(_request_user_id(request))
        return {"ok": True, "profile": profile}

    async def feedback_task_ep(request: Request):
        """任务级星级反馈（记忆 v2）：外部信号，只影响置信/晋升，不改提示词。"""
        from fastapi import HTTPException as _HTTPException
        from config import get_memory_v2
        if not get_memory_v2():
            raise _HTTPException(status_code=409, detail="记忆 v2 未启用")
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        project = ctx._request_project_id() or "default"
        try:
            from agent_runtime.memory import feedback as feedback_store
            row = feedback_store.record(
                project,
                session=str(payload.get("session_id") or ""),
                stars=payload.get("stars"),
                task=str(payload.get("task") or ""),
                note=str(payload.get("note") or ""),
            )
        except ValueError as exc:
            raise _HTTPException(status_code=400, detail=str(exc)) from exc
        applied = {}
        if row.get("task"):
            try:
                from agent_runtime.memory import promote as promote_store
                applied = promote_store.apply_feedback(project, row["task"], row["stars"])
            except Exception:  # noqa: BLE001 —— 星级归因失败不影响反馈落盘
                applied = {}
        return {"ok": True, "id": row["id"], "stars": row["stars"], "applied": applied}

    async def feedback_task_get_ep(session_id: str = "", task: str = ""):
        from config import get_memory_v2
        from agent_runtime.memory import feedback as feedback_store
        project = ctx._request_project_id() or "default"
        if task:
            return {"ok": True, "items": feedback_store.list_for_task(project, task, session_id)}
        return {"ok": True, "item": feedback_store.latest(project, session_id),
                "enabled": bool(get_memory_v2())}

    async def reset_code():
        """清空代码集合并解除代码库配置（重新索引前调用，避免旧切片累积）。"""
        pid = ctx._request_project_id()
        coll = ctx.projects.code_collection(pid)
        ctx.reset_collection(coll)
        # D1：全局/持久化 code_root 是「当前项目指针」，只有「当前项目（或无项目）」的请求
        # 才能清它；带「非当前项目」头时只清该项目的代码集合，不动全局指针与持久化文件。
        if (not pid) or (pid == ctx.projects.current_project_id()):
            ctx.set_runtime("code_root", "")
            ctx.save_state("code_root", "")  # 同步清除持久化选择，避免重启后又恢复
            ctx.set_runtime("project_rules", "")
        ctx.clear_read_files()
        # 主对话读记录已改「按会话」存（每个 Agent 实例持一份 self._read_store），
        # 模块全局那份只是无人绑定时的回落。重置代码库必须连各 live 会话的 store 一起清，
        # 否则重索引后新会话首读仍会命中「本次对话已读过、未变化」的过期存根——正是
        # clear_read_files 当初要治的「旧项目读记录跨项目残留」，只是从进程级挪到了会话级。
        for _ag in list(ctx._SESSION_AGENTS.values()):
            try:
                _st = getattr(_ag, "_read_store", None)
                if _st:
                    _st[0].clear()
                    _st[1].clear()
            except Exception:  # noqa: BLE001 - 重置不应因单个会话结构异常而失败
                pass
        # P3：清的是「本请求上下文所属项目」的默认会话 Agent（无上下文等价改动前）
        ctx._agent_for("default").history = []
        return {"ok": True, "code_sources": ctx.count(coll)}

    return {
        "agent_delegations_ep": agent_delegations_ep,
        "agents_roster_ep": agents_roster_ep,
        "agent_conversation_ep": agent_conversation_ep,
        "agent_scoped_memory_ep": agent_scoped_memory_ep,
        "agent_usage_ep": agent_usage_ep,
        "agent_delegation_decision_ep": agent_delegation_decision_ep,
        "agent_task_assistant_ep": agent_task_assistant_ep,
        "agent_profile_get_ep": agent_profile_get_ep,
        "agent_profile_patch_ep": agent_profile_patch_ep,
        "agent_profile_learned_clear_ep": agent_profile_learned_clear_ep,
        "feedback_task_ep": feedback_task_ep,
        "feedback_task_get_ep": feedback_task_get_ep,
        "reset_code": reset_code,
        # 供 api_routes/memory.py 经 ctx 取用（上下文面板的用户身份解析）。
        "_request_user_id": _request_user_id,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/agent/delegations", "GET", "agent_delegations_ep"),
    ("/api/agents", "GET", "agents_roster_ep"),
    ("/api/agents/{agent_id}/conversation", "GET", "agent_conversation_ep"),
    ("/api/agents/{agent_id}/memory", "GET", "agent_scoped_memory_ep"),
    ("/api/agents/{agent_id}/usage", "GET", "agent_usage_ep"),
    ("/api/agent/delegations/{node_id}/decision", "POST", "agent_delegation_decision_ep"),
    ("/api/agent/task-assistant", "POST", "agent_task_assistant_ep"),
    ("/api/agent/profile", "GET", "agent_profile_get_ep"),
    ("/api/agent/profile", "PATCH", "agent_profile_patch_ep"),
    ("/api/agent/profile/learned/clear", "POST", "agent_profile_learned_clear_ep"),
    ("/api/feedback/task", "POST", "feedback_task_ep"),
    ("/api/feedback/task", "GET", "feedback_task_get_ep"),
    ("/api/reset_code", "POST", "reset_code"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配 Agent 卡片墙 / 档案 / 反馈 / 重置路由族。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["agents"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = ["build_router", "make_handlers"]
