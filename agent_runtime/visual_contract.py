"""Deterministic UI acceptance contracts and evidence evaluation."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit


class VisualContractError(ValueError):
    """A visual acceptance contract is malformed."""


def _required_text(value: Any, name: str, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VisualContractError(f"{name} 必须是非空字符串")
    text = value.strip()
    if len(text) > limit:
        raise VisualContractError(f"{name} 超过 {limit} 字")
    return text


def _string_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise VisualContractError(f"{name} 必须是数组")
    out = []
    for index, item in enumerate(value):
        out.append(_required_text(item, f"{name}[{index}]", 240))
    return out


def _route(value: Any, name: str) -> str:
    text = _required_text(value, name, 500)
    parsed = urlsplit(text)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
        raise VisualContractError(f"{name} 必须是站内绝对路径")
    return parsed.path


def normalize_contract(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise VisualContractError("契约必须是对象")
    contract_id = _required_text(raw.get("id"), "id", 120)
    goal = _required_text(raw.get("goal"), "goal", 1000)
    expected = raw.get("expected")
    forbidden = raw.get("forbidden") or {}
    if not isinstance(expected, dict) or not isinstance(forbidden, dict):
        raise VisualContractError("expected/forbidden 必须是对象")

    selectors = expected.get("selectors") or {}
    if not isinstance(selectors, dict):
        raise VisualContractError("expected.selectors 必须是对象")
    normalized_selectors = {}
    for selector, minimum in selectors.items():
        selector = _required_text(selector, "selector", 240)
        if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 0:
            raise VisualContractError(f"selector {selector!r} 的最小数量必须是非负整数")
        normalized_selectors[selector] = minimum

    api_values = expected.get("api_values") or {}
    if not isinstance(api_values, dict):
        raise VisualContractError("expected.api_values 必须是对象")
    normalized_api = {}
    for key, value in api_values.items():
        key = _required_text(key, "api key", 160)
        if isinstance(value, (dict, list, tuple)):
            raise VisualContractError(f"api value {key!r} 必须是标量")
        normalized_api[key] = value

    dom_values = expected.get("dom_values") or {}
    if not isinstance(dom_values, dict):
        raise VisualContractError("expected.dom_values 必须是对象")
    normalized_dom = {}
    for key, value in dom_values.items():
        key = _required_text(key, "dom key", 160)
        if isinstance(value, (dict, list, tuple)):
            raise VisualContractError(f"dom value {key!r} 必须是标量")
        normalized_dom[key] = value

    required_evidence = _string_list(raw.get("required_evidence"), "required_evidence")
    allowed_evidence = {"screenshot", "dom", "api"}
    unknown = sorted(set(required_evidence) - allowed_evidence)
    if unknown:
        raise VisualContractError("不支持的证据类型：" + "、".join(unknown))

    out = {
        "id": contract_id,
        "goal": goal,
        "expected": {
            "visible_text": _string_list(expected.get("visible_text"), "expected.visible_text"),
            "selectors": normalized_selectors,
            "api_values": normalized_api,
            "dom_values": normalized_dom,
        },
        "forbidden": {
            "visible_text": _string_list(forbidden.get("visible_text"), "forbidden.visible_text"),
            "project_ids": _string_list(forbidden.get("project_ids"), "forbidden.project_ids"),
        },
        "required_evidence": required_evidence,
    }
    if "route" in expected:
        out["expected"]["route"] = _route(expected["route"], "expected.route")
    if "project_id" in expected:
        out["expected"]["project_id"] = _required_text(
            expected["project_id"], "expected.project_id", 200)
    if "project_name" in expected:
        out["expected"]["project_name"] = _required_text(
            expected["project_name"], "expected.project_name", 200)
    if "active_tab" in expected:
        out["expected"]["active_tab"] = _required_text(
            expected["active_tab"], "expected.active_tab", 120)
    return out


def _present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def _same_scalar(observed: Any, wanted: Any) -> bool:
    return type(observed) is type(wanted) and observed == wanted


def evaluate_contract(raw_contract: Any, evidence: Any) -> dict[str, Any]:
    contract = normalize_contract(raw_contract)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool | None, detail: str, locator: Any = "") -> None:
        checks.append({"name": name, "ok": ok, "detail": detail,
                       "evidence": locator if _present(locator) else ""})

    if not isinstance(evidence, dict):
        add("evidence_object", False, "证据必须是对象")
        return {"contract_id": contract["id"], "status": "inconclusive",
                "passed": False, "checks": checks, "missing_evidence": list(contract["required_evidence"])}

    for kind in contract["required_evidence"]:
        present = _present(evidence.get(kind))
        add(f"evidence:{kind}", True if present else None,
            "证据已提供" if present else "缺少必需证据",
            evidence.get(kind) if kind != "screenshot" else evidence.get("screenshot_path") or evidence.get(kind))

    expected = contract["expected"]
    if "route" in expected:
        observed = evidence.get("route")
        path = urlsplit(str(observed or "")).path if observed is not None else ""
        add("route", None if observed is None else path == expected["route"],
            f"期望 {expected['route']}，实际 {path or '未读取'}", observed)
    if "project_id" in expected:
        observed = evidence.get("project_id")
        add("project_id", None if observed is None else observed == expected["project_id"],
            f"期望 {expected['project_id']}，实际 {observed or '未读取'}", observed)
    if "project_name" in expected:
        observed = str(evidence.get("project_name") or "").strip()
        add("project_name", None if evidence.get("project_name") is None
            else observed == expected["project_name"],
            f"期望 {expected['project_name']}，实际 {observed or '未读取'}", observed)
    if "active_tab" in expected:
        observed = str(evidence.get("active_tab") or "").strip()
        add("active_tab", None if evidence.get("active_tab") is None
            else observed == expected["active_tab"],
            f"期望 {expected['active_tab']}，实际 {observed or '未读取'}", observed)

    visible_text = str(evidence.get("visible_text") or "")
    text_known = evidence.get("visible_text") is not None
    text_complete = not bool(evidence.get("text_truncated"))
    for index, needle in enumerate(expected["visible_text"]):
        add(f"visible_text:{index}",
            (needle in visible_text) if text_known and text_complete else None,
            f"应出现：{needle}" if text_complete else "页面文本已截断，无法完整判定", needle)
    for index, needle in enumerate(contract["forbidden"]["visible_text"]):
        add(f"forbidden_text:{index}",
            (needle not in visible_text) if text_known and text_complete else None,
            f"不应出现：{needle}" if text_complete else "页面文本已截断，无法完整判定", needle)

    selectors = evidence.get("selectors")
    if selectors is None:
        for selector, minimum in expected["selectors"].items():
            add(f"selector:{selector}", None, f"期望至少 {minimum} 个，实际 未读取", selector)
    elif not isinstance(selectors, dict):
        add("selectors_object", False, "selectors 证据必须是对象")
    else:
        for selector, minimum in expected["selectors"].items():
            observed = selectors.get(selector)
            ok = None if observed is None else (
                isinstance(observed, int) and not isinstance(observed, bool) and observed >= minimum)
            add(f"selector:{selector}", ok,
                f"期望至少 {minimum} 个，实际 {observed if observed is not None else '未读取'}", selector)

    dom = evidence.get("dom")
    if dom is None:
        for key, wanted in expected["dom_values"].items():
            add(f"dom:{key}", None, f"期望 {wanted!r}，实际 未读取", f"dom.{key}")
    elif not isinstance(dom, dict):
        add("dom_object", False, "dom 证据必须是对象")
    else:
        for key, wanted in expected["dom_values"].items():
            observed = dom.get(key)
            add(f"dom:{key}", _same_scalar(observed, wanted),
                f"期望 {wanted!r}，实际 {observed!r}", f"dom.{key}")

    api = evidence.get("api")
    if api is None:
        for key, wanted in expected["api_values"].items():
            add(f"api:{key}", None, f"期望 {wanted!r}，实际 未读取", f"api.{key}")
    elif not isinstance(api, dict):
        add("api_object", False, "api 证据必须是对象")
    else:
        for key, wanted in expected["api_values"].items():
            observed = api.get(key)
            add(f"api:{key}", _same_scalar(observed, wanted),
                f"期望 {wanted!r}，实际 {observed!r}", f"api.{key}")

    forbidden_projects = set(contract["forbidden"]["project_ids"])
    observed_projects = {str(evidence.get("project_id") or "")}
    if isinstance(api, dict) and _present(api.get("project_id")):
        observed_projects.add(str(api.get("project_id")))
    observed_projects.discard("")
    hit = sorted(observed_projects & forbidden_projects)
    if forbidden_projects or "project_id" in expected:
        add("forbidden_project", None if not observed_projects else not bool(hit),
            f"命中禁用项目：{hit}" if hit else "未命中禁用项目",
            sorted(observed_projects))

    for key, label in (("runtime_errors", "runtime_errors"),
                       ("console_errors", "console_errors"),
                       ("failed_requests", "failed_requests")):
        if key in evidence:
            rows = evidence.get(key) or []
            add(label, not rows, f"{label} 数量：{len(rows)}", rows)

    failed = any(check["ok"] is False for check in checks)
    unknown = any(check["ok"] is None for check in checks)
    status = "failed" if failed else "inconclusive" if unknown else "passed"
    return {"contract_id": contract["id"], "status": status,
            "passed": status == "passed", "checks": checks,
            "missing_evidence": [kind for kind in contract["required_evidence"]
                                 if not _present(evidence.get(kind))]}


__all__ = ["VisualContractError", "evaluate_contract", "normalize_contract"]
