"""会话 / 上下文用量 / 预算 / Hook / 技能路由。

从 api.py 按域迁出 18 条端点：
- `/api/sessions*`（列表、详情、快照、回退、分叉、删除）与 `/api/context`；
- `/api/budget`（成本账本与限额）；
- `/api/hooks*`（钩子列表/热重载/断点）；
- `/api/skills*`（列表/读取/热重载/回归/回滚/更新）。

行为与迁移前逐字一致：路径、方法、查询参数、状态码不变；相对注册顺序保持原样。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`session_store` / `_SESSION_AGENTS` / `_ACTIVE_RUN` / `agent_hooks` / `agent_skills` /
`pricing_mod` 等），保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class BudgetReq(BaseModel):
    limit_cny: Optional[float] = None
    session_id: str = ""
    reset: bool = False
    per_minute_calls: Optional[float] = None
    per_minute_cost: Optional[float] = None


class HookBreakpointReq(BaseModel):
    kind: str
    enabled: bool = True
    block: bool = True
    match: str = ""
    reason: str = ""


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def sessions_ep(limit: int = 50):
        """会话概览：每个 session_id 的轮数、是否有摘要、最后更新时间（限本请求项目）。"""
        return {"ok": True, "items": ctx.session_store.list_sessions(
            limit, project_id=ctx._request_project_id() or None)}

    async def context_usage_ep(session_id: str = ""):
        """当前会话的上下文窗口占用（供刷新页面后恢复「上下文已用 N%」指示）。

        优先返回该会话 Agent 最近一次问答上报的快照；无快照时实时估算一次
        （ollama/llamacpp 会触发一次 tokenize，故仅在必要时调用）。
        """
        # P3：按「请求上下文里的项目」定位会话 Agent 的注册键（无上下文 → 纯 session_id）。
        key = ctx._agent_key(session_id)
        ag = ctx._SESSION_AGENTS.get(key)
        # Keep compatibility with agents created before project-scoped keys were
        # introduced. This fallback is only used when the scoped lookup misses;
        # newly created agents always use the project-qualified key above.
        if ag is None:
            raw_sid = (str(session_id or "").strip() or "default")
            ag = ctx._SESSION_AGENTS.get(raw_sid)
        if ag is None:
            return {"ok": True, "active": False}
        try:
            stats = getattr(ag, "last_context", None) or ag.context_stats("")
        except Exception:  # noqa: BLE001
            return {"ok": True, "active": False}
        return {"ok": True, "active": True, **stats}

    async def session_detail_ep(session_id: str):
        """取回某会话的完整问答历史（供前端刷新页面 / 重开工作台后回灌对话）。

        会话不存在或为空时返回空洞（ok=True + 空 turns，不 404），前端据此静默处理。
        与同路径的 DELETE 是不同 HTTP 方法，FastAPI 允许二者共存。

        ⚠⚠ **归属校验**（丙方案，2026-10-11）：会话存储已全局化（一个 session_id
        就是一个会话，跨项目仍是同一个），但"项目 B 不该读到项目 A 的会话内容"
        这条产品语义还在。以前靠按项目分桶天然做到，现在必须显式查
        `owner_project_id`。老会话没有归属字段 -> 放行（否则迁移后一夜之间所有
        历史会话都打不开，那比串台更糟）。
        """
        pid = ctx._request_project_id() or None
        data = ctx.session_store.load(session_id, project_id=pid)
        if pid:
            owner = str(data.get("owner_project_id") or "").strip()
            if owner and owner != pid:
                # 归属是别的项目：按"不存在"处理 —— 与上面"会话不存在返回空洞"
                # 一致，前端据此静默处理，不暴露"这个 id 其实存在"。
                data = {"session_id": session_id, "turns": [],
                        "summary": "", "updated_at": ""}
        import agent_memory
        try:
            _archived = data.get("archived") or []
            _working = data.get("turns") or []
            saved = agent_memory.latest_checkpoint(
                agent_memory.scope_key(ctx._request_project_id() or None), session_id)
            if saved and saved["status"] != "completed" and not any(
                    item.get("checkpoint_id") == saved["id"] for item in _archived + _working):
                data.setdefault("turns", []).append(agent_memory.recovery_turn(saved))
                ctx.session_store.save(session_id, data["turns"], data.get("summary", ""),
                                       ctx._request_project_id() or None)
        except Exception:
            pass  # A broken memory database must not hide existing chat history.
        _turns = (data.get("archived") or []) + (data.get("turns") or [])
        # 把旁路存的「推理轨迹」按 turn_id 合回对应轮，供前端刷新后重建「推理过程」步骤流。
        try:
            _traces = ctx.session_store.load_turn_traces(session_id)
            if _traces:
                for _t in _turns:
                    if isinstance(_t, dict) and _t.get("turn_id"):
                        _t["trace"] = _traces.get(_t["turn_id"], [])
        except Exception:
            pass  # 轨迹读失败绝不能连带把整段对话历史也藏起来
        return {
            "ok": True,
            "session_id": data.get("session_id") or str(session_id or ""),
            # 完整逐轮 = 归档（更早轮次，压缩时被弹出但仍完整留存）+ 当前工作窗口。
            # 这样长会话压缩只收缩喂给 LLM 的上下文，UI 里前面的对话不再消失。
            "turns": _turns,
            "summary": data.get("summary") or "",
            "updated_at": data.get("updated_at") or "",
        }

    async def session_snapshots_ep(session_id: str):
        """列出该会话的轮次快照（rewind 的时间轴）。

        不带 turns 全量：那份数据可能很大，而前端只需 seq / 时间 / 那轮的问题摘要。
        """
        items = ctx.session_store.snapshots(session_id, project_id=ctx._request_project_id() or None)
        return {"ok": True, "session_id": str(session_id or ""), "items": items}

    async def session_rewind_ep(session_id: str, seq: int = 0):
        """先备份当前状态，再回到指定快照；生成中或未完成轮次明确拒绝。"""
        key = ctx._agent_key(session_id)
        active = ctx._ACTIVE_RUN.get(key)
        if (active and active.get("thread") is not None
                and active["thread"].is_alive()):
            return {"ok": False, "session_id": str(session_id or ""),
                    "error": "会话正在生成中，请停止或等待完成后再回退。"}
        with ctx._IN_FLIGHT_TURNS_LOCK:
            generating = any(str(item.get("session_id") or "") == str(session_id or "")
                             and item.get("status") == "streaming"
                             for item in ctx._IN_FLIGHT_TURNS.values())
        if generating:
            return {"ok": False, "session_id": str(session_id or ""),
                    "error": "会话有正在生成的轮次，请停止或等待完成后再回退。"}
        # 与聊天 run 使用同一把跨进程文件锁；拿不到说明另一实例仍在生成，绝不打断它。
        session_lock = ctx.CrossProcessFileLock(ctx._session_lease_path(key), timeout=0.0)
        try:
            session_lock.acquire()
        except TimeoutError:
            return {"ok": False, "session_id": str(session_id or ""),
                    "error": "会话正在其他工作台实例中生成，请稍后再回退。"}
        try:
            result = ctx.session_store.rewind_with_backup(
                session_id, seq, project_id=ctx._request_project_id() or None)
        finally:
            session_lock.release()
        if not result.get("ok"):
            return {"ok": False, "error": result.get("reason") or "回退失败。",
                    "session_id": str(session_id or "")}
        # 常驻 Agent 的内存历史必须一起退，否则重开工作台时旧历史又回来了。
        agent = ctx._SESSION_AGENTS.get(key)
        if agent is not None:
            try:
                agent.history = [dict(t) for t in result["turns"]]
                agent.summary = result.get("summary") or ""
                agent.archived = [dict(t) for t in (result.get("archived") or [])]
            except Exception:
                pass
        return {"ok": True, "session_id": str(session_id or ""),
                "turns": result["turns"], "summary": result.get("summary") or "",
                "backup_seq": result.get("backup_seq"),
                "message": result.get("reason") or ""}

    async def session_fork_ep(session_id: str, new_id: str = "", at_seq: int = 0):
        """从当前（或指定快照）分叉出一条新会话，原会话不动。

        走"复制 turns 到新 id"而不是 git worktree，因此不要求当前是 git 工作树——
        `dev_handoff` 在非 git 场景只能明说做不到，这里没有那个限制。
        """
        result = ctx.session_store.fork_session(
            session_id, new_id, at_seq=(at_seq or None),
            project_id=ctx._request_project_id() or None)
        if not result.get("ok"):
            return {"ok": False, "error": result.get("reason") or "分叉失败。"}
        return {"ok": True, "session_id": result.get("session_id") or new_id,
                "turns": result.get("turns") or [],
                "message": result.get("reason") or ""}

    async def session_delete_ep(session_id: str):
        import agent_memory
        agent_memory.delete_checkpoints(
            agent_memory.scope_key(ctx._request_project_id() or None), session_id)
        # 同时丢弃常驻 Agent，避免删除后旧历史仍在内存里续用（键与 _agent_for 一致）
        ctx._SESSION_AGENTS.pop(ctx._agent_key(session_id), None)
        from agent_runtime import delegation
        delegation.clear(session_id)
        return {"ok": ctx.session_store.delete(session_id,
                                               project_id=ctx._request_project_id() or None)}

    async def budget_status_ep(session_id: str = ""):
        """成本账本：全局/会话的花费与额度（按 provider 单价折算）。

        额外回 `pricing_state`：让界面能把「免费」「本地模型」「未配置单价」这三种
        都是 0 的情况分开显示。少了它，用户看到 ¥0.00 无从判断是省了钱还是系统
        根本没在算账——那正是「费用不对却查不出原因」的来源。
        """
        provider = str(ctx.get_runtime("llm_provider") or "").strip()
        model = str(ctx.get_runtime("llm_model") or "").strip()
        state = ctx.pricing_mod.pricing_state(provider, model) if provider else {}
        return {"ok": True, "status": ctx.pricing_mod.status(),
                "check": ctx.pricing_mod.check(session_id),
                "pricing_state": state}

    async def budget_set_ep(req: BudgetReq):
        """设置预算上限（0 = 不限）/清零/每分钟限流。`limit_cny`、`reset`、`per_minute_*` 可单独或组合使用。"""
        if req.reset:
            return {"ok": True, "check": ctx.pricing_mod.reset(req.session_id)}
        out = {}
        if req.limit_cny is not None:
            out["check"] = ctx.pricing_mod.set_limit(req.limit_cny, req.session_id)
        if req.per_minute_calls is not None or req.per_minute_cost is not None:
            out["rate"] = ctx.pricing_mod.set_rate_limit(req.per_minute_calls or 0.0,
                                                         req.per_minute_cost or 0.0)
        if not out:
            return {"ok": False, "error": "需要 limit_cny / reset=true / per_minute_* 之一"}
        return {"ok": True, **out}

    async def hooks_list_ep():
        return {"ok": True, **ctx.agent_hooks.list_hooks()}

    async def hooks_reload_ep():
        """热重载 .docmind/hooks/*.py（新增/修改钩子无需重启服务）。"""
        return {"ok": True, **ctx.agent_hooks.reload()}

    async def hooks_breakpoint_set_ep(req: HookBreakpointReq):
        """Configure a safe declarative breakpoint; no Python is accepted here."""
        try:
            return {"ok": True, "breakpoint": ctx.agent_hooks.set_breakpoint(
                req.kind, enabled=req.enabled, block=req.block,
                match=req.match, reason=req.reason)}
        except (OSError, TypeError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    async def hooks_breakpoint_remove_ep(kind: str):
        try:
            return {"ok": True, "breakpoint": ctx.agent_hooks.remove_breakpoint(kind)}
        except OSError as exc:
            return {"ok": False, "error": str(exc)}

    async def skills_list_ep():
        return {"ok": True, **ctx.agent_skills.list_skills()}

    async def skills_read_ep(name: str = ""):
        """读已安装技能正文与元信息（更新编辑器预填用），只读。"""
        body = ctx.agent_skills.get(name)
        if body is None:
            return JSONResponse({"ok": False, "error": "未找到该技能"}, status_code=404)
        item = next((s for s in ctx.agent_skills.list_skills().get("items", [])
                     if s.get("name") == name), {})
        return {"ok": True, "name": name, "body": body,
                "description": item.get("description", ""),
                "version": item.get("version", "")}

    async def skills_reload_ep():
        """热重载技能目录（新增/修改 SKILL.md 无需重启服务）。"""
        return {"ok": True, **ctx.agent_skills.reload()}

    async def skills_regression_ep(name: str = "", baseline: float | None = None,
                                   minimum: float = 0.0):
        if not name:
            return {"ok": False, "error": "缺少技能名称"}
        try:
            report = ctx.agent_skills.skill_regression(
                name, baseline_success_rate=baseline, min_success_rate=minimum)
            return {"ok": True, "report": report}
        except (TypeError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    async def skills_rollback_ep(payload: dict):
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        name = str(payload.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "缺少技能名称"}
        gate = ctx.require_approval(root, "rollback_skill", name)
        if gate:
            return {"ok": False, **gate}
        try:
            return {"ok": True, **ctx.agent_skills.rollback_user_skill(name)}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    async def skills_update_ep(payload: dict):
        """Update a user Skill only after the normal project approval gate."""
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        name = str(payload.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "缺少技能名称"}
        gate = ctx.require_approval(root, "update_skill", name)
        if gate:
            return {"ok": False, **gate}
        try:
            result = ctx.agent_skills.update_user_skill(
                name, str(payload.get("description") or ""),
                str(payload.get("body") or ""), str(payload.get("version") or "1.0.0"))
            return {"ok": True, **result}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    return {
        "sessions_ep": sessions_ep,
        "context_usage_ep": context_usage_ep,
        "session_detail_ep": session_detail_ep,
        "session_snapshots_ep": session_snapshots_ep,
        "session_rewind_ep": session_rewind_ep,
        "session_fork_ep": session_fork_ep,
        "session_delete_ep": session_delete_ep,
        "budget_status_ep": budget_status_ep,
        "budget_set_ep": budget_set_ep,
        "hooks_list_ep": hooks_list_ep,
        "hooks_reload_ep": hooks_reload_ep,
        "hooks_breakpoint_set_ep": hooks_breakpoint_set_ep,
        "hooks_breakpoint_remove_ep": hooks_breakpoint_remove_ep,
        "skills_list_ep": skills_list_ep,
        "skills_read_ep": skills_read_ep,
        "skills_reload_ep": skills_reload_ep,
        "skills_regression_ep": skills_regression_ep,
        "skills_rollback_ep": skills_rollback_ep,
        "skills_update_ep": skills_update_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/sessions", "GET", "sessions_ep"),
    ("/api/context", "GET", "context_usage_ep"),
    ("/api/sessions/{session_id}", "GET", "session_detail_ep"),
    ("/api/sessions/{session_id}/snapshots", "GET", "session_snapshots_ep"),
    ("/api/sessions/{session_id}/rewind", "POST", "session_rewind_ep"),
    ("/api/sessions/{session_id}/fork", "POST", "session_fork_ep"),
    ("/api/sessions/{session_id}", "DELETE", "session_delete_ep"),
    ("/api/budget", "GET", "budget_status_ep"),
    ("/api/budget", "POST", "budget_set_ep"),
    ("/api/hooks", "GET", "hooks_list_ep"),
    ("/api/hooks/reload", "POST", "hooks_reload_ep"),
    ("/api/hooks/breakpoints", "PUT", "hooks_breakpoint_set_ep"),
    ("/api/hooks/breakpoints/{kind}", "DELETE", "hooks_breakpoint_remove_ep"),
    ("/api/skills", "GET", "skills_list_ep"),
    ("/api/skills/read", "GET", "skills_read_ep"),
    ("/api/skills/reload", "POST", "skills_reload_ep"),
    ("/api/skills/regression", "GET", "skills_regression_ep"),
    ("/api/skills/rollback", "POST", "skills_rollback_ep"),
    ("/api/skills/update", "POST", "skills_update_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配会话/预算/Hook/技能路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["sessions"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "BudgetReq",
    "HookBreakpointReq",
    "build_router",
    "make_handlers",
]
