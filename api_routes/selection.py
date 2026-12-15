"""选区 AI 与提示词增强：两条「直连 LLM、不进 ReAct」的快通道。

从 api.py 迁出 2 条路由（顺序与原文件一致）：
- `/api/enhance_prompt`：把用户草稿改写成更利于检索回答的提示词（LLM 优先，本地规则兜底）；
- `/api/selection_ai`：IDE 选区「只输出可替换纯代码」的单轮流式改写。

行为与迁移前逐字一致：路径、方法、请求模型字段、长度护栏、状态码、SSE 帧序不变。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`get_runtime` / `LLMClient` / `check_ollama` / `_ollama_down_stream` /
`list_tasks` / `validate_task_scope` / `skill_for_engine` 等），
保证测试对 api 模块属性的 monkeypatch 继续生效。

`SelectionAiReq`、`SELECTION_*` 与 `_selection_rewrite_messages` 在 api.py
以同名 re-export 保留（`tests/test_selection_ai.py` 直接从 `api` 取用）。
"""
from __future__ import annotations

import json
import os

from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class EnhancePromptReq(BaseModel):
    prompt: str


# ---------------------------------------------------------------- P2：选区 AI（直连快通道）
class SelectionAiReq(BaseModel):
    path: str
    lang: str = "text"
    start_line: int = 0
    end_line: int = 0
    selection: str
    instruction: str = ""
    file_context: str = ""
    mode: str = "rewrite"
    task_id: str = ""
    task_region: str = ""
    allowed_paths: list = []
    verification: list = []
    engine: str = "godot"


