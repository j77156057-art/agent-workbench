"""长期记忆与分层记忆 v2（上下文面板）路由。

从 api.py 按域迁出：
- 项目长期记忆（/api/agent/memory、inspect、单条删除/退役）；
- 分层记忆 v2 上下文面板（/api/memory/context、pinned、constitution、profile）；
- 共享记忆条目（promote / links / adopt / patch / delete / supersede）；
- 钩子与任务簿（hooks、taskbook）；
- 健康检查 / 维护 / 重建索引。

行为与迁移前逐字一致：路径、方法、查询参数、状态码与异常语义不变；
相对注册顺序保持原样。`ctx` 即 `api` 模块，处理器运行期一律经 `ctx.<name>`
动态取用（`_request_project_id` / `_memory_require` / `_memory_body` /
`get_memory_v2` / `_agent_for` / `_request_user_id` / `projects`），
保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request


def _memory_project_hint(ctx, project: str, reasons: list) -> list:
    """候选按**请求头里的项目**取；顶栏停在别的项目时，"未找到"和"点了没生效"
    在界面上长得一模一样 —— 实测就因此白按过一次。所以把"在哪个项目里找的"写进原因。

    只给"未找到"这类补出处；晋升门本身的原因（缺采纳/复用信号…）原样透出。
    """
    label = project
    try:
        label = (ctx.projects.get_project(project) or {}).get("name") or project
    except Exception:  # noqa: BLE001 —— 取不到名字也要把话说完
        pass
    return [f"{reason}（当前项目：{label}；该候选可能属于别的项目，请先把顶栏切过去）"
            if "未找到" in str(reason) else reason for reason in reasons]


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def agent_memory_ep(query: str = "", limit: int = 20,
                              agent_id: str = "main", level: str = "agent",
                              exclude_agent: str = ""):
        """项目长期记忆列表。

        `level=agent`（默认）与 memory_search 同口径：该 agent 自己的 + 共享/项目级
        （agent_legacy=1 的历史回填行，仅 main 自己可见）。`level=project` 是项目级
        浏览，返回该项目下所有 agent 的 active 记忆，供设置页这类「项目级库存」视图
        使用；`exclude_agent` 在 SQL 层排除某个 owner（设置页用它排除平台助手 main，
        避免分页先截断、前端再过滤把子 Agent 行挤掉）。
        """
        import agent_memory
        scope = agent_memory.scope_key(ctx._request_project_id() or None)
        mode = (level or "agent").strip().lower()
        if mode not in ("agent", "project"):
            mode = "agent"
        if mode == "project":
            items = agent_memory.recall(scope, query, limit,
                                        exclude_agent=(exclude_agent or "").strip() or None)
            # recall() 会 pop 掉 agent_id（保注入串逐字节不变）；项目级库存视图显式带回
            # 归属，UI 才能标明这条属于谁，并在删除时把 agent_id 一起传给 DELETE。
            owners = agent_memory.agent_map(scope, [item.get("id") for item in items])
            for item in items:
                item["agent_id"] = owners.get(str(item.get("id")), "main")
        else:
            items = agent_memory.recall(scope, query, limit,
                                        agent_id=agent_id, include_shared=True)
        return {"ok": True, "items": items, "advisory": True,
                "level": mode, "agent_id": agent_id if mode == "agent" else None,
                "exclude_agent": (exclude_agent or None) if mode == "project" else None}

    async def agent_memory_inspect_ep(session_id: str = "", agent_id: str = "main", soft: int = 0):
        """当前会话/代理的实际注入、库存、守则与可核验合规证据（只读）。

        `soft=1` 用于树/面板这类「节点快照还在、进程内实例已不在」的正常空状态：
        返回 available=false 与真实原因，而不是 404，避免把预期内的空状态记成前端控制台错误。
        该响应不包含任何注入/库存数值，视图必须据此显示空状态，不得当作该 Agent 的上下文。
        """
        from agent_runtime.memory import inspector
        project = ctx._request_project_id() or "default"
        session = str(session_id or "").strip() or "default"
        if agent_id != "main":
            from agent_runtime import delegation
            selected = delegation.agent_for(session, agent_id)
            if selected is None:
                if soft:
                    return {
                        "ok": False,
                        "available": False,
                        "reason": "agent_instance_unavailable",
                        "error": "当前会话不存在该 Agent 实例",
                        "session_id": session,
                        "agent_id": agent_id,
                    }
                raise HTTPException(status_code=404, detail="当前会话不存在该 Agent 实例")
        else:
            selected = ctx._agent_for(session, project)
        return inspector.view(selected, project=project, session=session, agent_id=agent_id)

    async def agent_memory_delete_ep(memory_id: str, agent_id: str = "main"):
        """删除一条记忆。写侧归属校验：只能删 `agent_id` 名下的行。

        跨 agent 删除返回 403（不是 200），行不存在返回 404——拒绝必须可区分，
        不能被前端当成"已删除"静默吞掉。`agent_legacy=1` 的共享行归属 main：
        所有 agent 可读，但子 agent 删除会被 403 拒绝。项目级库存视图删除时
        由前端把该行的 agent_id 一并传回（等于用户显式声明删谁的记忆）。
        """
        import agent_memory
        scope = agent_memory.scope_key(ctx._request_project_id() or None)
        holder = agent_memory.owner(scope, memory_id)
        if holder is None:
            raise HTTPException(status_code=404, detail="未找到该记忆")
        if holder != str(agent_id or "main"):
            raise HTTPException(status_code=403,
                                detail="该记忆属于 agent %s，当前身份 %s 无权删除" % (holder, agent_id))
        return {"ok": agent_memory.forget(scope, memory_id, agent_id=agent_id)}

    async def agent_memory_retire_ep(memory_id: str, agent_id: str = "main"):
        """退役一条记忆（保留审计、不再召回/注入）。归属校验与删除同口径：403/404 可区分。"""
        import agent_memory
        scope = agent_memory.scope_key(ctx._request_project_id() or None)
        holder = agent_memory.owner(scope, memory_id)
        if holder is None:
            raise HTTPException(status_code=404, detail="未找到该记忆")
        if holder != str(agent_id or "main"):
            raise HTTPException(status_code=403,
                                detail="该记忆属于 agent %s，当前身份 %s 无权退役" % (holder, agent_id))
        return {"ok": agent_memory.retire(scope, memory_id, agent_id=agent_id)}

    async def memory_context_ep(session_id: str = "", mode: str = "next", agent_id: str = "main",
                                task: str = "", request: Request = None):
        from agent_runtime.memory import context_panel
        if not ctx.get_memory_v2():
            return {"ok": False, "enabled": False, "error": "记忆 v2 未启用", "layers": []}
        project = ctx._request_project_id() or "default"
        if mode == "last":
            return context_panel.last_view(session_id, agent_id)
        header_task = request.headers.get("X-DocMind-Task", "") if request is not None else ""
        if header_task:
            import base64
            import binascii
            try:
                header_task = base64.b64decode(header_task, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError):
                header_task = ""
        return context_panel.next_view(project, session_id, agent_id=agent_id,
                                       task_text=str(header_task or task or "")[:2000])

    async def memory_pinned_ep(session_id: str = "", agent_id: str = "main"):
        """固定事实只读列表（按 agent 作用域解析会话，不触碰 memories 表）。"""
        from agent_runtime.memory import context_panel
        if not ctx.get_memory_v2():
            return {"ok": False, "enabled": False, "error": "记忆 v2 未启用",
                    "entries": [], "tombstones": [], "audit": []}
        return context_panel.pinned_view(session_id, agent_id)

    async def memory_pinned_delete_ep(entry_id: str, session_id: str = "",
                                      agent_id: str = "main", confirm: bool = False):
        """用户删除固定事实：必须带一次确认；模型没有删除入口。"""
        ctx._memory_require()
        from agent_runtime.memory import context_panel, gates
        try:
            gates.require_confirm(confirm, "删除固定事实")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            out = context_panel.delete_pinned(entry_id, session_id, agent_id,
                                              actor="user")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not out.get("ok"):
            raise HTTPException(status_code=404, detail=out.get("reason") or "未找到固定事实")
        return {**out, "ok": True}

    async def memory_constitution_ep(request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        from agent_runtime.memory import constitution, context_panel
        try:
            out = context_panel.save_constitution(str(body.get("text") or ""),
                                                  body.get("base_version"))
        except constitution.VersionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **out}

    async def memory_profile_ep(request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        from agent_runtime.memory import context_panel
        try:
            profile = context_panel.update_profile(body, ctx._request_user_id(request))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "profile": profile}

    async def memory_item_promote_ep(item_id: str):
        ctx._memory_require()
        from agent_runtime.memory import promote
        project = ctx._request_project_id() or "default"
        result = promote.promote(project, item_id)
        if not result.get("ok"):
            return {"ok": True, "promoted": False,
                    "reasons": _memory_project_hint(ctx, project, result.get("reasons") or [])}
        return {"ok": True, "promoted": True, "item": result.get("item"),
                "pinned": result.get("pinned")}

    async def memory_item_link_ep(item_id: str, request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        from agent_runtime.memory import promote
        try:
            item = promote.link(item_id, body.get("to") or body.get("dst"),
                                body.get("type"), ctx._request_project_id() or "default")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item:
            raise HTTPException(status_code=404, detail="未找到条目")
        return {"ok": True, "item": item}

    async def memory_item_unlink_ep(item_id: str, to: str = "", type: str = ""):
        ctx._memory_require()
        from agent_runtime.memory import promote
        item = promote.unlink(item_id, to, type)
        if not item:
            raise HTTPException(status_code=404, detail="未找到条目")
        return {"ok": True, "item": item}

    async def memory_item_adopt_ep(item_id: str):
        ctx._memory_require()
        from agent_runtime.memory import promote
        project = ctx._request_project_id() or "default"
        result = promote.adopt(project, item_id)
        if not result.get("ok"):
            reasons = result.get("reasons") or ["未找到待晋升候选"]
            raise HTTPException(status_code=404,
                                detail=str(_memory_project_hint(ctx, project, reasons)[0]))
        return {"ok": True, **result}

    async def memory_item_ep(item_id: str, request: Request, agent_id: str = "main"):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        from agent_runtime.memory import context_panel
        try:
            item = context_panel.edit_shared(item_id, text=body.get("text"),
                                             pinned=body.get("pinned"), actor=agent_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item:
            raise HTTPException(status_code=404, detail="未找到共享记忆")
        return {"ok": True, "item": item}

    async def memory_item_delete_ep(item_id: str, confirm: bool = False, agent_id: str = "main"):
        ctx._memory_require()
        from agent_runtime.memory import context_panel, gates
        try:
            gates.require_confirm(confirm, "删除共享记忆")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            ok = context_panel.delete_shared(item_id, actor=agent_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"ok": ok}

    async def memory_hook_add_ep(request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        session = str(body.get("session_id") or "").strip()
        if not session:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        from agent_runtime.memory import context_panel
        try:
            row = context_panel.add_hook(
                ctx._request_project_id() or "default", session,
                str(body.get("kind") or "fact"), str(body.get("text") or ""),
                pinned=body.get("pinned", True))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "item": row}

    async def memory_hook_ep(item_id: str, request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        session = str(body.get("session_id") or "").strip()
        if not session:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        from agent_runtime.memory import context_panel
        try:
            row = context_panel.edit_hook(
                ctx._request_project_id() or "default", session, item_id,
                text=body.get("text"), pinned=body.get("pinned"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not row:
            raise HTTPException(status_code=404, detail="未找到钩子")
        return {"ok": True, "item": row}

    async def memory_hook_delete_ep(item_id: str, session_id: str = "", confirm: bool = False):
        ctx._memory_require()
        if not session_id:
            raise HTTPException(status_code=400, detail="缺少 session_id")
        from agent_runtime.memory import context_panel, gates
        try:
            gates.require_confirm(confirm, "删除钩子")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": context_panel.delete_hook(
            ctx._request_project_id() or "default", session_id, item_id)}

    async def memory_task_item_ep(key: str, request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        from agent_runtime.memory import context_panel
        try:
            item = context_panel.edit_task_item(
                ctx._request_project_id() or "default", key, str(body.get("text") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item:
            raise HTTPException(status_code=404, detail="未找到任务条目")
        return {"ok": True, "item": item}

    async def memory_task_complete_ep(key: str, request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        receipt_ids = body.get("receipt_ids") or []
        if not isinstance(receipt_ids, list):
            receipt_ids = []
        from agent_runtime.memory import context_panel
        try:
            item = context_panel.complete_task_item(
                ctx._request_project_id() or "default", key,
                receipt_ids=[str(rid) for rid in receipt_ids][:20],
                merge=str(body.get("merge") or ""), override=bool(body.get("override")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item:
            raise HTTPException(status_code=404, detail="未找到任务条目")
        return {"ok": True, "item": item}

    async def memory_task_reopen_ep(key: str):
        ctx._memory_require()
        from agent_runtime.memory import context_panel
        item = context_panel.reopen_task_item(ctx._request_project_id() or "default", key)
        if not item:
            raise HTTPException(status_code=404, detail="未找到任务条目")
        return {"ok": True, "item": item}

    async def memory_reindex_ep():
        ctx._memory_require()
        from agent_runtime.memory import context_panel
        return {"ok": True, **context_panel.reindex()}

    async def memory_health_ep():
        ctx._memory_require()
        from agent_runtime.memory import health
        return health.report(ctx._request_project_id() or "default")

    async def memory_maintain_ep(request: Request):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        apply = bool(body.get("apply"))
        if apply:
            from agent_runtime.memory import gates
            try:
                gates.require_confirm(bool(body.get("confirm")), "记忆维护")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        from agent_runtime.memory import health
        try:
            retention = int(body.get("retention_days") or 90)
            threshold = float(body.get("threshold") or 0.88)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="retention_days/threshold 非法") from exc
        return health.maintain(ctx._request_project_id() or "default", apply=apply,
                               retention_days=max(0, retention),
                               threshold=min(0.99, max(0.5, threshold)))

    async def memory_item_supersede_ep(item_id: str, request: Request, agent_id: str = "main"):
        ctx._memory_require()
        body = await ctx._memory_body(request)
        target = str(body.get("by") or "").strip()
        if not target:
            raise HTTPException(status_code=400, detail="缺少 by（取代它的共享条目 id）")
        from agent_runtime.memory import gates, promote
        try:
            gates.require_confirm(bool(body.get("confirm")), "共享记忆失效")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            old = promote.supersede_shared(item_id, target, reason="user", actor=agent_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if old is None:
            raise HTTPException(status_code=404, detail="未找到两条 active 共享条目")
        return {"ok": True, "item": old}

    return {
        "agent_memory_ep": agent_memory_ep,
        "agent_memory_inspect_ep": agent_memory_inspect_ep,
        "agent_memory_delete_ep": agent_memory_delete_ep,
        "agent_memory_retire_ep": agent_memory_retire_ep,
        "memory_context_ep": memory_context_ep,
        "memory_pinned_ep": memory_pinned_ep,
        "memory_pinned_delete_ep": memory_pinned_delete_ep,
        "memory_constitution_ep": memory_constitution_ep,
        "memory_profile_ep": memory_profile_ep,
        "memory_item_promote_ep": memory_item_promote_ep,
        "memory_item_link_ep": memory_item_link_ep,
        "memory_item_unlink_ep": memory_item_unlink_ep,
        "memory_item_adopt_ep": memory_item_adopt_ep,
        "memory_item_ep": memory_item_ep,
        "memory_item_delete_ep": memory_item_delete_ep,
        "memory_hook_add_ep": memory_hook_add_ep,
        "memory_hook_ep": memory_hook_ep,
        "memory_hook_delete_ep": memory_hook_delete_ep,
        "memory_task_item_ep": memory_task_item_ep,
        "memory_task_complete_ep": memory_task_complete_ep,
        "memory_task_reopen_ep": memory_task_reopen_ep,
        "memory_reindex_ep": memory_reindex_ep,
        "memory_health_ep": memory_health_ep,
        "memory_maintain_ep": memory_maintain_ep,
        "memory_item_supersede_ep": memory_item_supersede_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/agent/memory", "GET", "agent_memory_ep"),
    ("/api/agent/memory/inspect", "GET", "agent_memory_inspect_ep"),
    ("/api/agent/memory/{memory_id}", "DELETE", "agent_memory_delete_ep"),
    ("/api/agent/memory/{memory_id}/retire", "POST", "agent_memory_retire_ep"),
    ("/api/memory/context", "GET", "memory_context_ep"),
    ("/api/memory/pinned", "GET", "memory_pinned_ep"),
    ("/api/memory/pinned/{entry_id}", "DELETE", "memory_pinned_delete_ep"),
    ("/api/memory/constitution", "PUT", "memory_constitution_ep"),
    ("/api/memory/profile", "PUT", "memory_profile_ep"),
    ("/api/memory/items/{item_id}/promote", "POST", "memory_item_promote_ep"),
    ("/api/memory/items/{item_id}/links", "POST", "memory_item_link_ep"),
    ("/api/memory/items/{item_id}/links", "DELETE", "memory_item_unlink_ep"),
    ("/api/memory/items/{item_id}/adopt", "POST", "memory_item_adopt_ep"),
    ("/api/memory/items/{item_id}", "PATCH", "memory_item_ep"),
    ("/api/memory/items/{item_id}", "DELETE", "memory_item_delete_ep"),
    ("/api/memory/hooks", "POST", "memory_hook_add_ep"),
    ("/api/memory/hooks/{item_id}", "PATCH", "memory_hook_ep"),
    ("/api/memory/hooks/{item_id}", "DELETE", "memory_hook_delete_ep"),
    ("/api/memory/taskbook/items/{key}", "PATCH", "memory_task_item_ep"),
    ("/api/memory/taskbook/items/{key}/complete", "POST", "memory_task_complete_ep"),
    ("/api/memory/taskbook/items/{key}/reopen", "POST", "memory_task_reopen_ep"),
    ("/api/memory/reindex", "POST", "memory_reindex_ep"),
    ("/api/memory/health", "GET", "memory_health_ep"),
    ("/api/memory/maintain", "POST", "memory_maintain_ep"),
    ("/api/memory/items/{item_id}/supersede", "POST", "memory_item_supersede_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配记忆路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["memory"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = ["build_router", "make_handlers"]
