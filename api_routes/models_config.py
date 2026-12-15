"""模型配置 / 预设 / 开发舱模型路由。

从 api.py 迁出最后 8 条高耦合配置路由：
- `/api/config` GET（当前生效配置装配）与 POST（切模型，复用 `_apply_config`）；
- `/api/model_presets*`（列表/保存/删除/一键激活）；
- `/api/agent/cockpit-model`（开发舱模型模式）。

行为与迁移前逐字一致：路径、方法、请求模型字段、状态码不变。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用配置/服务与 helper
（`_apply_config` / `_presets_payload` / `_cockpit_model_payload` / `check_ollama` /
`_load_secret` 等），保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class ConfigReq(BaseModel):
    provider: str = "mock"
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    embedding_provider: str = ""
    edit_confirm: Optional[bool] = None
    # 用户手填的上下文窗口（token）：>0 设置覆盖；=0 清除覆盖回到自动；None=不变
    context_window: Optional[int] = None
    # 能力确认：不传=不修改；可按 provider/model 持久化覆盖静态画像
    thinking_capability: Optional[str] = None
    vision_capability: Optional[str] = None
    video_capability: Optional[str] = None
    # 全局默认思考等级：off/low/medium/high 设置；''=清空回落默认；None=不变
    thinking_level: Optional[str] = None
    # AI 写权限：safe=仅项目内；high=允许非敏感外部路径。None=不变
    external_access_mode: Optional[str] = None
    # 桌面审批：strict=每次确认；user=同摘要30分钟复用；model=模型判断并留痕。None=不变
    desktop_approval_mode: Optional[str] = None
    # MCP 未证明只读：allow=放行并标记；reject=拒绝。None=不变
    mcp_unproven_mode: Optional[str] = None
    # 模型选择模式：'fixed'=固定用当前模型；'auto'=每轮按任务复杂度在本地/云端间自动路由
    llm_mode: Optional[str] = None
    # 自动模式下复杂任务使用的云端模型预设 id
    auto_cloud_preset_id: Optional[str] = None
    # 网络搜索 / URL 获取服务商配置：None=不变
    web_search_provider: Optional[str] = None
    web_search_api_key: Optional[str] = None
    web_search_api_url: Optional[str] = None
    web_search_prefer_builtin: Optional[bool] = None
    web_fetch_provider: Optional[str] = None
    web_fetch_api_key: Optional[str] = None
    web_fetch_api_url: Optional[str] = None
    # 长期记忆优化总开关（异步蒸馏 + 重要度/语义混合召回）：None=不变；True/False=显式设。默认关
    memory_optimized: Optional[bool] = None


class PresetReq(BaseModel):
    id: Optional[str] = None
    label: str
    provider: str
    model: str = ""
    base_url: str = ""
    context_window: Optional[int] = None
    # 可选：随预设一起保存到「当前项目」密钥库的 API Key（不回显）
    api_key: Optional[str] = None


class CockpitModelReq(BaseModel):
    # global=跟随全局；fixed=固定用 preset_id 指定的预设；
    # auto=Harness 按阶段/任务复杂度自选（升级目标为模型设置里的自动模式云端预设）。
    # 空串保持旧协议：给 preset_id 视为 fixed，不给视为 global。
    mode: str = ""
    preset_id: str = ""


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def get_config():
        """返回当前生效的模型配置（不回显 key）。"""
        prov = ctx.get_runtime("llm_provider") or ctx.LLM_PROVIDER
        emb = ctx.get_runtime("embedding_provider") or ctx.EMBEDDING_PROVIDER
        # Ollama 探测只做一次：它带 30s TTL 缓存，且不可达时单次就可能 ~2s。
        ollama_status = await run_in_threadpool(ctx.check_ollama)
        eff_model = (ctx.get_runtime("llm_model") or ctx.LLM_MODEL
                     or ctx.PROVIDERS.get(prov, {}).get("default_model", ""))
        _ctx_override = ctx.get_context_window_override(prov, eff_model)
        _cap_override = ctx.get_model_capability_override(prov, eff_model) or {}
        # 只认「当前厂商」的密钥来源：运行时 Key / 全局 LLM_API_KEY / 本厂商专用 env。
        # 不能把 DASHSCOPE_API_KEY、DEEPSEEK_API_KEY 无条件 OR 进来——那会让只配了
        # Qwen Key 的环境在切到 DeepSeek 后仍显示 has_key=true，把真正的缺 Key 盖住。
        _envk = ctx.PROVIDERS.get(prov, {}).get("api_key_env", "")
        has_key = bool(
            ctx.get_runtime("llm_api_key")
            or ctx.LLM_API_KEY
            or (_envk and os.getenv(_envk, ""))
            # 已保存到密钥库（项目库优先、全局库兜底）也算「有 Key」：只认运行时
            # 会让刚保存、尚未重建客户端的配置显示成未配置。
            or ctx._load_secret(ctx._project_root_or_error(), prov)
        )
        return {
            "llm_provider": prov,
            "llm_model": eff_model,
            "embedding_provider": emb,
            "has_key": has_key,
            "providers": list(ctx.PROVIDERS.keys()),
            # 前端模型设置弹窗渲染所需的厂商元信息（不含任何密钥）
            "provider_meta": {
                k: {
                    "label": v.get("label") or k,
                    "base_url": v.get("base_url", ""),
                    "default_model": v.get("default_model", ""),
                    "needs_key": bool(v.get("api_key_env")),
                    "cloud": bool(v.get("cloud")),
                }
                for k, v in ctx.PROVIDERS.items()
            },
            # 自定义端点当前填写的地址（provider=custom 时有值）
            "custom_base_url": ctx.get_runtime("llm_base_url") or "",
            # 用户手填的上下文窗口覆盖（0/缺省=自动：实时探测或内置画像）
            "context_window_override": _ctx_override or 0,
            # 当前模型能力：当前运行客户端一致时直接取其实例画像（含 Ollama 实时探测结果），
            # 否则按静态画像渲染（自定义覆盖优先级已在 model_capability 内处理）
            "capability": ctx._live_capability(prov, eff_model) or ctx.model_capability(prov, eff_model),
            # 全局默认思考等级（''=未覆盖，沿用二元开关旧行为）；逐请求覆盖优先于此。
            "thinking_level_default": ctx.get_thinking_level(),
            "capability_override": _cap_override,
            # 当前生效窗口的来源：custom 手填 / probe Ollama 实时探测 / profile 内置画像
            "context_source": ctx._context_source(prov, eff_model),
            "embedding_options": list(ctx.SUPPORTED_EMBEDDING_PROVIDERS),
            # 当前后端是否降级 + 可照做的指引（与 embedding_provider 同源，避免只显示「已选中」）
            "embedding_status": ctx._embedding_status(emb, ollama_status),
            "ingested_files": sorted(ctx._ingested_sources()),
            "code_root": ctx.get_runtime("code_root") or ctx.CODE_ROOT,
            "code_sources": ctx.count(ctx.projects.code_collection(ctx._request_project_id())),
            "project_rules_loaded": bool(ctx.get_runtime("project_rules")),
            "edit_confirm": ctx.edit_confirm_enabled(),
            "harness": {
                "policy_pack_version": ctx.POLICY_PACK_VERSION,
                "policy_pack_hash": ctx.policy_pack_hash(),
                "approval_ttl_seconds": ctx.APPROVAL_TTL_SECONDS,
                "capability_lease_renew_margin_s": ctx.CAPABILITY_LEASE_RENEW_MARGIN_S,
                "run_store_db": ctx.DEFAULT_DB_PATH,
                "eval_dir": ctx.EVAL_ROOT,
            },
            "build_time": ctx._build_time(),
            # 持久化配置损坏/服务暂不可达时不阻断启动，但把降级原因展示给用户。
            "warnings": ([ctx.get_runtime("llm_startup_warning")]
                         if ctx.get_runtime("llm_startup_warning") else []),
            "external_access_mode": ctx.get_external_access_mode(),
            "desktop_approval_mode": ctx.get_desktop_approval_mode(),
            "mcp_unproven_mode": ctx.get_mcp_unproven_mode(),
            # 网络搜索 / URL 获取服务商配置（密钥不回显，仅回 has_key）
            "web_search_provider": ctx.get_web_search_provider(),
            "web_search_api_url": ctx.get_web_search_api_url(),
            "web_search_api_urls": ctx.get_web_search_api_urls(),
            "web_search_has_key": bool(ctx.get_web_search_api_key()),
            "web_search_prefer_builtin": ctx.get_web_search_prefer_builtin(),
            "web_fetch_provider": ctx.get_web_fetch_provider(),
            "web_fetch_api_url": ctx.get_web_fetch_api_url(),
            "web_fetch_api_urls": ctx.get_web_fetch_api_urls(),
            "web_fetch_has_key": bool(ctx.get_web_fetch_api_key()),
            # 长期记忆优化总开关（异步蒸馏 + 混合召回）当前状态，供面板回显勾选
            "memory_optimized": ctx.get_memory_optimized(),
            # 透明学习习惯开关（独立于总开关，默认关）当前状态，供面板回显勾选
            "memory_learn": ctx.get_memory_learn(),
            # 模型选择模式 + 自动模式所用云端预设 + 已保存预设（含每预设 has_key）
            "llm_mode": ctx.get_runtime("llm_mode") or "fixed",
            "auto_cloud_preset_id": ctx.get_runtime("auto_cloud_preset_id") or "",
            "model_presets": ctx._presets_payload(),
            # 同步 urllib 探活放线程池，Ollama 不可达时不阻塞事件循环/拖慢面板打开
            "ollama_status": ollama_status,
        }

    async def set_config(req: ConfigReq):
        """页面内切换模型（含预设保存/自动模式开关的统一入口）。"""
        return await ctx._apply_config(req)

    async def list_model_presets():
        return {"ok": True, "presets": ctx._presets_payload()}

    async def save_model_preset_ep(req: PresetReq):
        """新增/更新命名模型预设；api_key（如有）存 preset:<id> 槽位（全局库 + 项目库）。"""
        preset, err = ctx.upsert_model_preset({
            "id": (req.id or "").strip(),
            "label": req.label,
            "provider": req.provider,
            "model": req.model,
            "base_url": req.base_url,
            "context_window": req.context_window or 0,
        })
        if err:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        if req.api_key:
            ctx._save_secret(ctx._project_root_or_error(), ctx._preset_secret_slot(preset["id"]), req.api_key)
        return {"ok": True, "presets": ctx._presets_payload()}

    async def delete_model_preset_ep(preset_id: str):
        removed = ctx.remove_model_preset(preset_id)
        # 自动模式正指向被删预设时退回固定默认，避免路由到不存在的配置
        if removed and (ctx.get_runtime("auto_cloud_preset_id") or "") == preset_id:
            ctx.set_runtime("auto_cloud_preset_id", "")
            ctx.save_state("auto_cloud_preset_id", "")
        # 开发舱固定模型正指向被删预设时回到「跟随全局模型」
        if removed and (ctx.get_runtime("cockpit_preset_id") or "") == preset_id:
            ctx.set_runtime("cockpit_preset_id", "")
            ctx.save_state("cockpit_preset_id", "")
            if ctx._cockpit_mode() == "fixed":
                ctx.set_runtime("cockpit_mode", "global")
                ctx.save_state("cockpit_mode", "global")
            for ck in [k for k in ctx._COCKPIT_LLM_CACHE if k[0] == preset_id]:
                ctx._COCKPIT_LLM_CACHE.pop(ck, None)
        if not removed:
            return JSONResponse({"ok": False, "error": "预设不存在。"}, status_code=404)
        return {"ok": True, "presets": ctx._presets_payload()}

    async def cockpit_model_get():
        """开发舱模型模式（全局/固定/自动）+ 可选预设（含当前项目 Key 状态）。"""
        return ctx._cockpit_model_payload()

    async def cockpit_model_set(req: CockpitModelReq):
        """设置开发舱模型模式；fixed/global 即时作用于 workflow* 会话，不影响问答模型。"""
        mode = (req.mode or "").strip()
        preset_id = (req.preset_id or "").strip()
        # 旧协议兼容：未显式给 mode 时，按 preset_id 有无推断
        if not mode:
            mode = "fixed" if preset_id else "global"
        if mode not in ctx._COCKPIT_MODES:
            return JSONResponse({"ok": False, "error": "模式仅支持 global / fixed / auto。"},
                                status_code=400)
        pid = ctx._ctx_project_id() or ""

        if mode == "global":
            ctx.set_runtime("cockpit_mode", "global")
            ctx.save_state("cockpit_mode", "global")
            # 保留 cockpit_preset_id：用户切回「固定」时仍是上次的预设；行为由 mode 决定
            ctx._restore_workflow_agents_global()
            return ctx._cockpit_model_payload()

        if mode == "auto":
            info = ctx._cockpit_auto_info(pid)
            if not info.get("available"):
                return JSONResponse({"ok": False, "error": info.get("reason") or "自动模式暂不可用。"},
                                    status_code=400)
            ctx.set_runtime("cockpit_mode", "auto")
            ctx.save_state("cockpit_mode", "auto")
            # auto 模式会话 Agent 本身保持全局模型；升级以逐任务 llm 覆盖发生，
            # 已存在的工作流会话要从旧的固定预设恢复为全局模型。
            ctx._restore_workflow_agents_global()
            # 预热强模型客户端（可能同步探活，丢线程池）；失败不阻断，首轮流式时再降级
            try:
                await run_in_threadpool(lambda: ctx._get_cockpit_auto_llm(pid))
            except Exception:
                pass
            return ctx._cockpit_model_payload()

        # mode == "fixed"
        preset = next((p for p in ctx.load_model_presets() if p["id"] == preset_id), None)
        if not preset:
            return JSONResponse({"ok": False, "error": "指定的模型预设不存在。"}, status_code=400)
        root = ctx._project_root_for(pid)
        env_name = ctx.PROVIDERS.get(preset["provider"], {}).get("api_key_env", "")
        has_key = bool(ctx._load_secret(root, ctx._preset_secret_slot(preset_id))
                       or (env_name and os.getenv(env_name, "")))
        if env_name and not has_key:
            return JSONResponse(
                {"ok": False,
                 "error": "该预设还没有保存 API Key，请先在对话台「模型设置」里为预设填好 Key。"},
                status_code=400)
        try:
            client = await run_in_threadpool(lambda: ctx._build_cockpit_llm(preset, root))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"模型客户端构造失败：{exc}"}, status_code=400)
        if client is None:
            return JSONResponse({"ok": False, "error": "该预设缺少可用的 API Key。"}, status_code=400)

        ctx.set_runtime("cockpit_mode", "fixed")
        ctx.save_state("cockpit_mode", "fixed")
        ctx.set_runtime("cockpit_preset_id", preset_id)
        ctx.save_state("cockpit_preset_id", preset_id)
        ctx._COCKPIT_LLM_CACHE[(preset_id, pid)] = client
        # 即时挂到本项目已存在的工作流会话 Agent（方案/规划/执行）；新建会话由 _agent_for 挂接
        for ag in ctx._current_project_workflow_agents():
            ag.llm = client
            ag.last_context = None
        return ctx._cockpit_model_payload()

    async def activate_model_preset_ep(preset_id: str):
        """一键激活预设：复用 /api/config 全套逻辑（探活/落盘/换客户端/清空会话）。"""
        match = next((p for p in ctx.load_model_presets() if p["id"] == preset_id), None)
        if not match:
            return JSONResponse({"ok": False, "error": "预设不存在。"}, status_code=404)
        root = ctx._project_root_or_error()
        slot = ctx._preset_secret_slot(match["id"])
        stored = ctx._load_secret(root, slot)
        # 兼容自动记住模型之前保存的厂商密钥：切走再切回来也无需重填。
        provider_key = ctx._load_secret(root, match["provider"])
        needs_key = bool(ctx.PROVIDERS.get(match["provider"], {}).get("api_key_env"))
        if needs_key and not (stored or provider_key) and not (
                ctx.get_runtime("llm_api_key") if (ctx.get_runtime("llm_provider") == match["provider"]) else ""):
            # 切过去也没有可用 key（环境变量除外，LLMClient 会兜底）：给出明确提示而非静默切空
            if not os.getenv(ctx.PROVIDERS[match["provider"]].get("api_key_env", ""), ""):
                return JSONResponse(
                    {"ok": False, "error": "该预设还没有保存 API Key，请在模型设置中填好 Key 后重新激活。"},
                    status_code=400)
        req = ConfigReq(
            provider=match["provider"],
            model=match["model"] or "",
            base_url=match.get("base_url") or "",
            api_key=stored or provider_key or "",
            context_window=match.get("context_window") or 0,
        )
        result = await ctx._apply_config(req)
        if isinstance(result, JSONResponse):
            return result
        return result

    return {
        "get_config": get_config,
        "set_config": set_config,
        "list_model_presets": list_model_presets,
        "save_model_preset_ep": save_model_preset_ep,
        "delete_model_preset_ep": delete_model_preset_ep,
        "cockpit_model_get": cockpit_model_get,
        "cockpit_model_set": cockpit_model_set,
        "activate_model_preset_ep": activate_model_preset_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/config", "GET", "get_config"),
    ("/api/config", "POST", "set_config"),
    ("/api/model_presets", "GET", "list_model_presets"),
    ("/api/model_presets", "POST", "save_model_preset_ep"),
    ("/api/model_presets/{preset_id}", "DELETE", "delete_model_preset_ep"),
    ("/api/agent/cockpit-model", "GET", "cockpit_model_get"),
    ("/api/agent/cockpit-model", "POST", "cockpit_model_set"),
    ("/api/model_presets/{preset_id}/activate", "POST", "activate_model_preset_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配模型配置路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["models"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "CockpitModelReq",
    "ConfigReq",
    "PresetReq",
    "build_router",
    "make_handlers",
]
