"""设置类路由：视觉模型 / Agent 容量 / 记忆开关 / 磁盘保留 / 网络设置 / Ollama 与模型开关。

从 api.py 按域迁出 14 条独立设置端点（不含 GET/POST /api/config 与模型预设/开发舱模型——
那三条与 `_apply_config` / `_presets_payload` / 开发舱 helper 强耦合，按
docs/backend-decomposition.md §16.4 的建议，待先拆函数后再迁）。

行为与迁移前逐字一致：路径、方法、请求模型字段、状态码不变。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用 helper/配置
（`_disk_retention_payload` / `_web_url_error` / `_ollama_ps` / `agent_capacity` 等），
保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

import os
import time
import urllib.error
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class VisionConfigReq(BaseModel):
    provider: str = ""
    model: str = ""


class AgentCapacityReq(BaseModel):
    # 默认全 0 = 不限（与 agent_runtime.capacity.DEFAULTS 保持一致）。
    # 0 是合法取值而非"未设置"：normalize_settings 对 0 原样保留，
    # 对负值 raise，对超上界夹到上界。前端 input 的 `min="0"` / `max="N"`
    # 与后端这套口径一致（tests/test_capacity_bounds_ui_backend_agree.py 锁住）。
    max_agents: int = 0
    main_max_steps: int = 0
    child_max_steps: int = 0
    # 2026-10：纠偏/续写默认也放开为 0（不限），与上面三项一致。
    # 此前是 2 —— 长任务会被 2 次纠偏掐断，而"同一提示重复"的风险已由
    # _MAX_FORMAT_STALLS / 连续失败熔断 / 取消 / 截止时间各自兜住。
    max_nudges: int = 0
    max_final_continuations: int = 0
    task_token_budget: int = 0
    local_auto_limit: bool = True


class MemorySettingsReq(BaseModel):
    memory_optimized: Optional[bool] = None
    memory_learn: Optional[bool] = None
    memory_v2: Optional[bool] = None
    memory_model: Optional[str] = None
    memory_semantic: Optional[bool] = None
    memory_check_interval_minutes: Optional[int] = None


class DiskRetentionSettingsReq(BaseModel):
    interval_days: Optional[int] = None
    idle_days: Optional[int] = None
    whitelist: Optional[list[str]] = None


class DiskRetentionRunReq(BaseModel):
    apply: bool = False
    confirm: bool = False
    include_orphans: bool = False


class WebSettingsReq(BaseModel):
    web_search_provider: Optional[str] = None
    web_search_api_key: Optional[str] = None
    web_search_api_url: Optional[str] = None
    web_search_prefer_builtin: Optional[bool] = None
    web_fetch_provider: Optional[str] = None
    web_fetch_api_key: Optional[str] = None
    web_fetch_api_url: Optional[str] = None


class ContextLookupReq(BaseModel):
    model: str = ""
    provider: str = ""


class ModelPowerReq(BaseModel):
    action: str = "off"  # off=立即卸载所有驻留模型释放显存；on=预加载当前配置所需模型


def _task_token_budget_floor_now(ctx):
    """按本次实测提示词体积现算下界；量不到时退回启动基线。"""
    try:
        return ctx.agent_capacity.task_token_budget_floor(ctx.minimal_prompt_chars())
    except Exception:  # noqa: BLE001 - 量不到提示词不能挡住设置页
        return ctx.agent_capacity.MIN_TASK_TOKEN_BUDGET


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def get_vision_config():
        """视觉模型设置：显式指定用于视频/图片分析的模型，跨重启持久化。

        未显式配置时返回空，前端据此展示「跟随主模型」。
        """
        from agent_runtime.vision import _vision_source
        provider, model, source = _vision_source()
        return {
            "ok": True,
            "vision_provider": ctx.get_runtime("vision_provider") or "",
            "vision_model": ctx.get_runtime("vision_model") or "",
            "effective_provider": provider,
            "effective_model": model,
            "source": source,
        }

    async def set_vision_config(req: VisionConfigReq):
        """保存视觉模型选择。model 为空表示清除、回落到「跟随主模型/环境变量」。"""
        model = (req.model or "").strip()
        provider = (req.provider or "").strip()
        if model:
            # 校验 provider 合法（沿用主模型 provider 集合）
            if provider and provider not in ctx.PROVIDERS:
                return JSONResponse(
                    {"ok": False, "error": f"未知的视觉模型厂商：{provider}。"},
                    status_code=400)
            ctx.set_runtime("vision_provider", provider)
            ctx.set_runtime("vision_model", model)
            ctx.save_state("vision_provider", provider)
            ctx.save_state("vision_model", model)
        else:
            ctx._RUNTIME.pop("vision_provider", None)
            ctx._RUNTIME.pop("vision_model", None)
            ctx.save_state("vision_provider", "")
            ctx.save_state("vision_model", "")
        from agent_runtime.vision import _vision_source
        p, m, source = _vision_source()
        return {"ok": True, "effective_provider": p, "effective_model": m, "source": source}

    async def get_agent_capacity():
        # 读取路径用**逐字段**归一化：一个过期字段只调整它自己，不牵连其它护栏。
        # 同时把调整记录下发给设置页，回答「我原来的值去哪了」。
        settings, capacity_adjustments = ctx.agent_capacity.get_settings_with_adjustments()
        provider = str(ctx.get_runtime("llm_provider") or ctx.LLM_PROVIDER).lower()
        model = str(ctx.get_runtime("llm_model") or ctx.LLM_MODEL or "")
        base_url = str(ctx.get_runtime("llm_base_url")
                       or ctx.PROVIDERS.get(provider, {}).get("base_url", ""))
        host = (urlsplit(base_url).hostname or "").lower()
        local_endpoint = host in {"localhost", "127.0.0.1", "::1"}
        snapshot = await run_in_threadpool(ctx.agent_capacity.gpu_snapshot)
        model_memory = await run_in_threadpool(
            ctx.agent_capacity.local_model_memory_snapshot,
            provider, base_url, 2.0) if local_endpoint else {
                "available": False, "provider": provider, "models": []}
        profile = ctx.local_runtime.resource_profile(provider, model, base_url)
        auto_parallel_limit = (
            profile.max_parallel if profile.local and local_endpoint
            and snapshot.get("available") and settings.get("local_auto_limit") else None
        )
        return {
            "ok": True,
            "settings": settings,
            # 读取路径做过哪些逐字段调整。空数组 = 存盘值与当前规则一致。
            # 每项：field / reason / original / adjusted / floor（见
            # `capacity.normalize_settings_lenient`）。设置页据此告诉用户
            # 「原来的 21576 已按新下界上调」，而不是让他对着一排数字猜。
            "settings_invalid": capacity_adjustments,
            # ⚠⚠ **边界由后端下发，前端不自己写数字。**
            # 之前前端 input 把 max 硬编码在模板里，后端 normalize_settings 另外写一套，
            # 两边靠一条锁测试保证相等。相等不等于单源：哪天后端改上界，前端不改，
            # 那条测试会红 —— 但红色是「事后报警」，不是「前端自动跟着变」。
            #
            # 下发之后：前端读这个字段设置 input 的 max，后端 `_clamp` 用同一批常量，
            # 两边不可能不一致。锁测试仍然保留（它现在比对「载荷 ranges vs 界面 max」），
            # 但比对的双方都来自后端 —— 那才是真正的单源。
            "ranges": {
                "max_agents": ctx.agent_capacity.MAX_AGENTS_CAP,
                "main_max_steps": ctx.agent_capacity.MAX_STEPS_CAP,
                "child_max_steps": ctx.agent_capacity.MAX_STEPS_CAP,
                "max_nudges": ctx.agent_capacity.MAX_NUDGES_CAP,
                "max_final_continuations": ctx.agent_capacity.MAX_NUDGES_CAP,
                "task_token_budget": ctx.agent_capacity.MAX_TOKEN_BUDGET_CAP,
                # ⚠ 下界与上界一起下发。实测填 5000 会让**任何问题都答不了**
                # （第一轮 preflight 就 False，模型一次都不被调用），
                # 而界面不报错、设置页不提示 —— 根因完全不可见。
                # 前端读到它就能在输入框上标出「至少要这么多」。
                "task_token_budget_min": _task_token_budget_floor_now(ctx),
            },
            "model": {"provider": provider, "name": model, "local_endpoint": local_endpoint},
            "resources": snapshot,
            "loaded_models": model_memory,
            "effective_local_parallelism": auto_parallel_limit,
            "resource_note": (
                "读取本机 NVIDIA 每卡与进程显存；Ollama 另显示 /api/ps 模型显存。并发为估算值，跨卡切分和上下文缓存会影响实际容量；远程集群无法从本机读取。"
                if local_endpoint else
                "当前模型端点不在本机；服务端/集群资源不可由本机显卡探测，使用你设定的上限。"
            ),
        }

    async def set_agent_capacity(req: AgentCapacityReq):
        # ⚠⚠ 这里只拒**负值**，不再拒超上界。
        # 原先是 `0 <= x <= 上界`，把 5000 判成 400。但「想设很多」是合理意图，
        # 拒掉不合理；超上界由 `normalize_settings` 夹到上界（5000 -> 1000），
        # 语义仍是「收紧」，用户得到的也是他能用的最大值。
        # 而这个「夹」只有一个权威实现（capacity.py 的 _clamp），不在这里重复一遍
        # —— 重复就会漂移，而漂移的方向正好是「界面放行、后端拒绝」。
        if req.max_agents < 0:
            return JSONResponse({"ok": False, "error": "最大 Agent 数不能为负；0（不设限制）或 1–64。"}, status_code=400)
        if req.main_max_steps < 0:
            return JSONResponse({"ok": False, "error": "主 Agent 工具步数不能为负；0（不设限制）或 1–1000。"}, status_code=400)
        if req.child_max_steps < 0:
            return JSONResponse({"ok": False, "error": "子 Agent 工具步数不能为负；0（不设限制）或 1–1000。"}, status_code=400)
        if req.max_nudges < 0 or req.max_final_continuations < 0:
            return JSONResponse({"ok": False, "error": "自动纠偏和最终续写次数不能为负；0（不限）或 1–1000。"}, status_code=400)
        if req.task_token_budget < 0:
            return JSONResponse({"ok": False, "error": "任务 Token 上限不能为负；0（不设限制）或 1–10000000。"}, status_code=400)
        fields = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        # 上面的逐字段校验已经挡掉负值与超上界，正常情况下走不到这里。
        # 但 `normalize_settings` 对负值是 **raise**（`agent_runtime.capacity` 的
        # 契约：请求边界靠它拒绝，读取路径自己 try 住）。所以这里也要接住 ——
        # 否则某个漏网字段（例如将来新增的字段忘了加校验）会让整请求 500，
        # 而用户看到的是「服务异常」而不是「这个数不合法」。
        try:
            prompt_chars = ctx.minimal_prompt_chars()
        except Exception:  # noqa: BLE001 - 量不到就走基线，不能让设置页 500
            prompt_chars = None
        try:
            settings = ctx.agent_capacity.normalize_settings(
                fields, prompt_chars=prompt_chars)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        ctx.set_runtime(ctx.agent_capacity.SETTING_KEY, settings)
        ctx.save_state(ctx.agent_capacity.SETTING_KEY, settings)
        return {"ok": True, "settings": settings}

    async def get_memory_settings():
        return {"ok": True, "memory_optimized": ctx.get_memory_optimized(),
                "memory_learn": ctx.get_memory_learn(),
                "memory_v2": ctx.get_memory_v2(),
                "memory_model": ctx.get_memory_model(),
                "memory_semantic": ctx.get_memory_semantic(),
                "memory_check_interval_minutes": ctx.get_memory_check_interval()}

    async def set_memory_settings(req: MemorySettingsReq):
        if req.memory_optimized is not None:
            ctx.set_memory_optimized(req.memory_optimized)
        if req.memory_learn is not None:
            ctx.set_memory_learn(req.memory_learn)
        if req.memory_v2 is not None:
            ctx.set_memory_v2(req.memory_v2)
        if req.memory_model is not None:
            ctx.set_memory_model(req.memory_model)
        if req.memory_check_interval_minutes is not None:
            ctx.set_memory_check_interval(req.memory_check_interval_minutes)
        return {"ok": True, "memory_optimized": ctx.get_memory_optimized(),
                "memory_learn": ctx.get_memory_learn(),
                "memory_v2": ctx.get_memory_v2(),
                "memory_model": ctx.get_memory_model(),
                "memory_semantic": ctx.get_memory_semantic(),
                "memory_check_interval_minutes": ctx.get_memory_check_interval()}

    async def get_disk_retention():
        return ctx._disk_retention_payload()

    async def set_disk_retention_settings(req: DiskRetentionSettingsReq):
        from agent_runtime import disk_retention
        state_root = ctx._disk_state_root()
        merged = disk_retention.load_settings_file(state_root)
        # 只覆盖请求里出现的字段：面板一次只改一格时不能把另外两格写回默认值。
        for field in ("interval_days", "idle_days", "whitelist"):
            value = getattr(req, field, None)
            if value is not None:
                merged[field] = value
        saved = disk_retention.save_settings_file(state_root, merged)
        payload = ctx._disk_retention_payload()
        payload["settings"] = saved      # 回读一次并覆盖：面板显示的就是真正生效（夹过界）的值
        return payload

    async def run_disk_retention(req: DiskRetentionRunReq):
        """一次回收：`apply=False` 只出计划（重新扫描走这条），`apply=True` 真删除。

        真删除必须带 `confirm`，与 `/api/memory/maintain` 同一道闸 —— 面板上那是
        一个要点两次的按钮，不是一个键盘宏能触发的东西。
        """
        from agent_runtime import disk_retention
        if req.apply:
            from agent_runtime.memory import gates
            try:
                gates.require_confirm(bool(req.confirm), "磁盘回收")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        state_root = ctx._disk_state_root()
        if not os.path.isdir(state_root):
            raise HTTPException(status_code=409, detail="状态目录不存在：没有可回收的副本")
        settings = disk_retention.load_settings_file(state_root)
        project_root = str(ctx.get_runtime("code_root") or ctx.CODE_ROOT or "")
        out = await run_in_threadpool(
            disk_retention.run_once, state_root, project_root,
            settings=settings, apply=bool(req.apply), trigger="manual",
            include_orphans=bool(req.include_orphans))
        return {"ok": True, "applied": out["applied"], "dry_run": out["dry_run"],
                "plan": out["plan"], "result": out["result"], "record": out["record"],
                "items": out["items"][:80], "blocked": out["blocked"][:80],
                "settings": out["settings"]}

    async def set_web_settings(req: WebSettingsReq):
        error = ctx._web_url_error(req)
        if error:
            return JSONResponse({"ok": False, "error": error}, status_code=400)
        ctx._apply_web_settings_fields(req)
        return {
            "ok": True,
            "warnings": [],
            "web_search_provider": ctx.get_web_search_provider(),
            "web_search_api_url": ctx.get_web_search_api_url(),
            "web_search_api_urls": ctx.get_web_search_api_urls(),
            "web_search_has_key": bool(ctx.get_web_search_api_key()),
            "web_search_prefer_builtin": ctx.get_web_search_prefer_builtin(),
            "web_fetch_provider": ctx.get_web_fetch_provider(),
            "web_fetch_api_url": ctx.get_web_fetch_api_url(),
            "web_fetch_api_urls": ctx.get_web_fetch_api_urls(),
            "web_fetch_has_key": bool(ctx.get_web_fetch_api_key()),
            # 回传当前模型：保存搜索设置不应改变它，前端可据此核对。
            "llm_provider": ctx.get_runtime("llm_provider") or ctx.LLM_PROVIDER,
            "llm_model": ctx.get_runtime("llm_model") or ctx.LLM_MODEL,
        }

    async def ollama_probe_ep(model: str = ""):
        """实时探测已安装 Ollama 模型的上下文窗口（/api/show），强制绕过缓存。

        供模型设置弹窗的「实时探测」按钮使用；服务/模型不可达时 ok=False，
        不阻塞设置流程（前端可退回手填或内置画像）。
        """
        name = (model or "").strip()
        if not name:
            return {"ok": False, "error": "缺少模型名称。"}
        win = await run_in_threadpool(lambda: ctx.probe_ollama_context(name, force=True))
        if not win:
            return {"ok": False, "error": f"未能从 Ollama 探测到 {name} 的窗口（模型未安装或 Ollama 未启动）。"}
        return {"ok": True, "model": name, "context_window": int(win)}

    async def model_context_lookup_ep(req: ContextLookupReq):
        """联网搜索模型公开的上下文窗口（用户在设置里主动触发，不受联网开关约束）。

        搜索后端无需 Key（DuckDuckGo/Bing），结果只做数字提取并给出处，
        最终采用与否由用户在弹窗里确认——不自动写配置。
        """
        name = (req.model or "").strip()
        if not name:
            return {"ok": False, "error": "缺少模型名称。"}
        hint = " ollama" if req.provider == "ollama" else ""
        query = f'"{name}"{hint} context length 上下文窗口 tokens'
        try:
            raw = await run_in_threadpool(ctx.web_search, query)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"联网搜索失败：{e}", "query": query}
        candidates = ctx._extract_context_candidates(raw)
        if not candidates:
            return {"ok": False, "error": "搜索结果中未识别到可信的窗口数值，请手动填写。", "query": query}
        return {"ok": True, "query": query, "best": candidates[0]["tokens"],
                "candidates": candidates}

    async def model_status_ep():
        """查询 Ollama 当前驻留模型与显存占用，供前端"模型开关"展示。"""
        prov = ctx.get_runtime("llm_provider") or ctx.LLM_PROVIDER
        emb = ctx.get_runtime("embedding_provider") or ctx.EMBEDDING_PROVIDER
        try:
            models = await run_in_threadpool(ctx._ollama_ps)
        except Exception as e:  # noqa: BLE001
            return {
                "reachable": False, "loaded": [], "vram_gb": 0,
                "needs_ollama": prov == "ollama" or emb == "ollama",
                "error": f"{type(e).__name__}: {e}",
            }
        loaded = [ctx._format_ps_model(m) for m in models]
        return {
            "reachable": True,
            "loaded": loaded,
            "vram_gb": round(sum(m["size_vram_gb"] for m in loaded), 2),
            "needs_ollama": prov == "ollama" or emb == "ollama",
            "needed_models": ctx._ollama_needed_models(),
        }

    async def model_power_ep(req: ModelPowerReq):
        """模型开关：off 卸载全部驻留模型（释放显存，下次对话自动重载）；on 预加载。"""
        if req.action not in ("off", "on"):
            return JSONResponse({"ok": False, "error": f"未知 action: {req.action}"}, status_code=400)
        try:
            if req.action == "off":
                # 卸载当前所有驻留模型（一台单机一个 Ollama，Agent 工作台 是主要使用方；
                # 只动 /api/ps 里实际驻留的，不会影响未加载的模型）
                resident = await run_in_threadpool(ctx._ollama_ps)
                names = [m.get("name") or m.get("model") for m in resident]
                unloaded, errors = [], []
                for name in [n for n in names if n]:
                    ok, err = await run_in_threadpool(ctx._ollama_keep_alive, name, 0)
                    (unloaded if ok else errors).append(name if ok else f"{name}（{err}）")
                result = {"ok": not errors, "action": "off", "unloaded": unloaded}
                if errors:
                    result["error"] = "部分模型卸载失败：" + "、".join(errors)
                # keep_alive=0 后大模型 runner 释放显存需要几秒（/api/ps 会短暂显示
                # Stopping...），轮询等待最多 15s，让前端拿到的就是"已清空"的终态
                if unloaded:
                    deadline = time.time() + 15
                    while time.time() < deadline:
                        still = await run_in_threadpool(ctx._ollama_ps)
                        if not still:
                            break
                        await run_in_threadpool(time.sleep, 1)
            else:
                wanted = ctx._ollama_needed_models()
                if not wanted:
                    return {
                        "ok": False,
                        "error": "当前 Provider 不是 Ollama（云端/演示模型不占本机显存），无需预加载。",
                    }

                # VRAM 安全校验：避免预加载超过单卡可用显存的模型，导致 Windows TDR/黑屏。
                # Ollama 默认把模型加载到一张 GPU 上，故取单卡最大空闲显存（而非多卡总和）。
                # 若探测不到 GPU（free_mb=0），回退到当前行为，由 Ollama 自己处理 CPU 路径。
                PRELOAD_VRAM_HEADROOM_MB = 2048
                mem = ctx.gpu.memory_info() or {}
                gpus = mem.get("gpus") or []
                free_mb = max((g.get("free_mb", 0) for g in gpus), default=0) if gpus else 0
                safe_mb = max(0, free_mb - PRELOAD_VRAM_HEADROOM_MB)
                tags_sizes = await run_in_threadpool(ctx._ollama_model_sizes)

                to_preload, skipped = [], []
                for name in wanted:
                    size_bytes = ctx._match_model_size(name, tags_sizes)
                    size_mb = size_bytes / (1024 * 1024)
                    if free_mb > 0 and size_mb > safe_mb:
                        skipped.append({
                            "name": name,
                            "size_gb": round(size_mb / 1024, 2),
                            "free_gb": round(free_mb / 1024, 2),
                        })
                    else:
                        to_preload.append(name)

                loaded, errors = [], []
                for name in to_preload:
                    ok, err = await run_in_threadpool(ctx._ollama_keep_alive, name, ctx._preload_keep_alive())
                    (loaded if ok else errors).append(name if ok else f"{name}（{err}）")

                result = {
                    "ok": not errors and not skipped,
                    "action": "on",
                    "preloaded": loaded,
                    "skipped": skipped,
                }
                parts = []
                if skipped:
                    msgs = [f"{s['name']}（{s['size_gb']} GB）超过可用显存 {s['free_gb']} GB" for s in skipped]
                    parts.append("以下模型因显存不足已跳过预加载，避免系统黑屏/驱动超时：" + "、".join(msgs))
                if errors:
                    parts.append("部分模型预加载失败：" + "、".join(errors))
                if parts:
                    result["error"] = "；".join(parts)
            # 回读最新驻留状态，前端直接渲染
            models = await run_in_threadpool(ctx._ollama_ps)
            result["loaded"] = [ctx._format_ps_model(m) for m in models]
            result["vram_gb"] = round(sum(m["size_vram_gb"] for m in result["loaded"]), 2)
            return result
        except urllib.error.URLError as e:
            return JSONResponse({"ok": False, "error": f"无法连接 Ollama：{e.reason}"}, status_code=400)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": f"{type(e).__name__}: {e}"}, status_code=400)

    return {
        "get_vision_config": get_vision_config,
        "set_vision_config": set_vision_config,
        "get_agent_capacity": get_agent_capacity,
        "set_agent_capacity": set_agent_capacity,
        "get_memory_settings": get_memory_settings,
        "set_memory_settings": set_memory_settings,
        "get_disk_retention": get_disk_retention,
        "set_disk_retention_settings": set_disk_retention_settings,
        "run_disk_retention": run_disk_retention,
        "set_web_settings": set_web_settings,
        "ollama_probe_ep": ollama_probe_ep,
        "model_context_lookup_ep": model_context_lookup_ep,
        "model_status_ep": model_status_ep,
        "model_power_ep": model_power_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/vision/config", "GET", "get_vision_config"),
    ("/api/vision/config", "POST", "set_vision_config"),
    ("/api/agent-capacity", "GET", "get_agent_capacity"),
    ("/api/agent-capacity", "POST", "set_agent_capacity"),
    ("/api/memory-settings", "GET", "get_memory_settings"),
    ("/api/memory-settings", "POST", "set_memory_settings"),
    ("/api/disk-retention", "GET", "get_disk_retention"),
    ("/api/disk-retention/settings", "POST", "set_disk_retention_settings"),
    ("/api/disk-retention/run", "POST", "run_disk_retention"),
    ("/api/web-settings", "POST", "set_web_settings"),
    ("/api/ollama/probe", "GET", "ollama_probe_ep"),
    ("/api/model_context_lookup", "POST", "model_context_lookup_ep"),
    ("/api/model_status", "GET", "model_status_ep"),
    ("/api/model_power", "POST", "model_power_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配设置类路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["config"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "AgentCapacityReq",
    "ContextLookupReq",
    "DiskRetentionRunReq",
    "DiskRetentionSettingsReq",
    "MemorySettingsReq",
    "ModelPowerReq",
    "VisionConfigReq",
    "WebSettingsReq",
    "build_router",
    "make_handlers",
]
