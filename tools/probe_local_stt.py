"""真跑验证：本机是否已具备可用的「本地 Whisper」语音转写（零外部凭据）。

## 只验这一件事

未配置远程 STT（DOCMIND_STT_URL）时，本机若已下载 transformers 版 Whisper 权重，
视频音轨转写能否真跑通并产出带时间戳的分段（``source=stt_local``）。

## 判据纪律

1. **没下模型 ≠ 失败。** 本机无模型时以 skip 语义退出（码 0），不是红。
2. **要真发音频验证**，不能只判文件存在——权重损坏/版本不兼容只有真跑才暴露。
3. 用系统 TTS（Windows SAPI）合成一段已知语音，转写结果与原文比对，避免空音频假通过。

## 用法

    .venv/Scripts/python.exe tools/probe_local_stt.py
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _repo_root import ensure_on_path  # noqa: E402

ensure_on_path()

from agent_runtime import audio_transcript  # noqa: E402

_PHRASE = "open the chat and click the start button"


def _make_speech_wav(path: str) -> bool:
    """用 Windows SAPI 合成一段已知语音；非 Windows 或无 SAPI 返回 False。"""
    if os.name != "nt":
        return False
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SetOutputToWaveFile('{path}'); "
        f"$s.Speak('{_PHRASE}'); $s.Dispose()"
    )
    try:
        subprocess.run(
            ["powershell", "-Command", script], capture_output=True, timeout=60
        )
    except Exception:
        return False
    return os.path.isfile(path) and os.path.getsize(path) > 1000


def main() -> int:
    print("DOCMIND_STT_URL set:", bool(os.getenv("DOCMIND_STT_URL")))
    print("DOCMIND_STT_MODEL:", repr(os.getenv("DOCMIND_STT_MODEL")))
    if not audio_transcript.local_model_available():
        print(
            "SKIP: 本机未下载 Whisper 权重；远程 STT 也需自配。未就绪，不代表不可用。"
        )
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "probe.wav")
        if not _make_speech_wav(wav):
            print("SKIP: 无法合成测试语音（非 Windows 或无 SAPI），只确认模型已就位。")
            return 0
        import imageio_ffmpeg

        m4a = os.path.join(tmp, "probe.m4a")
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-y",
                "-i",
                wav,
                "-c:a",
                "aac",
                "-b:a",
                "64k",
                m4a,
            ],
            capture_output=True,
        )
        data = pathlib.Path(m4a).read_bytes()
    result = audio_transcript.local_transcribe(data, "probe.m4a", timestamped=True)
    if not result.get("ok"):
        print("FAIL: 本地转写失败:", result.get("error"))
        return 1
    text = str(result.get("text") or "").lower()
    segments = result.get("segments") or []
    print("text:", result.get("text"))
    print("segments:", segments[:3])
    if "chat" not in text or "start" not in text:
        print("FAIL: 转写文本与合成语音不符，疑似模型/解码异常。")
        return 1
    if not segments:
        print("FAIL: 未产出带时间戳分段。")
        return 1
    print("OK: 本地 Whisper 转写真跑通（text + 时间戳分段齐备）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
