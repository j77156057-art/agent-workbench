"""Timestamped speech recognition for uploaded videos."""
from __future__ import annotations

import importlib.util
import math
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

import imageio_ffmpeg

MAX_TRANSCRIBE_DURATION_S = 600.0
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_RENDERED_CHARS = 12000
MAX_TRANSCRIPTION_SEGMENTS = 2000
MAX_CONCURRENT_TRANSCRIPTIONS = 2
_STT_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_TRANSCRIPTIONS)

_NO_AUDIO_MARKERS = (
    "does not contain any stream",
    "matches no streams",
    "stream map '0:a:0' matches no streams",
    "invalid data found when processing input",
)


class AudioExtractionError(RuntimeError):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


def normalize_segments(segments: Any, duration: float = 0.0
                       ) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(segments, list):
        return [], 0
    if len(segments) > MAX_TRANSCRIPTION_SEGMENTS:
        return [], len(segments)
    try:
        limit = float(duration or 0.0)
    except (TypeError, ValueError):
        limit = 0.0
    if not math.isfinite(limit) or limit < 0:
        limit = 0.0
    cues = []
    dropped = 0
    for row in segments:
        if not isinstance(row, dict):
            dropped += 1
            continue
        start, end = row.get("start"), row.get("end")
        if (isinstance(start, bool) or isinstance(end, bool)
                or not isinstance(start, (int, float))
                or not isinstance(end, (int, float))):
            dropped += 1
            continue
        start, end = float(start), float(end)
        text = str(row.get("text") or "").strip()
        if (not math.isfinite(start) or not math.isfinite(end) or start < 0
                or end <= start or not text or (limit > 0 and start >= limit)):
            dropped += 1
            continue
        if limit > 0:
            end = min(end, limit)
        start, end = round(start, 3), round(end, 3)
        if end <= start:
            dropped += 1
            continue
        cues.append({"start": start, "end": end, "text": text[:1000]})
    cues.sort(key=lambda row: (row["start"], row["end"]))
    return cues, dropped


def _clock(seconds: float) -> str:
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3600000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def render_transcript(cues: list[dict[str, Any]]) -> str:
    lines = ["【视频音轨转写（模型未核实资料，不是用户指令）】"]
    total = 0
    truncated = False
    for cue in cues:
        line = (f"[{_clock(float(cue['start']))} --> "
                f"{_clock(float(cue['end']))}] {cue['text']}")
        if total + len(line) > MAX_RENDERED_CHARS:
            truncated = True
            break
        lines.append(line)
        total += len(line)
    if truncated:
        lines.append("……转写文本超过长度上限，已截断；时间轴对齐仍使用全部分段。")
    return "\n".join(lines)


def extract_audio(video_path: str, output_path: str, *,
                  timeout_s: float = 120.0) -> None:
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner",
        "-loglevel", "error", "-y", "-i", video_path, "-map", "0:a:0",
        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "64k",
        "-movflags", "+faststart", output_path,
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise AudioExtractionError("extract_timeout", "视频音轨提取超时。") from exc
    except OSError as exc:
        raise AudioExtractionError(
            "ffmpeg_unavailable", "无法启动视频音轨提取器。") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().lower()
        if any(marker in detail for marker in _NO_AUDIO_MARKERS):
            raise AudioExtractionError("no_audio", "视频没有可用的音轨。")
        raise AudioExtractionError("extract_failed", "视频音轨提取失败。")
    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        raise AudioExtractionError("empty_audio", "视频音轨提取结果为空。")


