"""Content-based freshness checks for frontend build artifacts."""
from __future__ import annotations

import glob
import hashlib
import json
from pathlib import Path
from typing import Any


def current_sources(source_root: str | Path) -> dict[str, str]:
    root = Path(source_root)
    out: dict[str, str] = {}
    for name in glob.glob(str(root / "**" / "*"), recursive=True):
        path = Path(name)
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        with path.open("rb") as handle:
            out[rel] = hashlib.sha256(handle.read()).hexdigest()
    return out


def source_diff(manifest_path: str | Path, source_root: str | Path) -> list[str]:
    with open(manifest_path, encoding="utf-8") as handle:
        data = json.load(handle)
    recorded = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(recorded, dict):
        raise TypeError("构建清单缺少 sources 对象")
    current = current_sources(source_root)
    problems = []
    for rel, digest in sorted(recorded.items()):
        now = current.get(rel)
        if now is None:
            problems.append(f"源文件已被删除但没重新构建：{rel}")
        elif now != digest:
            problems.append(f"源文件改过但没重新构建：{rel}")
    for rel in sorted(current):
        if rel not in recorded:
            problems.append(f"新增了源文件但没重新构建：{rel}")
    return problems


def freshness(root: str | Path, *, build_dir: str = "web",
              source_dir: str = "frontend/src") -> dict[str, Any]:
    base = Path(root)
    build, source = base / build_dir, base / source_dir
    if not (build / "index.html").is_file():
        return {"built": False, "fresh": False, "problems": [],
                "detail": f"{build} 里没有 index.html（前端没构建）"}
    manifest = build / "build-manifest.json"
    if not manifest.is_file():
        return {"built": True, "fresh": False,
                "problems": ["web/build-manifest.json 不存在"],
                "detail": "构建产物缺少来源清单，无法核对当前源码"}
    try:
        problems = source_diff(manifest, source)
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return {"built": True, "fresh": False,
                "problems": [f"构建清单不可读：{type(exc).__name__}"],
                "detail": f"构建清单不可读：{type(exc).__name__}"}
    return {"built": True, "fresh": not problems, "problems": problems,
            "source_count": len(current_sources(source)),
            "detail": "源码哈希与构建清单一致" if not problems else
            "产物不是用当前源码构建的：" + "；".join(problems[:5])}


__all__ = ["current_sources", "freshness", "source_diff"]
