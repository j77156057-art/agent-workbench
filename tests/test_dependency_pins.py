"""钉住「依赖锁版本」两件事，防止回退到无界声明。

## 为什么需要守卫

1. **Python `requirements.txt`**：`dependency_bootstrap.py` 走
   `pip install --upgrade -r requirements.txt`。裸包名（无任何约束）在每次升级时会被
   重新解析到任意未来大版本 —— 和 `proxy_tools` 那次同类风险（`test_proxy_tools_pinned.py`）。
   现在每条直接依赖都给上下界（下界=已验证版本，上界=下一大版本），只允许同大版本内
   的修复。守卫断言：**每条**声明都带版本上界（`<` / `<=` / `==` / `~=`），不是抽查。
2. **前端 `frontend/package.json`**：31 个直接依赖原先写 `^` / `~` 范围。虽然
   `package-lock.json` 钉住解析结果、自动化都走 `npm ci`，但只要有人重新生成 lock
   或 `npm install <pkg>`，范围就会静默抬版本。现在直接依赖全部写精确版本
   （=lockfile 实际解析值），并加 `frontend/.npmrc` 的 `save-exact=true` 防止后续新增
   依赖再把范围引回来。

## 为什么同时验「与 lockfile 一致」

只断言「`package.json` 里不是 `^` 开头」会被 `"6.11"`（缺补丁号）或与 lock 不一致的
手改精确版本骗过；「lock 里 resolved 版本 == package.json 里的精确值」才是最终真相。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "requirements.txt"
PKG = ROOT / "frontend" / "package.json"
LOCK = ROOT / "frontend" / "package-lock.json"
NPMRC = ROOT / "frontend" / ".npmrc"

EXACT_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


def _active_lines(path: Path) -> list[str]:
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line.split(" #", 1)[0].split("\t#", 1)[0].strip())
    return out


def test_every_requirement_has_an_upper_bound():
    lines = _active_lines(REQ)
    assert len(lines) > 20, f"requirements.txt 解析出的行数异常：{len(lines)}"
    offenders = []
    for line in lines:
        req = Requirement(line)
        ops = {sp.operator for sp in req.specifier}
        if not ops & {"<", "<=", "==", "~="}:
            offenders.append(line)
    assert not offenders, (
        "以下直接依赖没有版本上界，`pip install --upgrade` 会重新解析到任意未来版本："
        f"{offenders}")


def test_installed_versions_satisfy_declared_specifiers():
    """当前环境里装着的版本必须落在声明的范围内（否则新约束写错了）。"""
    import importlib.metadata as md

    bad = []
    checked = 0
    for line in _active_lines(REQ):
        req = Requirement(line)
        if req.marker is not None and not req.marker.evaluate():
            continue
        try:
            ver = md.version(req.name)
        except md.PackageNotFoundError:
            continue
        checked += 1
        spec = SpecifierSet(str(req.specifier))
        if Version(ver) not in spec:
            bad.append(f"{req.name}=={ver} 不满足 {req.specifier}")
    assert checked >= 20, f"只校验到 {checked} 个已安装包，环境/解析异常"
    assert not bad, f"当前环境版本与 requirements.txt 边界矛盾：{bad}"


def test_frontend_direct_dependencies_are_exact_versions():
    pkg = json.loads(PKG.read_text(encoding="utf-8"))
    offenders = []
    for section in ("dependencies", "devDependencies"):
        for name, spec in (pkg.get(section) or {}).items():
            if not EXACT_RE.match(str(spec)):
                offenders.append(f"{section}:{name}@{spec}")
    assert not offenders, (
        f"frontend/package.json 里仍有范围式直接依赖（应写精确版本）：{offenders}")


def test_frontend_direct_dependencies_match_lockfile():
    pkg = json.loads(PKG.read_text(encoding="utf-8"))
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    packages = lock.get("packages") or {}
    root = packages.get("") or {}
    mismatched = []
    for section in ("dependencies", "devDependencies"):
        for name, spec in (pkg.get(section) or {}).items():
            entry = packages.get("node_modules/" + name) or {}
            if entry.get("version") != spec:
                mismatched.append(f"{name}: package.json={spec} lock={entry.get('version')}")
            if (root.get(section) or {}).get(name) != spec:
                mismatched.append(
                    f"{name}: package.json={spec} "
                    f"lock-root={(root.get(section) or {}).get(name)}")
    assert not mismatched, f"package.json 与 package-lock.json 不一致：{mismatched}"


def test_npmrc_sets_save_exact():
    active = [ln.strip() for ln in NPMRC.read_text(encoding="utf-8").splitlines()
              if ln.strip() and not ln.strip().startswith("#")]
    assert "save-exact=true" in active, (
        "frontend/.npmrc 缺 `save-exact=true`：以后 npm install <pkg> 会再写入 ^ 范围")


if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-q"]))
