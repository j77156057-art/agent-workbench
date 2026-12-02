"""Memory-panel semantic visual acceptance pilot."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import app_test, dev_server, page_action
from .visual_contract import evaluate_contract

_SESSION = "web-cibrowser01"
_PANEL = "[data-memory-panel]"


def build_contract(project_id: str) -> dict[str, Any]:
    return {
        "id": "memory-panel-health-current-project",
        "goal": "当前项目的记忆健康数据在真实页面与后端接口之间一致",
        "expected": {
            "route": "/workbench",
            "project_id": project_id,
            "project_name": "memory-visual-acceptance",
            "active_tab": "健康",
            "visible_text": ["项目候选", "共享 active", "学习环漏斗"],
            "selectors": {_PANEL: 1, ".mp-health-grid": 1, ".mp-funnel": 1},
            "api_values": {
                "project_id": project_id,
                "candidate": 1,
                "shared_active": 2,
                "context_ok": True,
                "context_project": project_id,
            },
            "dom_values": {"candidate_count": 1, "shared_active_count": 2},
        },
        "forbidden": {
            "visible_text": ["加载失败", "记忆 v2 未启用"],
            "project_ids": ["default"],
        },
        "required_evidence": ["screenshot", "dom", "api"],
    }


def _health_counts(text: str) -> dict[str, int | None]:
    patterns = {
        "candidate_count": r"(\d+)\s*项目候选",
        "shared_active_count": r"(\d+)\s*共享 active",
    }
    out: dict[str, int | None] = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, text)
        out[key] = int(match.group(1)) if match else None
    return out


def _verify_screenshot(base: Path, rel: str) -> dict[str, Any]:
    if not rel:
        raise app_test.AppTestError("验收截图未生成")
    path = (base / rel).resolve()
    try:
        inside = path.is_relative_to(base)
    except ValueError:
        inside = False
    if not inside:
        raise app_test.AppTestError("验收截图越出项目目录")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise app_test.AppTestError(f"验收截图不可读：{exc}") from exc
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise app_test.AppTestError("验收截图不是有效 PNG")
    return {"path": path.relative_to(base).as_posix(), "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}


def _collect_dom(base: Path, page: str) -> dict[str, Any]:
    def require_visible(row: dict[str, Any], label: str) -> None:
        if row.get("visible") is not True:
            raise app_test.AppTestError(f"{label} 不可见，不能作为视觉证据")

    panel_read = page_action.read_page(
        base, page=page, selector=_PANEL, mode="text")
    require_visible(panel_read, "记忆面板")
    panel_text = str(panel_read.get("text") or "")
    card_locate = page_action.locate(base, page=page, selector=".mp-health-card")
    cards = int(card_locate.get("count") or 0)
    card_texts = []
    for index in range(cards):
        card = page_action.read_page(
            base, page=page, selector=".mp-health-card", mode="text", nth=index)
        require_visible(card, f"健康卡片 {index}")
        card_texts.append(str(card.get("text") or ""))
    counts = _health_counts("\n".join(card_texts))
    active_read = page_action.read_page(
        base, page=page, selector=_PANEL + " button[aria-pressed=true]",
        mode="text")
    require_visible(active_read, "当前健康页签")
    active_tab = str(active_read.get("text") or "").strip()
    panel_locate = page_action.locate(base, page=page, selector=_PANEL)
    grid_locate = page_action.locate(base, page=page, selector=".mp-health-grid")
    funnel_locate = page_action.locate(base, page=page, selector=".mp-funnel")
    funnel_read = page_action.read_page(
        base, page=page, selector=".mp-funnel", mode="text")
    require_visible(funnel_read, "学习环漏斗")
    return {
        "visible_text": panel_text,
        "text_truncated": bool(panel_read.get("truncated")),
        "active_tab": active_tab,
        "selectors": {
            _PANEL: int(panel_locate.get("count") or 0),
            ".mp-health-grid": int(grid_locate.get("count") or 0),
            ".mp-funnel": int(funnel_locate.get("count") or 0),
        },
        "dom": {**counts, "active_tab": active_tab, "panel_chars": len(panel_text)},
        "health_cards": card_texts,
    }


def _utility_acceptance(base: Path, page: str, url: str, project_id: str,
                        task_text: str) -> dict[str, Any]:
    selected = page_action.click(base, page=page, text="共享记忆",
                                 scope=".mp-tabs", screenshot=False)
    if not selected.get("ok"):
        raise app_test.AppTestError(f"共享记忆页签点击失败：{selected.get('error')}")
    expanded = page_action.click(base, page=page,
                                 selector=".mp-retrievable > summary",
                                 screenshot=False)
    if not expanded.get("ok"):
        raise app_test.AppTestError(f"可召回记忆展开失败：{expanded.get('error')}")
    ready = page_action.wait_for(base, page=page, selector=".mp-utility",
                                 state="visible", timeout=20.0)
    if not ready.get("ok"):
        raise app_test.AppTestError("记忆效用标记没有渲染")
    panel_read = page_action.read_page(base, page=page, selector=_PANEL, mode="text")
    if panel_read.get("visible") is not True:
        raise app_test.AppTestError("共享记忆面板不可见")
    useful = page_action.locate(base, page=page, selector=".mp-utility.is-useful_now")
    suppressed = page_action.locate(base, page=page, selector=".mp-utility.is-suppress")
    if int(useful.get("count") or 0) < 1 or int(suppressed.get("count") or 0) < 1:
        raise app_test.AppTestError(
            f"效用标记缺失：useful={useful.get('count')} suppress={suppressed.get('count')}")
    useful_read = page_action.read_page(
        base, page=page, selector=".mp-utility.is-useful_now", mode="text")
    suppress_read = page_action.read_page(
        base, page=page, selector=".mp-utility.is-suppress", mode="text")
    if useful_read.get("visible") is not True or suppress_read.get("visible") is not True:
        raise app_test.AppTestError("效用标记不可见")
    shot = page_action.screenshot(base, page=page)
    if not shot.get("ok"):
        raise app_test.AppTestError("效用画面截图失败")
    screenshot = _verify_screenshot(base, str(shot.get("screenshot") or ""))
    headers = {"X-DocMind-Project": project_id}
    status, context = app_test.http_json(
        f"{url}/api/memory/context?session_id={_SESSION}&mode=next&agent_id=main",
        headers={**headers, "X-DocMind-Task": base64.b64encode(
            task_text.encode("utf-8")).decode("ascii")})
    if status != 200:
        raise app_test.AppTestError(f"效用上下文 API 读取失败：{status}")
    contract = {
        "id": "memory-current-task-utility",
        "goal": "当前任务下有用与不应注入的记忆都有明确标记",
        "expected": {
            "visible_text": ["当前有用", "不建议注入"],
            "selectors": {".mp-utility.is-useful_now": 1,
                          ".mp-utility.is-suppress": 1},
            "api_values": {"task_evaluated": True},
        },
        "required_evidence": ["screenshot", "dom", "api"],
    }
    evidence = {
        "visible_text": str(panel_read.get("text") or ""),
        "text_truncated": bool(panel_read.get("truncated")),
        "selectors": {
            ".mp-utility.is-useful_now": int(useful.get("count") or 0),
            ".mp-utility.is-suppress": int(suppressed.get("count") or 0),
        },
        "dom": {"task_text": task_text},
        "api": {"task_evaluated": bool((context.get("utility") or {}).get("task_evaluated"))},
        "screenshot": screenshot["path"],
        "screenshot_sha256": screenshot["sha256"],
        "screenshot_bytes": screenshot["bytes"],
    }
    return {"contract": contract, "evidence": evidence,
            "verdict": evaluate_contract(contract, evidence)}


def _seed(base: Path, state: Path, project_id: str) -> None:
    env = app_test.server_env(state, extra={
        "DOCMIND_MEMORY_V2": "1",
        "DOCMIND_LAYER_SESSION": _SESSION,
        "DOCMIND_HOOK_SESSION": _SESSION,
        "DOCMIND_TRACE": "1",
        "LLM_PROVIDER": "mock",
        "EMBEDDING_PROVIDER": "local",
    })
    completed = subprocess.run(
        [sys.executable, "tools/ci_browser_seed.py", project_id],
        cwd=str(base), env=env, capture_output=True, text=True, check=False,
        encoding="utf-8", errors="replace", timeout=60,
    )
    if completed.returncode != 0:
        raise app_test.AppTestError(
            f"记忆夹具写入失败：{(completed.stderr or completed.stdout or '')[-500:]}")


def _cleanup(state: dict[str, Any], sandbox: Path | None,
             existing_pages: set[str]) -> dict[str, Any]:
    stopped = dev_server.stop(state.get("job_id") or "") if state.get("job_id") else {"ok": True}
    closed = None
    if state.get("page"):
        closed = page_action.close_page(state["page"])
    remaining = {row["page"] for row in page_action.live_pages()}
    removed = False
    if sandbox is not None:
        shutil.rmtree(sandbox, ignore_errors=True)
        removed = not sandbox.exists()
    return {
        "job_stopped": bool(stopped.get("ok")),
        "page_closed": not bool(state.get("page")) or state["page"] not in remaining,
        "page_reaped": not bool(state.get("page")) or bool((closed or {}).get("ok")),
        "preexisting_pages_preserved": existing_pages.issubset(remaining),
        "removed": removed,
        "live_pages": len(remaining),
        "close_result": closed,
    }


def run(root: str | Path, *, timeout: float = 120.0,
        task_text: str = "") -> dict[str, Any]:
    started = time.monotonic()
    base = Path(root).resolve()
    out: dict[str, Any] = {"ok": False, "passed": False, "status": "inconclusive",
                           "checks": {}, "error": ""}
    if not (base / "api.py").is_file():
        out["error"] = f"{base} 里没有 api.py，起不了后端。"
        return out
    fresh = app_test.bundle_freshness(base)
    if not fresh.get("built") or not fresh.get("fresh"):
        out["error"] = f"前端构建缺失或陈旧：{fresh.get('detail')}"
        out["bundle"] = fresh
        return out

    existing_pages = {row["page"] for row in page_action.live_pages()}
    sandbox = app_test.make_sandbox()
    state: dict[str, Any] = {"job_id": "", "page": "", "console_errors": [],
                             "failed_requests": [], "runtime_errors": []}
    port = dev_server.free_port()
    project_id = ""
    try:
        server = dev_server.start(
            str(base), "uvicorn api:app (记忆面板语义验收)",
            argv=app_test.server_argv(port, python=sys.executable),
            port=port, wait=min(60.0, float(timeout)),
            env=app_test.server_env(sandbox["state"], extra={
                "DOCMIND_MEMORY_V2": "1",
                "DOCMIND_LAYER_SESSION": _SESSION,
                "DOCMIND_HOOK_SESSION": _SESSION,
                "DOCMIND_TRACE": "1",
                "DOCMIND_WORKFLOW_AUTO_RECOVER": "0",
                "DOCMIND_CHECKPOINT_POSTGRES_REQUIRED": "0",
                "LLM_PROVIDER": "mock",
                "EMBEDDING_PROVIDER": "local",
            }),
        )
        state["job_id"] = str(server.get("job_id") or "")
        if not server.get("ready"):
            raise app_test.AppTestError(f"后端没起来：{server.get('error') or '就绪探测失败'}")
        url = f"http://{app_test.LOOPBACK}:{port}"
        status, posted = app_test.http_json(url + "/api/projects", {
            "root": str(sandbox["project"]), "name": "memory-visual-acceptance",
        })
        read_status, listing = app_test.http_json(url + "/api/projects")
        activation = app_test.activate(read_status, listing, posted)
        if status != 200 or not activation.get("ok"):
            raise app_test.AppTestError(f"临时项目注册或激活失败：{activation!r}")
        project_id = str(activation["project_id"])
        _seed(base, sandbox["state"], project_id)

        target = url + "/workbench"
        session = page_action.open_page(base, url=target, timeout=float(timeout))
        state["page"] = str(session.get("page") or "")
        state["console_errors"] += list(session.get("console_errors") or [])
        state["failed_requests"] += list(session.get("failed_requests") or [])
        state["runtime_errors"] += list(session.get("runtime_errors") or [])
        expanded = str(page_action.read_page(
            base, page=state["page"], selector=".cd-head-toggle",
            mode="attr", attr="aria-expanded").get("text") or "").strip()
        if expanded != "true":
            dock = page_action.click(base, page=state["page"],
                                     selector=".cd-head-toggle", screenshot=False)
            state["console_errors"] += list(dock.get("console_errors") or [])
            state["failed_requests"] += list(dock.get("failed_requests") or [])
            if not dock.get("ok"):
                raise app_test.AppTestError(f"对话台展开失败：{dock.get('error')}")
        composer_ready = page_action.wait_for(base, page=state["page"],
                                              selector=".cd-more-summary",
                                              state="visible", timeout=10.0)
        state["console_errors"] += list(composer_ready.get("console_errors") or [])
        state["failed_requests"] += list(composer_ready.get("failed_requests") or [])
        if not composer_ready.get("ok"):
            raise app_test.AppTestError(f"对话台输入栏未可见：{composer_ready.get('seen')}")
        if task_text:
            typed = page_action.type_text(base, page=state["page"],
                                          selector=".cd-dock textarea",
                                          value=task_text, screenshot=False)
            state["console_errors"] += list(typed.get("console_errors") or [])
            state["failed_requests"] += list(typed.get("failed_requests") or [])
            if not typed.get("ok") or not typed.get("value_landed"):
                raise app_test.AppTestError(f"当前任务文本未落入输入栏：{typed.get('error')}")
        more = page_action.click(base, page=state["page"],
                                 selector=".cd-more-summary", screenshot=False)
        state["console_errors"] += list(more.get("console_errors") or [])
        state["failed_requests"] += list(more.get("failed_requests") or [])
        if not more.get("ok"):
            raise app_test.AppTestError(f"更多工具菜单点击失败：{more.get('error')}")
        opened = page_action.click(base, page=state["page"],
                                   selector='button[aria-label="上下文记忆"]',
                                   screenshot=False)
        state["console_errors"] += list(opened.get("console_errors") or [])
        state["failed_requests"] += list(opened.get("failed_requests") or [])
        if not opened.get("ok"):
            raise app_test.AppTestError(f"上下文记忆入口点击失败：{opened.get('error')}")
        selected = page_action.click(base, page=state["page"], text="上下文记忆",
                                     scope=".rs-tabs", screenshot=False)
        state["console_errors"] += list(selected.get("console_errors") or [])
        state["failed_requests"] += list(selected.get("failed_requests") or [])
        if not selected.get("ok"):
            raise app_test.AppTestError(f"记忆侧栏标签点击失败：{selected.get('error')}")
        ready = page_action.wait_for(base, page=state["page"], selector=_PANEL,
                                     state="visible", timeout=20.0)
        state["console_errors"] += list(ready.get("console_errors") or [])
        state["failed_requests"] += list(ready.get("failed_requests") or [])
        if not ready.get("ok"):
            raise app_test.AppTestError("记忆面板没有挂载")
        health_click = page_action.click(base, page=state["page"], text="健康",
                                         scope=_PANEL, screenshot=False)
        state["console_errors"] += list(health_click.get("console_errors") or [])
        state["failed_requests"] += list(health_click.get("failed_requests") or [])
        if not health_click.get("ok"):
            raise app_test.AppTestError(f"健康页签点击失败：{health_click.get('error')}")
        health_ready = page_action.wait_for(base, page=state["page"],
                                            selector=".mp-health-grid",
                                            state="visible", timeout=20.0)
        state["console_errors"] += list(health_ready.get("console_errors") or [])
        state["failed_requests"] += list(health_ready.get("failed_requests") or [])
        if not health_ready.get("ok"):
            raise app_test.AppTestError("健康数据没有渲染")
        health_capture = page_action.screenshot(base, page=state["page"])
        if not health_capture.get("ok"):
            raise app_test.AppTestError(f"健康画面补拍失败：{health_capture.get('error')}")
        screenshot = _verify_screenshot(base, str(health_capture.get("screenshot") or ""))

        dom = _collect_dom(base, state["page"])
        headers = {"X-DocMind-Project": project_id}
        health_status, health = app_test.http_json(
            url + "/api/memory/health", headers=headers)
        context_status, context = app_test.http_json(
            f"http://{app_test.LOOPBACK}:{port}/api/memory/context?session_id={_SESSION}&mode=next&agent_id=main",
            headers=headers)
        if health_status != 200 or context_status != 200:
            raise app_test.AppTestError(
                f"记忆 API 读取失败：health={health_status} context={context_status}")
        project = health.get("project") or {}
        shared = health.get("shared") or {}
        api = {
            "project_id": health.get("project_id"),
            "candidate": project.get("candidate"),
            "shared_active": shared.get("active"),
            "context_ok": context.get("ok"),
            "context_project": context.get("project"),
        }
        utility_report = (_utility_acceptance(base, state["page"], url,
                                              project_id, task_text)
                          if task_text else None)
        href = str(page_action.locate(base, page=state["page"], selector="html").get("href") or "")
        project_read = page_action.read_page(
            base, page=state["page"], selector=".wb-proj-name", mode="text")
        if project_read.get("visible") is not True:
            raise app_test.AppTestError("顶栏当前项目名不可见")
        page_action.drain(state["page"], 0.5)
        diagnostics = page_action.diagnostics(state["page"])
        state["console_errors"] = list(diagnostics.get("console_errors") or [])
        state["failed_requests"] = list(diagnostics.get("failed_requests") or [])
        state["runtime_errors"] = list(diagnostics.get("runtime_errors") or [])
        evidence = {
            **dom,
            "route": href,
            "project_id": project_id,
            "project_name": str(project_read.get("text") or "").strip(),
            "api": api,
            "screenshot": screenshot["path"],
            "screenshot_sha256": screenshot["sha256"],
            "screenshot_bytes": screenshot["bytes"],
            "console_errors": state["console_errors"],
            "failed_requests": state["failed_requests"],
            "runtime_errors": state["runtime_errors"],
        }
        contract = build_contract(project_id)
        verdict = evaluate_contract(contract, evidence)
        if utility_report:
            utility_report["evidence"].update({
                "console_errors": state["console_errors"],
                "failed_requests": state["failed_requests"],
                "runtime_errors": state["runtime_errors"],
            })
            utility_report["verdict"] = evaluate_contract(
                utility_report["contract"], utility_report["evidence"])
        utility_verdict = (utility_report or {}).get("verdict")
        statuses = [verdict["status"]] + ([utility_verdict["status"]] if utility_verdict else [])
        status = "failed" if "failed" in statuses else (
            "inconclusive" if "inconclusive" in statuses else "passed")
        checks = [dict(row, name="health:" + row["name"]) for row in verdict["checks"]]
        missing = list(verdict["missing_evidence"])
        if utility_verdict:
            checks += [dict(row, name="utility:" + row["name"])
                       for row in utility_verdict["checks"]]
            missing += utility_verdict["missing_evidence"]
        out.update({
            "ok": status == "passed", "passed": status == "passed",
            "status": status, "checks": checks,
            "missing_evidence": missing,
            "contract": contract, "evidence": evidence,
            "utility_report": utility_report,
            "project_id": project_id, "url": target,
        })
    except (app_test.AppTestError, page_action.PageActionError,
            OSError, subprocess.SubprocessError) as exc:
        out["error"] = str(exc)[:500]
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"记忆面板语义验收异常：{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        cleanup = _cleanup(state, sandbox["sandbox"], existing_pages)
    out["cleanup"] = cleanup
    out["bundle"] = fresh
    out["elapsed"] = round(time.monotonic() - started, 2)
    if out["passed"] and not (cleanup.get("job_stopped") and cleanup.get("page_closed")
                              and cleanup.get("page_reaped")
                              and cleanup.get("preexisting_pages_preserved")
                              and cleanup.get("removed")):
        out["ok"] = out["passed"] = False
        out["status"] = "failed"
        out["error"] = "验收数据通过，但现场未完全收回"
    return out


def render(report: dict[str, Any]) -> str:
    payload = {
        "passed": bool(report.get("passed")),
        "status": report.get("status"),
        "project_id": report.get("project_id"),
        "failed_checks": [row for row in report.get("checks") or [] if row.get("ok") is not True],
        "missing_evidence": report.get("missing_evidence") or [],
        "screenshot": (report.get("evidence") or {}).get("screenshot"),
        "screenshot_sha256": (report.get("evidence") or {}).get("screenshot_sha256"),
        "utility_screenshot": ((report.get("utility_report") or {}).get("evidence") or {}).get("screenshot"),
        "utility_screenshot_sha256": ((report.get("utility_report") or {}).get("evidence") or {}).get("screenshot_sha256"),
        "cleanup": report.get("cleanup"),
        "elapsed": report.get("elapsed"),
        "error": report.get("error") or "",
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


__all__ = ["build_contract", "render", "run"]
