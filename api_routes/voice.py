"""语音（STT / TTS / 实时 Omni / 对话代理）路由。

从 api.py 按域迁出 /api/voice/* 六个端点。行为与迁移前逐字一致：
路径、方法、请求模型字段、状态码与响应头不变。

语音配置的解析/保存 helper 仍留在 api.py（`_voice_payload` / `_voice_public` /
`_save_voice_config_sync` / `_voice_key` 等）：它们被测试直接打桩，且与会话级
运行时状态耦合。本模块的处理器运行期一律经 `ctx.<name>` 动态取用，保证
测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class VoiceServiceReq(BaseModel):
    provider: str = "env"
    url: str = ""
    model: str = ""
    voice: str = ""
    # None/空 = 不修改已保存的 Key；与 LLM 设置的行为一致。
    api_key: Optional[str] = None


class VoiceRealtimeReq(BaseModel):
    # None = 不改动；空串 = 清除覆盖，回到环境变量/代码默认值。
    model: Optional[str] = None
    voice: Optional[str] = None
    transcription_model: Optional[str] = None


class VoiceConfigReq(BaseModel):
    stt: Optional[VoiceServiceReq] = None
    tts: Optional[VoiceServiceReq] = None
    realtime: Optional[VoiceRealtimeReq] = None


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def voice_config_ep():
        """读取语音模型设置；只回 has_key / key_source，绝不回显密钥本体。"""
        return {"ok": True, **ctx._voice_payload()}

    async def save_voice_config_ep(req: VoiceConfigReq):
        try:
            return await run_in_threadpool(ctx._save_voice_config_sync, req)
        except TimeoutError:
            return JSONResponse(
                {"ok": False, "error": "语音配置正在由另一请求更新，请稍后重试。"},
                status_code=503)

    async def voice_status_ep():
        stt = ctx._voice_public("stt")
        tts = ctx._voice_public("tts")
        return {"ok": True, "browser_fallback": True,
                "stt_configured": bool(stt["configured"]),
                "stt_local_available": bool(stt["local_available"]),
                "tts_configured": bool(tts["configured"]),
                # 给前端状态/排查用：实际生效的模型与来源（不含密钥）
                "stt_model": stt["effective_model"], "tts_model": tts["effective_model"],
                "tts_voice": tts["effective_voice"],
                "stt_source": stt["source"], "tts_source": tts["source"],
                "streaming": True}

    async def voice_transcribe_ep(file: UploadFile = File(...), language: str = Form("")):
        try:
            chunks = []
            total = 0
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > 25 * 1024 * 1024:
                    return JSONResponse({"ok": False, "error": "音频超过 25MB 上限。"}, status_code=400)
                chunks.append(chunk)
            raw = b"".join(chunks)
            if not raw:
                return JSONResponse({"ok": False, "error": "音频为空。"}, status_code=400)
            effective = ctx.effective_voice_config("stt")
            if not effective.get("url"):
                # 未配置远程 STT 时，若本机已下载 Whisper 权重，就用本地转写兜底，
                # 让对话台麦克风与视频接口走同一条「零凭据可用」通路。
                if ctx.audio_transcript.local_model_available():
                    local = await run_in_threadpool(
                        lambda: ctx.audio_transcript.local_transcribe(
                            raw, file.filename or "audio.webm", language))
                    if local.get("ok"):
                        return {"ok": True, "text": local.get("text", ""),
                                "source": "stt_local"}
                    return {"ok": False, "fallback": "browser",
                            "error": local.get("error") or "本机语音识别失败，可使用浏览器语音输入。"}
                return {"ok": False, "fallback": "browser",
                        "error": "未配置服务端语音识别模型，可使用浏览器语音输入。"}
            provider = str(effective.get("provider", "env")).strip().lower()
            key, _source = ctx._voice_key(
                "stt", provider, allow_generic_env_key=provider == "env")
            if provider in {"openai", "siliconflow"} and not key:
                return {"ok": False, "fallback": "browser",
                        "error": "云端语音识别模型未配置密钥，可使用浏览器语音输入。"}
            return await run_in_threadpool(
                lambda: ctx.voice_transcribe(raw, file.filename or "audio.webm", language,
                                             url=effective.get("url", ""), key=key,
                                             model=effective.get("model", "")))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"语音识别失败：{type(exc).__name__}: {exc}"}, status_code=502)

    async def voice_speech_ep(payload: dict):
        text = str((payload or {}).get("text") or "").strip()
        if not text or len(text) > 6000:
            return JSONResponse({"ok": False, "error": "语音文本为空或过长。"}, status_code=400)
        try:
            effective = ctx.effective_voice_config("tts")
            if not effective.get("url"):
                return JSONResponse(
                    {"ok": False, "error": "未配置服务端语音合成模型。"}, status_code=400)
            provider = str(effective.get("provider", "env")).strip().lower()
            key, _source = ctx._voice_key(
                "tts", provider, allow_generic_env_key=provider == "env")
            if provider in {"openai", "siliconflow"} and not key:
                return JSONResponse(
                    {"ok": False, "error": "云端语音合成模型未配置密钥。"}, status_code=400)
            requested_voice = str((payload or {}).get("voice") or "").strip()
            selected_voice = requested_voice or str(effective.get("voice") or "").strip()
            if not selected_voice:
                return JSONResponse(
                    {"ok": False, "error": "语音合成音色不能为空。"}, status_code=400)
            audio, mime = await run_in_threadpool(
                lambda: ctx.voice_speech_request(text, selected_voice,
                                                 url=effective.get("url", ""), key=key,
                                                 model=effective.get("model", "")))
            return Response(content=audio, media_type=mime, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"语音合成失败：{type(exc).__name__}: {exc}"}, status_code=502)

    async def voice_dialogue_ep(payload: dict):
        """Tool-free companion turn; the main Agent remains the execution authority."""
        from voice_dialogue import reply
        try:
            text = await run_in_threadpool(
                reply, str((payload or {}).get("text") or ""),
                str((payload or {}).get("main_result") or ""))
            return {"ok": True, "text": text, "forward_to_main": bool((payload or {}).get("forward", True))}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"语音对话代理失败：{type(exc).__name__}: {exc}"}, status_code=502)

    return {
        "voice_config_ep": voice_config_ep,
        "save_voice_config_ep": save_voice_config_ep,
        "voice_status_ep": voice_status_ep,
        "voice_transcribe_ep": voice_transcribe_ep,
        "voice_speech_ep": voice_speech_ep,
        "voice_dialogue_ep": voice_dialogue_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/voice/config", "GET", "voice_config_ep"),
    ("/api/voice/config", "POST", "save_voice_config_ep"),
    ("/api/voice/status", "GET", "voice_status_ep"),
    ("/api/voice/transcribe", "POST", "voice_transcribe_ep"),
    ("/api/voice/speech", "POST", "voice_speech_ep"),
    ("/api/voice/dialogue", "POST", "voice_dialogue_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配语音路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["voice"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "VoiceConfigReq",
    "VoiceRealtimeReq",
    "VoiceServiceReq",
    "build_router",
    "make_handlers",
]
