"""Optional speech bridge for the harness.

The browser path is the zero setup fallback. When a compatible STT/TTS endpoint
is configured, these helpers proxy audio without making the main Agent depend on
one vendor SDK.
"""
from __future__ import annotations

import json
import mimetypes
import os
import urllib.parse
import urllib.request
import uuid


def _cfg(prefix: str):
    return (
        os.getenv(f"DOCMIND_{prefix}_URL", "").strip(),
        os.getenv(f"DOCMIND_{prefix}_API_KEY", "").strip(),
        os.getenv(f"DOCMIND_{prefix}_MODEL", "").strip(),
    )


def _valid_url(value: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(value or "").strip())
    except ValueError:
        return False
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def _endpoint(url: str, suffix: str) -> str:
    """允许用户填 base URL（到 /v1 一级），自动补成音频接口。

    这是「换模型/换服务商」最常见的填错点：OpenAI 文档给的是完整
    ``/audio/transcriptions``，而很多兼容服务只暴露 ``/v1``。两种都接受，
    完整端点原样使用。
    """
    value = (url or "").strip()
    if not value:
        return ""
    if not _valid_url(value):
        raise ValueError("语音接口地址必须以 http:// 或 https:// 开头。")
    base = value.rstrip("/")
    if base.endswith("/audio/transcriptions") or base.endswith("/audio/speech"):
        return base
    if base.endswith("/v1") or base.endswith("/compatible-mode/v1"):
        return base + suffix
    return base


def configured(kind: str, url: str = "") -> bool:
    """是否配置了可用的语音端点；显式 url 优先于环境变量。"""
    if (url or "").strip():
        return _valid_url(url)
    env_url, _key, _model = _cfg(kind.upper())
    return _valid_url(env_url)


MAX_TRANSCRIPTION_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_TRANSCRIPTION_SEGMENTS = 2000
MAX_TRANSCRIPTION_SEGMENT_CHARS = 1000
MAX_TTS_RESPONSE_BYTES = 25 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_no_redirect(request, timeout=60):
    return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)


def _form_value(value: str, fallback: str) -> str:
    return "".join(char for char in str(value or "") if char not in '\r\n"')[:500] or fallback


def transcribe(audio: bytes, filename: str = "audio.webm", language: str = "",
               *, url: str = "", key: str = "", model: str = "",
               timestamped: bool = False) -> dict:
    env_url, env_key, env_model = _cfg("STT")
    explicit_url = bool((url or "").strip())
    url = _endpoint(url or env_url, "/audio/transcriptions")
    key = key.strip() if explicit_url else (key or env_key).strip()
    model = (model.strip() if explicit_url else env_model) or "whisper-1"
    if not url:
        return {"ok": False, "fallback": "browser", "error": "未配置服务端语音识别模型，可使用浏览器语音输入。"}
    boundary = "----DocMindVoice" + uuid.uuid4().hex
    fields = [("model", model or "whisper-1"), ("language", language)]
    if timestamped:
        fields.extend([("response_format", "verbose_json"),
                       ("timestamp_granularities[]", "segment")])
    body = bytearray()
    for name, value in fields:
        if value:
            safe_value = _form_value(value, "")
            body.extend((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{safe_value}\r\n").encode())
    safe_filename = _form_value(filename, "audio.webm")
    mime = mimetypes.guess_type(safe_filename)[0] or "application/octet-stream"
    body.extend((f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safe_filename}\"\r\nContent-Type: {mime}\r\n\r\n").encode())
    body.extend(audio)
    body.extend((f"\r\n--{boundary}--\r\n").encode())
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=bytes(body), method="POST", headers=headers)
    with _open_no_redirect(request, timeout=60) as response:
        raw = response.read(MAX_TRANSCRIPTION_RESPONSE_BYTES + 1)
    if len(raw) > MAX_TRANSCRIPTION_RESPONSE_BYTES:
        raise ValueError("语音识别响应超过 2MB 上限。")
    payload = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(payload, dict):
        raise ValueError("语音识别响应必须是 JSON 对象。")
    result = {"ok": True, "text": str(payload.get("text") or payload.get("transcript") or "")}
    if timestamped:
        segments = payload.get("segments")
        if isinstance(segments, list) and len(segments) > MAX_TRANSCRIPTION_SEGMENTS:
            return {"ok": False, "error": "语音识别分段数量超过上限。",
                    "text": result["text"], "segments": []}
        if isinstance(segments, list) and any(
                not isinstance(row, dict)
                or len(str(row.get("text") or "")) > MAX_TRANSCRIPTION_SEGMENT_CHARS
                for row in segments):
            return {"ok": False, "error": "语音识别分段文本超过上限或格式无效。",
                    "text": result["text"], "segments": []}
        result["segments"] = segments if isinstance(segments, list) else []
        if not result["segments"]:
            return {"ok": False, "error": "语音识别服务未返回带时间戳的分段。",
                    "text": result["text"], "segments": []}
    return result


def speech_request(text: str, voice: str = "", *,
                   url: str = "", key: str = "", model: str = "") -> tuple[bytes, str]:
    env_url, env_key, env_model = _cfg("TTS")
    explicit_url = bool((url or "").strip())
    url = _endpoint(url or env_url, "/audio/speech")
    key = key.strip() if explicit_url else (key or env_key).strip()
    model = (model.strip() if explicit_url else env_model) or "tts-1"
    voice = (voice if explicit_url else
             (voice or os.getenv("DOCMIND_TTS_VOICE", ""))).strip() or "alloy"
    if not url:
        raise RuntimeError("未配置服务端语音合成模型")
    payload = json.dumps({"model": model or "tts-1", "input": text,
                          "voice": voice,
                          "response_format": "mp3"}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=payload, method="POST", headers=headers)
    with _open_no_redirect(request, timeout=60) as response:
        audio = response.read(MAX_TTS_RESPONSE_BYTES + 1)
    if len(audio) > MAX_TTS_RESPONSE_BYTES:
        raise ValueError("语音合成响应超过 25MB 上限。")
    return audio, response.headers.get_content_type() or "audio/mpeg"
