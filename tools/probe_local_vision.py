"""真跑验证：本机是否已具备可用的「原生视觉」模型（零外部凭据路径）。

## 只验这一件事

`DOCMIND_VISION_MODEL` 配置后，视觉链路能否从 `unavailable/vision_model_missing`
变成真调用模型产出 `harness*` 观察。名字匹配 `_NATIVE_VISION_HINTS` 只是画像判定，
**真能不能读图必须发一张图实测**——纯文本模型会报错或不回，不能靠名字想当然。

## 判据纪律（本探针自己最容易犯的错）

1. **不可达 ≠ 不支持视觉。** ollama 没起要单独报「环境未就绪」，绝不推导成「没视觉模型」。
2. **没配模型 ≠ 失败。** `DOCMIND_VISION_MODEL` 空时这只说明「尚未配置」，
   以 skip 语义退出（码 0 + skipped），不是红。
3. **只打 key 是否存在，绝不打印 key 值。**

## 用法

    .venv/Scripts/python.exe tools/probe_local_vision.py

有可用视觉模型 → 打印 mode + 观察文本片段，退出 0；
未配置或环境未就绪 → 打印原因，退出 0（skipped）；
配置了但实测读图失败 → 退出 1（这才算真问题）。
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _repo_root import ensure_on_path  # noqa: E402

ensure_on_path()

from config import model_vision_mode  # noqa: E402


def _ollama_models(base: str) -> list[str] | None:
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/api/tags", timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [m.get("name") for m in data.get("models", [])]
    except Exception:
        return None


def main() -> int:
    from agent_runtime import vision

    provider, model, source = vision._vision_source()
    print("显式 DOCMIND_VISION_MODEL:", repr(os.getenv("DOCMIND_VISION_MODEL")))
    print("VISION_API_KEY present:", bool(os.getenv("DOCMIND_VISION_API_KEY")))
    print("解析出的视觉来源:", source or "(none)", "->", provider, "/", model or "(空)")
    if not model:
        print(
            "SKIP: 未配置 DOCMIND_VISION_MODEL，且主模型非 vision=native；"
            "请把主模型换成原生视觉模型，或在 .env 指定 DOCMIND_VISION_MODEL。"
        )
        return 0
    mode = model_vision_mode(provider, model)
    print("画像 vision 模式:", mode)
    if mode != "native":
        print("SKIP: 画像未判为 native；配置了也不会被视觉链路采用。")
        return 0
    if provider == "ollama":
        models = _ollama_models("http://127.0.0.1:11434")
        if models is None:
            print("SKIP: 本机 ollama 不可达（环境未就绪，不代表模型不支持视觉）。")
            return 0
        if model not in models and model.split(":")[0] not in {
            m.split(":")[0] for m in models
        }:
            print(f"SKIP: ollama 未拉取该模型；本机有：{models}")
            return 0

    from PIL import Image

    from agent_runtime import vision

    frames = [Image.new("RGB", (64, 64), "red"), Image.new("RGB", (64, 64), "blue")]
    try:
        text, _ctx, audit = vision.analyze_video_keyframes(
            frames, [0.0, 1.0], duration=2.0
        )
    except Exception as exc:  # noqa: BLE001 - 真跑失败要暴露，但归因为读取失败
        print("FAIL: 视觉链路异常:", type(exc).__name__, str(exc)[:200])
        return 1
    mode_out = audit.get("mode")
    print("链路 mode:", mode_out, "| reason:", audit.get("reason"))
    if mode_out in {"unavailable", "error", "none"}:
        print("FAIL: 模型已配置但未产出 harness 观察（实际读图可能失败）。")
        return 1
    print("OK: 视觉链路真跑通。观察片段：", (text or "")[:160])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