SELECTION_MAX_CHARS = 40_000
SELECTION_CTX_MAX_CHARS = 60_000
SELECTION_INSTR_MAX_CHARS = 4_000


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    def _local_enhance(draft: str) -> str:
        """无可用模型时的确定性兜底：在草稿后追加结构化检索与输出约束。"""
        return (
            f"{draft}\n\n"
            "（本地增强：请基于本地代码库检索后回答——优先用 search_code / read_file / grep 定位相关实现并引用"
            "文件与行号；若涉及报错先定位来源再给修复；输出分点、关键处附代码片段或路径。）"
        )

    async def enhance_prompt_ep(req: EnhancePromptReq):
        """增强提示词：把用户草稿重写成更清晰、更利于 Agent 检索回答的提示词。
        优先用已配置的 LLM 重写；未配置可用模型或调用失败时，降级为本地规则增强（仍可用）。"""
        draft = (req.prompt or "").strip()
        if not draft:
            return JSONResponse({"ok": False, "error": "请输入要增强的提示词。"}, status_code=400)

        provider = ctx.get_runtime("llm_provider") or ctx.LLM_PROVIDER
        usable = provider != "mock"
        envk = ctx.PROVIDERS.get(provider, {}).get("api_key_env", "")
        if usable and envk:
            key = ctx.get_runtime("llm_api_key") or ctx.LLM_API_KEY or os.getenv(envk, "")
            usable = bool(key)

        note = ""
        if usable:
            try:
                sys_p = (
                    "你是提示词优化助手。用户会给你一段针对「本地代码库 RAG 问答 Agent」的原始提问草稿。"
                    "请把这段草稿改写为一条更清晰、更具体、更利于 Agent 检索与回答的提示词。要求：\n"
                    "1. 保留用户原意，不要臆造代码库里不存在的文件/函数/路径。\n"
                    "2. 明确意图（定位代码 / 解释逻辑 / 诊断报错 / 总结 / 对比 等）。\n"
                    "3. 补充约束：涉及的语言、模块、文件类型，以及期望输出形式（代码片段 / 步骤 / 表格）。\n"
                    "4. 若草稿过短或含糊，可合理补全上下文，但用「(推测)」标注补全部分。\n"
                    "5. 只输出改写后的提示词本身，不要解释、不要任何前缀或引号包裹。"
                )
                # LLMClient 构造可能同步探活、chat 本身是阻塞网络：整体放线程池避免阻塞事件循环
                enhanced = await run_in_threadpool(lambda: ctx.LLMClient().chat([
                    {"role": "system", "content": sys_p},
                    {"role": "user", "content": "原始草稿：\n" + draft},
                ], stream=False))
                enhanced = (enhanced or "").strip()
                if enhanced:
                    return {"ok": True, "mode": "llm", "enhanced": enhanced}
            except Exception as e:
                note = f"LLM 重写失败（{type(e).__name__}: {str(e)[:160]}），已改用本地规则增强。"
        else:
            note = "未检测到可用模型（mock 模式或未配置 API Key），已用本地规则增强；在 ⚙ 模型设置 配置模型后可获得 LLM 重写。"

        return {"ok": True, "mode": "local", "enhanced": _local_enhance(draft), "note": note}

    def _selection_rewrite_messages(req: SelectionAiReq) -> list[dict]:
        """构造"只输出替换代码"的强约束对话。选区代码是焦点，文件全文仅作上下文参考。"""
        lang = (req.lang or "text").strip() or "text"
        instr = (req.instruction or "").strip() or "在不改变对外行为的前提下优化这段代码、修正明显问题。"
        sys_p = (
            f"你是资深 {lang} 工程师，正在 IDE 中协助用户就地改写选中的代码片段。严格遵守：\n"
            "1. 只输出用于【替换选中片段】的完整代码本身；不要 markdown 代码围栏、不要解释、"
            "不要任何前后缀文字、不要输出选区之外的文件代码。\n"
            "2. 保持该语言与原片段一致的缩进与命名风格；除非用户明确要求，不要改动选区对外暴露的"
            "类名/函数名/签名/公共类型。\n"
            "3. 即使需求牵涉更大范围，也只给出替换该片段所需的代码，不输出任何说明。"
        )
        if req.task_region or req.allowed_paths:
            scope = req.task_region or "未指定"
            allowed = ", ".join(str(x) for x in req.allowed_paths) or scope
            verify = ", ".join(str(x) for x in req.verification) or "保存后执行项目验证"
            sys_p += (f"\n4. 当前任务分区：{scope}；允许路径：{allowed}。"
                      f"不要提出或依赖范围外文件的修改；修改后验证：{verify}。")
        adapter = ctx.skill_for_engine(req.engine)
        if adapter:
            sys_p += "\n\n引擎适配 Skill（必须遵守）：\n" + adapter
        loc = f"第 {req.start_line}–{req.end_line} 行" if req.start_line and req.end_line else "行号未知"
        parts = [
            f"文件：{req.path}",
            f"语言：{lang}",
            f"选区位置：{loc}",
        ]
        ctx_text = (req.file_context or "").strip()
        if ctx_text:
            parts.append(
                "文件内容参考（仅帮助理解上下文，禁止原样输出选区之外的部分）：\n"
                f"```{lang}\n{ctx_text}\n```"
            )
        parts.append("选中的代码：\n" + f"```{lang}\n{req.selection}\n```")
        parts.append("改写要求：" + instr)
        return [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": "\n\n".join(parts)},
        ]

    async def selection_ai_ep(req: SelectionAiReq):
        """P2 选区"改写"快通道：直连 LLM 单轮流式，强约束只产出可替换的纯代码。
        解释/Review/自由提问仍走 /api/chat（ReAct agent，可检索项目并引用行号）。"""
        if not (req.selection or "").strip():
            return JSONResponse({"ok": False, "error": "选区为空，请先在编辑器中选中代码。"}, status_code=400)
        if len(req.selection) > SELECTION_MAX_CHARS:
            return JSONResponse(
                {"ok": False, "error": f"选区过长（{len(req.selection)} 字符），上限 {SELECTION_MAX_CHARS} 字符。"},
                status_code=413,
            )
        if len(req.file_context or "") > SELECTION_CTX_MAX_CHARS:
            return JSONResponse({"ok": False, "error": "文件上下文过长，请缩小选区后重试。"}, status_code=413)
        if len(req.instruction or "") > SELECTION_INSTR_MAX_CHARS:
            return JSONResponse({"ok": False, "error": "改写指令过长。"}, status_code=413)

        # 选区改写同样必须受任务分区约束，避免模型绕过保存接口修改越权文件。
        if req.task_id:
            root = ctx._project_root_or_error()
            if not root:
                return JSONResponse({"ok": False, "error": "未配置代码库，无法校验任务范围。"}, status_code=400)
            rows = [x for x in ctx.list_tasks(root) if str(x.get("id")) == str(req.task_id)]
            if not rows:
                return JSONResponse({"ok": False, "error": "任务不存在。"}, status_code=422)
            task = rows[0]
            scope = ctx.validate_task_scope(root, {**task, "files": [req.path]})
            if not scope["ok"]:
                return JSONResponse({"ok": False, "error": "选区文件不在任务范围内。", "scope": scope}, status_code=422)

        # 进入 SSE 前做可用性预检，错误才能以 JSON 直接返回（与 /api/chat 的图片校验同理）
        provider = ctx.get_runtime("llm_provider") or ctx.LLM_PROVIDER
        if provider == "mock":
            return JSONResponse(
                {"ok": False, "error": "当前为离线演示（mock）模式，未配置可用模型；请到「⚙ 模型设置」选择模型后再用选区 AI。"},
                status_code=409,
            )
        envk = ctx.PROVIDERS.get(provider, {}).get("api_key_env", "")
        if envk:
            key = ctx.get_runtime("llm_api_key") or ctx.LLM_API_KEY or os.getenv(envk, "")
            if not key:
                return JSONResponse(
                    {"ok": False, "error": f"当前供应商 {provider} 未配置 API Key；请到「⚙ 模型设置」填写。"},
                    status_code=409,
                )
        if provider == "ollama":
            try:
                _ol = await run_in_threadpool(ctx.check_ollama)
            except Exception:  # noqa: BLE001
                _ol = None
            if _ol is not None and not _ol["reachable"]:
                return StreamingResponse(ctx._ollama_down_stream(_ol["guidance"]), media_type="text/event-stream", headers=ctx.SSE_HEADERS)

        req.selection = req.selection.replace("\r\n", "\n").rstrip("\n")
        messages = _selection_rewrite_messages(req)

        def event_stream():
            # 同问答 SSE：llm._ollama_chat 内部已持 owner="ollama" 租约，此处禁止二次申请
            try:
                client = ctx.LLMClient()
                acc: list[str] = []
                for tok in client.chat(messages, stream=True, temperature=0.2):
                    if not tok:
                        continue
                    acc.append(tok)
                    yield f"data: {json.dumps({'type': 'token', 'text': tok}, ensure_ascii=False)}\n\n"
                text = "".join(acc).strip()
                yield f"data: {json.dumps({'type': 'final', 'text': text}, ensure_ascii=False)}\n\n"
            except Exception as e:  # noqa: BLE001
                err_msg = f"{type(e).__name__}: {e}"
                print(f"[selection_ai] LLM stream failed: {err_msg}", flush=True)
                yield f"data: {json.dumps({'type': 'final', 'text': f'模型无响应：{err_msg[:300]}。请到「⚙ 模型设置」换一个能加载的模型再试。'}, ensure_ascii=False)}\n\n"
            yield 'data: {"type":"done"}\n\n'

        return StreamingResponse(event_stream(), media_type="text/event-stream", headers=ctx.SSE_HEADERS)

    return {
        "enhance_prompt_ep": enhance_prompt_ep,
        "selection_ai_ep": selection_ai_ep,
        "_local_enhance": _local_enhance,
        "_selection_rewrite_messages": _selection_rewrite_messages,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/enhance_prompt", "POST", "enhance_prompt_ep"),
    ("/api/selection_ai", "POST", "selection_ai_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配选区 AI / 提示词增强路由族。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["selection"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = ["build_router", "make_handlers"]