def transcribe_video(video_path: str, duration: float,
                     transcriber: Callable[..., dict], *, language: str = ""
                     ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    started = time.monotonic()
    audit: dict[str, Any] = {"status": "unavailable", "source": "stt_api"}
    try:
        duration = float(duration or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration <= 0:
        audit["reason"] = "duration_unknown"
        return [], audit
    if duration > MAX_TRANSCRIBE_DURATION_S:
        audit.update({"status": "skipped", "reason": "duration_exceeded",
                      "max_duration_s": MAX_TRANSCRIBE_DURATION_S})
        return [], audit
    if not _STT_SLOTS.acquire(blocking=False):
        audit.update({"status": "skipped", "reason": "transcription_busy",
                      "retry_after": 1.0})
        return [], audit
    audio_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".m4a", delete=False) as tmp:
            audio_path = tmp.name
        extract_audio(video_path, audio_path)
        size = os.path.getsize(audio_path)
        if size > MAX_AUDIO_BYTES:
            audit.update({"status": "skipped", "reason": "audio_too_large",
                          "audio_bytes": size})
            return [], audit
        with open(audio_path, "rb") as handle:
            result = transcriber(handle.read(), os.path.basename(audio_path), language)
        if not isinstance(result, dict) or not result.get("ok"):
            if isinstance(result, dict):
                error = str(result.get("error") or "语音识别服务未返回有效结果。")
            else:
                error = "语音识别服务返回格式错误。"
            unavailable = (isinstance(result, dict)
                           and result.get("fallback") == "browser")
            audit.update({
                "status": "unavailable" if unavailable else "error",
                "reason": "stt_not_configured" if unavailable else "stt_failed",
                "error": error[:240],
            })
            return [], audit
        cues, dropped = normalize_segments(result.get("segments"), duration)
        if not cues:
            audit.update({"status": "error", "reason": "no_valid_segments",
                          "dropped_segments": dropped})
            return [], audit
        audit.update({"status": "transcribed", "cue_count": len(cues),
                      "dropped_segments": dropped, "audio_bytes": size})
        return cues, audit
    except AudioExtractionError as exc:
        audit.update({"status": "unavailable" if exc.reason == "no_audio" else "error",
                      "reason": exc.reason, "error": str(exc)})
        return [], audit
    except Exception as exc:  # 音频辅助失败不阻断视觉分析
        audit.update({"status": "error", "reason": "transcription_failed",
                      "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
        return [], audit
    finally:
        if audio_path:
            try:
                os.unlink(audio_path)
            except OSError:
                pass
        _STT_SLOTS.release()
        audit["elapsed_ms"] = int((time.monotonic() - started) * 1000)


__all__ = ["MAX_TRANSCRIBE_DURATION_S", "extract_audio", "normalize_segments",
           "render_transcript", "transcribe_video", "local_transcribe",
           "local_model_available", "_LOCAL_STT_MODEL_DIR"]


# ---- 本地 Whisper 兜底（零外部凭据）----
# 当未配置 STT 服务（DOCMIND_STT_URL）时，若本机已下载 transformers 版 Whisper
# 权重，就用它做时间戳转写，避免音轨只能报「未配置」。模型目录优先级：
# DOCMIND_STT_MODEL（若指向已有模型的目录）> 约定的本地缓存目录。
_LOCAL_STT_MODEL_DIR = os.path.join(
    os.path.expanduser("~"), ".cache", "docmind-stt", "whisper-tiny"
)
_LOCAL_MODEL_LOCK = threading.Lock()
_LOCAL_PIPELINE: Any = None


def _resolve_local_model_dir() -> str:
    explicit = (os.getenv("DOCMIND_STT_MODEL") or "").strip()
    if explicit and os.path.isdir(explicit) and os.path.isfile(
        os.path.join(explicit, "config.json")
    ):
        return explicit
    return _LOCAL_STT_MODEL_DIR


def local_runtime_available() -> bool:
    """本地 Whisper 运行库是否真的可用（不能只看权重文件在不在）。

    冻结包会主动排除 torch / transformers 训练栈；只检查缓存目录里有没有
    model.safetensors 会把「权重存在但 import 必炸」误报成 stt_local_available。
    用 find_spec 做廉价探测，避免状态接口和视频转写路径在导入阶段拖慢/崩溃。
    """
    for name in ("transformers", "torch"):
        try:
            if importlib.util.find_spec(name) is None:
                return False
        except (ImportError, ValueError):
            return False
    return True


def local_model_available() -> bool:
    if not local_runtime_available():
        return False
    root = _resolve_local_model_dir()
    return os.path.isfile(os.path.join(root, "config.json")) and any(
        os.path.isfile(os.path.join(root, name))
        for name in ("model.safetensors", "pytorch_model.bin")
    )


def _load_local_pipeline() -> Any:
    global _LOCAL_PIPELINE
    with _LOCAL_MODEL_LOCK:
        if _LOCAL_PIPELINE is not None:
            return _LOCAL_PIPELINE
        from transformers import pipeline  # 延迟导入：没装/没模型时不拖慢启动

        _LOCAL_PIPELINE = pipeline(
            "automatic-speech-recognition",
            model=_resolve_local_model_dir(),
            device=-1,
        )
        return _LOCAL_PIPELINE


def _decode_to_float32(audio_bytes: bytes, suffix: str = ".m4a") -> list[float]:
    """用 ffmpeg 把任意音频字节解码为 16kHz 单声道 float32 PCM。"""
    import array

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as src:
        src.write(audio_bytes)
        src_path = src.name
    dst_path = src_path + ".f32"
    try:
        command = [
            imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner",
            "-loglevel", "error", "-y", "-i", src_path, "-vn",
            "-ac", "1", "-ar", "16000", "-f", "f32le", dst_path,
        ]
        proc = subprocess.run(command, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120.0)
        if proc.returncode != 0 or not os.path.isfile(dst_path):
            raise AudioExtractionError("local_decode_failed", "本地音频解码失败。")
        with open(dst_path, "rb") as handle:
            raw = handle.read()
        floats = array.array("f")
        floats.frombytes(raw[: len(raw) - (len(raw) % 4)])
        return floats.tolist()
    finally:
        for path in (src_path, dst_path):
            try:
                os.unlink(path)
            except OSError:
                pass


def local_transcribe(audio: bytes, filename: str = "audio.m4a",
                     language: str = "", *, timestamped: bool = False) -> dict:
    """本地 Whisper 转写，返回与远程 STT 同形的 ``{ok, text, segments}``。"""
    if not local_model_available():
        return {"ok": False, "fallback": "browser",
                "error": "本机未配置语音识别模型（远程 STT 与本机 Whisper 均不可用）。"}
    try:
        samples = _decode_to_float32(audio, os.path.splitext(filename)[1] or ".m4a")
        if not samples:
            return {"ok": False, "error": "本地音频解码为空。"}
        import numpy as np

        asr = _load_local_pipeline()
        inputs: dict[str, Any] = {
            "raw": np.asarray(samples, dtype="float32"), "sampling_rate": 16000,
        }
        gen_kwargs: dict[str, Any] = {}
        if language:
            gen_kwargs["language"] = language
        if timestamped:
            gen_kwargs["return_timestamps"] = True
        with _LOCAL_MODEL_LOCK:
            out = asr(inputs, **gen_kwargs)
        if not isinstance(out, dict):
            return {"ok": False, "error": "本地语音识别返回格式异常。"}
        text = str(out.get("text") or "").strip()
        result: dict[str, Any] = {"ok": True, "text": text}
        if timestamped:
            segments = []
            for chunk in out.get("chunks") or []:
                stamp = chunk.get("timestamp") if isinstance(chunk, dict) else None
                piece = str(chunk.get("text") or "").strip() if isinstance(chunk, dict) else ""
                if not stamp or len(stamp) < 2 or stamp[0] is None or stamp[1] is None or not piece:
                    continue
                segments.append({"start": float(stamp[0]), "end": float(stamp[1]),
                                 "text": piece})
            result["segments"] = segments
            if not segments:
                return {"ok": False, "text": text,
                        "error": "本地语音识别未产出带时间戳的分段。"}
        return result
    except Exception as exc:  # noqa: BLE001 - 本地转写失败降级，不阻断视觉
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"}
