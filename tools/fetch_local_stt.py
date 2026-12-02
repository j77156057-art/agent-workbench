"""下载本地 Whisper 权重，供视频音轨「零外部凭据」转写使用。

默认从 ModelScope（魔搭）拉取——本机实测 hf-mirror 下大文件会卡死/超时，而
ModelScope 同文件可达 ~1.7MB/s。下载到 ``~/.cache/docmind-stt/<size>``，正是
``audio_transcript.local_model_available`` 读取的位置。

## 用法

    .venv/Scripts/python.exe tools/fetch_local_stt.py --size tiny   # 最快，精度一般
    .venv/Scripts/python.exe tools/fetch_local_stt.py --size base   # 平衡
    .venv/Scripts/python.exe tools/fetch_local_stt.py --size small  # 更准，慢

已存在且完整的文件会跳过；单个文件下载中断可重跑续传（按字节范围续）。

## 判据纪律

- **不打印任何凭据**（本工具不需要 key）。
- 下载失败要如实报「未完成」，绝不写成成功；已下的小文件保留以便重跑。
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _repo_root import ensure_on_path  # noqa: E402

ensure_on_path()

_BASE = "https://modelscope.cn/models/openai-mirror/{size}/resolve/master/{name}"
_SMALL_FILES = (
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "tokenizer.json",
    "vocab.json",
    "merges.txt",
    "normalizer.json",
    "added_tokens.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
)
_WEIGHTS = "model.safetensors"
_CHUNK = 4 * 1024 * 1024


def _target_dir(size: str) -> pathlib.Path:
    return (
        pathlib.Path(os.path.expanduser("~"))
        / ".cache"
        / "docmind-stt"
        / f"whisper-{size}"
    )


def _download(url: str, dest: pathlib.Path) -> None:
    """分块 range 下载到 dest.tmp，完成后原子改名。支持按已有字节续传。"""
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    pos = tmp.stat().st_size if tmp.exists() else 0
    if dest.exists() and pos == 0:
        return
    with open(tmp, "ab" if pos else "wb") as fh:
        while True:
            req = urllib.request.Request(
                url, headers={"Range": f"bytes={pos}-{pos + _CHUNK - 1}"}
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = resp.read()
            if not data:
                break
            fh.write(data)
            pos += len(data)
            if len(data) < _CHUNK:
                break
    if pos == 0:
        raise RuntimeError(f"下载失败（0 字节）：{url}")
    tmp.replace(dest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="下载本地 Whisper 权重到 ~/.cache/docmind-stt"
    )
    parser.add_argument("--size", choices=("tiny", "base", "small"), default="tiny")
    args = parser.parse_args(argv)
    root = _target_dir(args.size)
    root.mkdir(parents=True, exist_ok=True)
    print("目标目录:", root)
    try:
        for name in _SMALL_FILES:
            dest = root / name
            if dest.exists() and dest.stat().st_size > 0:
                print("skip", name)
                continue
            _download(_BASE.format(size=f"whisper-{args.size}", name=name), dest)
            print("ok", name, dest.stat().st_size)
        weights = root / _WEIGHTS
        if weights.exists() and weights.stat().st_size > 1024 * 1024:
            print("skip", _WEIGHTS, weights.stat().st_size)
        else:
            print("下载权重", _WEIGHTS, "（较大，可能需要几分钟）…")
            _download(_BASE.format(size=f"whisper-{args.size}", name=_WEIGHTS), weights)
            print("ok", _WEIGHTS, weights.stat().st_size)
    except Exception as exc:  # noqa: BLE001 - 失败要如实报未完成
        print("未完成:", repr(exc)[:200])
        print("可用 --size 重跑续传；已下完的小文件会保留。")
        return 1
    # 完整性：config + 足够大的权重
    if (
        not (root / "config.json").is_file()
        or (root / _WEIGHTS).stat().st_size < 1024 * 1024
    ):
        print("未完成：缺少 config 或权重过小。")
        return 1
    print(f"完成：{root}（可在 .env 设 DOCMIND_STT_MODEL 指向它，或用默认路径）")
    print("验证：.venv/Scripts/python.exe tools/probe_local_stt.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
