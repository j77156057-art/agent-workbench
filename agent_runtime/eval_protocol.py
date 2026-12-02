"""统一评估协议：规则、judge、baseline 与结果存储共用一套契约。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config import STATE_ROOT, state_path

PROTOCOL_VERSION = "eval-v1"
EVAL_ROOT = state_path("DOCMIND_EVAL_DIR", os.path.join(STATE_ROOT, ".docmind_evals"))


def tool_registry_hash(registry: Mapping[str, Any] | None = None) -> str:
    from .tools import coerce_tool_spec

    if registry is None:
        import tools as tools_mod

        registry = tools_mod.TOOLS
    rows = []
    for name, value in sorted((str(key), item) for key, item in registry.items()):
        try:
            spec = coerce_tool_spec(name, value)
        except TypeError:
            rows.append({"name": name, "invalid": True})
            continue
        rows.append({
            "name": spec.name,
            "capability": spec.capability.value,
            "side_effect": spec.side_effect.value,
            "parallel_safe": spec.parallel_safe,
            "group": spec.group,
            "domain": spec.domain,
            "facet": spec.facet,
            "verbatim": spec.verbatim,
            "verdict_authoritative": spec.verdict_authoritative,
            "applications": sorted(spec.applications),
            "input_schema": spec.input_schema,
        })
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _safe_threshold(value: Any) -> Any:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)) and not math.isfinite(float(value)):
        return str(value)
    return value


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def new_eval_id() -> str:
    return "eval-" + __import__("uuid").uuid4().hex[:20]


@dataclass(frozen=True)
class EvalRequest:
    eval_id: str = field(default_factory=new_eval_id)
    subject_ref: str = ""
    project_id: str = ""
    project_root: str = ""
    dataset_id: str = ""
    dataset_version: str = ""
    dataset_hash: str = ""
    case_id: str = ""
    subject_snapshot_hash: str = ""
    evaluator_id: str = "rules"
    evaluator_version: str = "1"
    evaluator_kind: str = "rule"
    evaluator_config_hash: str = ""
    baseline_ref: str = ""
    thresholds: Mapping[str, Any] = field(default_factory=dict)
    repo_commit: str = ""
    dirty_hash: str = ""
    tool_registry_hash: str = ""
    policy_pack_hash: str = ""
    model: str = ""
    sampling: Mapping[str, Any] = field(default_factory=dict)
    prompt_hash: str = ""
    memory_scope: str = ""
    network_mode: str = ""
    sandbox_mode: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "eval_id": self.eval_id,
            "subject_ref": self.subject_ref,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "dataset_hash": self.dataset_hash,
            "case_id": self.case_id,
            "subject_snapshot_hash": self.subject_snapshot_hash,
            "evaluator": {
                "id": self.evaluator_id, "version": self.evaluator_version,
                "kind": self.evaluator_kind, "config_hash": self.evaluator_config_hash,
            },
            "baseline_ref": self.baseline_ref,
            "thresholds": {str(key): _safe_threshold(value)
                           for key, value in dict(self.thresholds).items()},
            "environment": {
                "project_id": self.project_id, "project_root": self.project_root,
                "repo_commit": self.repo_commit, "dirty_hash": self.dirty_hash,
                "tool_registry_hash": self.tool_registry_hash,
                "policy_pack_hash": self.policy_pack_hash,
                "model": self.model, "sampling": dict(self.sampling),
                "prompt_hash": self.prompt_hash, "memory_scope": self.memory_scope,
                "network_mode": self.network_mode, "sandbox_mode": self.sandbox_mode,
            },
        }


@dataclass(frozen=True)
class EvalCheck:
    id: str
    kind: str
    status: str
    expected: Any = None
    observed_ref: str = ""
    evidence_refs: tuple[str, ...] = ()
    severity: str = "error"
    reason_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "kind": self.kind, "status": self.status,
            "expected": self.expected, "observed_ref": self.observed_ref,
            "evidence_refs": list(self.evidence_refs), "severity": self.severity,
            "reason_code": self.reason_code, "detail": self.detail,
        }


@dataclass
class EvalResult:
    eval_id: str
    case_id: str
    status: str
    passed: bool | None
    score: float | None
    checks: list[EvalCheck] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    judge: dict[str, Any] | None = None
    baseline_diff: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    request: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def event(self, event_type: str, payload: Mapping[str, Any] | None = None) -> None:
        self.events.append({
            "seq": len(self.events) + 1,
            "event_id": hashlib.sha256(f"{self.eval_id}:{len(self.events) + 1}".encode()).hexdigest()[:24],
            "type": event_type,
            "created_at": _now(),
            "payload": dict(payload or {}),
        })
        self.updated_at = _now()

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "eval_id": self.eval_id,
            "case_id": self.case_id,
            "status": self.status,
            "passed": self.passed,
            "score": self.score,
            "checks": [check.to_dict() for check in self.checks],
            "metrics": self.metrics,
            "judge": self.judge,
            "baseline_diff": self.baseline_diff,
            "events": self.events,
            "request": self.request,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EvalResult:
        checks = [EvalCheck(**item) for item in value.get("checks", []) if isinstance(item, Mapping)]
        return cls(
            eval_id=str(value.get("eval_id") or ""),
            case_id=str(value.get("case_id") or ""),
            status=str(value.get("status") or "error"),
            passed=value.get("passed"),
            score=value.get("score"),
            checks=checks,
            metrics=dict(value.get("metrics") or {}),
            judge=value.get("judge"),
            baseline_diff=value.get("baseline_diff"),
            events=list(value.get("events") or []),
            request=dict(value.get("request") or {}),
            created_at=str(value.get("created_at") or _now()),
            updated_at=str(value.get("updated_at") or _now()),
        )


def _rule_check(check: Mapping[str, Any]) -> EvalCheck:
    return EvalCheck(
        id=str(check.get("name") or "rule"),
        kind="rule",
        status="passed" if check.get("ok") else "failed",
        expected=True,
        observed_ref="legacy-check",
        reason_code="" if check.get("ok") else "rule_failed",
        detail=str(check.get("detail") or ""),
    )


def evaluate_legacy_record(record: Mapping[str, Any], request: EvalRequest,
                           *, llm: Any = None, use_judge: bool = False,
                           baseline: Mapping[str, Any] | None = None,
                           baseline_error: str = "") -> EvalResult:
    from agent_eval import judge_record, score_record

    result = EvalResult(
        eval_id=request.eval_id,
        case_id=request.case_id or str(record.get("id") or ""),
        status="unscored",
        passed=False,
        score=0.0,
        request=request.to_dict(),
    )
    result.event("request.accepted", {"subject_ref": request.subject_ref})
    rules = score_record(record, judge=False)
    result.checks = [_rule_check(check) for check in rules.get("checks", [])]
    result.score = float(rules.get("score") or 0.0)
    result.metrics = {
        "elapsed_s": record.get("elapsed_s"),
        "actions": len(record.get("actions") or []),
        "errors": 1 if record.get("error") else 0,
    }
    result.event("rules.completed", {"scored": bool(rules.get("scored")),
                                     "passed": bool(rules.get("passed"))})
    if not rules.get("scored"):
        result.status = "unscored"
        result.passed = False
        apply_eval_gates(result, request, baseline=baseline, baseline_error=baseline_error)
        result.event("eval.finalized", {"status": result.status})
        return result

    rules_passed = bool(rules.get("passed"))
    judge_status = "not_requested"
    if use_judge and llm is not None and (record.get("expect") or {}).get("judge_criteria"):
        judged = judge_record(llm, record, str(record["expect"]["judge_criteria"]))
        judge_status = str(judged.get("status") or "error")
        result.judge = judged
        result.checks.append(EvalCheck(
            id="llm_judge",
            kind="judge",
            status=judge_status,
            expected="passed",
            observed_ref="judge-response",
            reason_code="" if judge_status == "passed" else "judge_" + judge_status,
            detail=str(judged.get("reason") or ""),
        ))
        result.event("judge.completed", {"status": judge_status})

    if not rules_passed:
        result.status = "failed"
        result.passed = False
    elif judge_status == "error":
        result.status = "inconclusive"
        result.passed = False
    elif judge_status == "failed":
        result.status = "failed"
        result.passed = False
    else:
        result.status = "passed"
        result.passed = True
    apply_eval_gates(result, request, baseline=baseline, baseline_error=baseline_error)
    result.event("eval.finalized", {"status": result.status, "passed": result.passed})
    return result


def evaluate_workflow_report(report: Mapping[str, Any], request: EvalRequest,
                             *, baseline: Mapping[str, Any] | None = None,
                             baseline_error: str = "") -> EvalResult:
    result = EvalResult(
        eval_id=request.eval_id,
        case_id=request.case_id or str(report.get("workflow_id") or ""),
        status="failed",
        passed=False,
        score=0.0,
        request=request.to_dict(),
    )
    result.event("request.accepted", {"subject_ref": request.subject_ref})
    result.checks = [_rule_check(check) for check in report.get("checks", [])]
    result.score = float(report.get("score") or 0.0)
    result.metrics = dict(report.get("metrics") or {})
    result.metrics.update({"steps": report.get("steps"), "replans": report.get("replans"),
                           "task_count": report.get("task_count")})
    result.status = "passed" if report.get("passed") else "failed"
    result.passed = bool(report.get("passed"))
    result.event("rules.completed", {"passed": result.passed})
    apply_eval_gates(result, request, baseline=baseline, baseline_error=baseline_error)
    result.event("eval.finalized", {"status": result.status, "passed": result.passed})
    return result


def evaluate_workflow_state(state: Mapping[str, Any], request: EvalRequest,
                            *, baseline: Mapping[str, Any] | None = None,
                            baseline_error: str = "") -> EvalResult:
    from .workflow_eval import evaluate_workflow

    return evaluate_workflow_report(
        evaluate_workflow(state), request, baseline=baseline, baseline_error=baseline_error)


def aggregate_evaluations(items: Iterable[EvalResult | Mapping[str, Any]]) -> dict[str, Any]:
    rows = [item.to_dict() if isinstance(item, EvalResult) else dict(item) for item in items]
    scored = [row for row in rows if row.get("status") not in {"unscored", "error", "inconclusive"}]
    passed = [row for row in scored if row.get("passed")]
    return {
        "protocol_version": PROTOCOL_VERSION,
        "total": len(rows),
        "scored": len(scored),
        "unscored": sum(1 for row in rows if row.get("status") == "unscored"),
        "inconclusive": sum(1 for row in rows if row.get("status") in {"error", "inconclusive"}),
        "passed": len(passed),
        "failed": len(scored) - len(passed),
        "pass_rate": round(len(passed) / len(scored), 4) if scored else 0.0,
        "avg_score": round(sum(float(row.get("score") or 0) for row in scored) / len(scored), 4) if scored else 0.0,
        "items": rows,
    }


def compare_baseline(current: EvalResult | Mapping[str, Any],
                     baseline: EvalResult | Mapping[str, Any]) -> dict[str, Any]:
    new = current.to_dict() if isinstance(current, EvalResult) else dict(current)
    old = baseline.to_dict() if isinstance(baseline, EvalResult) else dict(baseline)
    regressed = bool(old.get("passed")) and new.get("status") == "failed"
    improved = new.get("status") == "passed" and old.get("status") == "failed"
    return {
        "baseline_eval_id": old.get("eval_id"),
        "current_eval_id": new.get("eval_id"),
        "regressed": regressed,
        "improved": improved,
        "baseline_status": old.get("status"),
        "current_status": new.get("status"),
    }


def _gate_check(check_id: str, kind: str, status: str, *, expected=None,
                detail="", reason_code="") -> EvalCheck:
    return EvalCheck(
        id=check_id, kind=kind, status=status, expected=expected,
        observed_ref="eval-gate", reason_code=reason_code, detail=detail,
    )


def apply_eval_gates(result: EvalResult, request: EvalRequest, *,
                     baseline: Mapping[str, Any] | None = None,
                     baseline_error: str = "") -> None:
    if request.baseline_ref:
        if baseline_error or baseline is None:
            result.status = "failed" if result.status == "failed" else "inconclusive"
            result.passed = False
            result.checks.append(_gate_check(
                "baseline", "baseline", "inconclusive", expected="available",
                detail=baseline_error or "基线不存在",
                reason_code=baseline_error or "baseline_missing"))
            result.event("baseline.checked", {"status": "inconclusive",
                                              "reason": baseline_error or "baseline_missing"})
        else:
            diff = compare_baseline(result, baseline)
            result.baseline_diff = diff
            if result.status in {"unscored", "inconclusive"}:
                check_status = "inconclusive"
            else:
                check_status = "failed" if diff.get("regressed") else "passed"
            result.checks.append(_gate_check(
                "baseline", "baseline", check_status, expected="not_regressed",
                detail=("基线通过、当前未通过" if diff.get("regressed") else "未发现通过→失败回归"),
                reason_code="baseline_regressed" if diff.get("regressed") else ""))
            result.event("baseline.checked", diff)
    thresholds = dict(request.thresholds or {})
    if not thresholds:
        return
    supported = {"min_score", "max_errors", "max_elapsed_s"}
    unknown = sorted(set(thresholds) - supported)
    if unknown:
        if result.status != "failed":
            result.status = "inconclusive"
            result.passed = False
        result.checks.append(_gate_check(
            "threshold:unknown", "threshold", "inconclusive",
            expected=sorted(supported), detail="未知阈值：%s" % ", ".join(unknown),
            reason_code="threshold_unknown"))
    for key in sorted(supported & set(thresholds)):
        raw = thresholds.get(key)
        try:
            limit = float(raw)
        except (TypeError, ValueError):
            limit = -1.0
        valid = (not isinstance(raw, bool) and math.isfinite(limit)
                 and limit >= 0 and (key != "min_score" or limit <= 1))
        if not valid:
            if result.status != "failed":
                result.status = "inconclusive"
                result.passed = False
            result.checks.append(_gate_check(
                "threshold:" + key, "threshold", "inconclusive", expected=_safe_threshold(raw),
                detail="阈值取值非法", reason_code="threshold_invalid"))
            continue
        if key == "min_score":
            observed = result.score
        elif key == "max_errors":
            observed = result.metrics.get("errors")
        else:
            observed = result.metrics.get("elapsed_s")
        if observed is None:
            if result.status != "failed":
                result.status = "inconclusive"
                result.passed = False
            result.checks.append(_gate_check(
                "threshold:" + key, "threshold", "inconclusive", expected=limit,
                detail="缺少对应指标", reason_code="threshold_metric_missing"))
            continue
        try:
            value = float(observed)
        except (TypeError, ValueError):
            value = float("inf")
        passed = value >= limit if key == "min_score" else value <= limit
        if not passed:
            result.status = "failed"
            result.passed = False
        result.checks.append(_gate_check(
            "threshold:" + key, "threshold", "passed" if passed else "failed",
            expected=limit, detail="实际 %s" % value,
            reason_code="" if passed else "threshold_not_met"))
    result.event("thresholds.checked", {
        "thresholds": {str(key): _safe_threshold(value)
                       for key, value in thresholds.items()},
        "status": result.status,
    })


class EvalStore:
    def __init__(self, root: str | Path = EVAL_ROOT):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, eval_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(eval_id or ""))[:120]
        if not safe:
            raise ValueError("eval_id 不能为空")
        return self.root / (safe + ".json")

    def save(self, result: EvalResult) -> None:
        target = self._path(result.eval_id)
        payload = json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str) + "\n"
        fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(self.root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp, target)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    def get(self, eval_id: str) -> EvalResult | None:
        try:
            value = json.loads(self._path(eval_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return EvalResult.from_dict(value) if isinstance(value, dict) else None

    def list(self, *, limit: int = 50, project_id: str | None = None) -> list[dict[str, Any]]:
        rows = []
        for path in self.root.glob("*.json"):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(value, dict):
                if project_id is not None:
                    request = value.get("request") if isinstance(value.get("request"), dict) else {}
                    environment = request.get("environment") if isinstance(request.get("environment"), dict) else {}
                    if str(environment.get("project_id") or "") != str(project_id):
                        continue
                rows.append(value)
        rows.sort(key=lambda row: str(row.get("updated_at") or ""), reverse=True)
        return rows[:max(1, min(200, int(limit or 50)))]


def resolve_baseline(request: EvalRequest, store: EvalStore | None = None
                     ) -> tuple[dict[str, Any] | None, str]:
    ref = str(request.baseline_ref or "").strip()
    if not ref:
        return None, ""
    store = store or EvalStore()
    if ref.startswith("eval-"):
        baseline = store.get(ref)
        if baseline is None:
            return None, "baseline_missing"
        row = baseline.to_dict()
        base_req = row.get("request") or {}
        base_env = base_req.get("environment") or {}
        current_project = str(request.project_id or "").strip()
        baseline_project = str(base_env.get("project_id") or "").strip()
        if not current_project or not baseline_project:
            return None, "baseline_project_missing"
        if current_project != baseline_project:
            return None, "baseline_project_mismatch"
        if not request.dataset_id or not str(base_req.get("dataset_id") or ""):
            return None, "baseline_dataset_missing"
        if request.dataset_id != base_req.get("dataset_id"):
            return None, "baseline_dataset_mismatch"
        if not request.case_id or not str(row.get("case_id") or ""):
            return None, "baseline_case_missing"
        if request.case_id != row.get("case_id"):
            return None, "baseline_case_mismatch"
        return row, ""
    root = Path(__file__).resolve().parents[1]
    case_id = str(request.case_id or "")
    if not case_id:
        return None, "baseline_case_missing"
    if ref == "golden-v2":
        path = root / "golden" / "results_baseline.jsonl"
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and str(row.get("id") or "") == case_id:
                        from agent_eval import score_record
                        scored = score_record(row, judge=False)
                        return {"eval_id": ref, "case_id": case_id,
                                "status": "passed" if scored.get("passed") else "failed",
                                "passed": bool(scored.get("passed")),
                                "score": scored.get("score")}, ""
        except OSError:
            pass
        return None, "baseline_missing"
    if ref == "docmind-game-workflows":
        path = root / ".github" / "workflow-eval-baseline.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            for row in payload.get("items", []):
                if isinstance(row, dict) and str(row.get("case_id") or "") == case_id:
                    return {"eval_id": ref, "case_id": case_id,
                            "status": "passed" if row.get("passed") else "failed",
                            "passed": bool(row.get("passed")),
                            "score": row.get("score")}, ""
        except (OSError, ValueError):
            pass
        return None, "baseline_missing"
    return None, "baseline_unknown"


__all__ = [
    "PROTOCOL_VERSION", "EvalCheck", "EvalRequest", "EvalResult", "EvalStore",
    "aggregate_evaluations", "apply_eval_gates", "compare_baseline",
    "evaluate_legacy_record", "evaluate_workflow_report", "evaluate_workflow_state",
    "new_eval_id", "resolve_baseline", "tool_registry_hash",
]
