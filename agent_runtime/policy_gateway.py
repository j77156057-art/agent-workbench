"""统一工具策略决策：只回答是否允许，不执行工具。"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from config import APPROVAL_TTL_SECONDS, CAPABILITY_LEASE_RENEW_MARGIN_S

from .tools import Capability, ToolSpec

POLICY_PACK_VERSION = "harness-policy-v1"
_WRITE_CAPABILITIES = frozenset({Capability.WRITE_LOCAL, Capability.WRITE_EXTERNAL})
_POLICY_RULE_IDS = (
    "tool.allowlist", "write.delegated_approval", "write.authorization",
    "web.enabled", "capability.lease", "project.stage", "budget", "deadline",
    "default.allow",
)


class PolicyOutcome(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    NEEDS_APPROVAL = "needs_approval"


@dataclass(frozen=True)
class PolicyContext:
    project_id: str = ""
    session_id: str = ""
    turn_id: str = ""
    run_id: str = ""
    agent_id: str = ""
    workflow_id: str = ""
    plan_id: str = ""
    task_id: str = ""
    surface: str = "workbench"
    channel: str = "direct"
    depth: int = 0
    stage_root: str = ""
    origin_root: str = ""
    tool_allowed: bool = True
    web_allowed: bool = True
    lease_allowed: bool = True
    lease_reason: str = ""
    write_intent: str = "granted"
    stage_allowed: bool = True
    stage_reason: str = ""
    budget_ok: bool = True
    deadline_ok: bool = True
    approval_ref: str = ""
    policy_pack_version: str = POLICY_PACK_VERSION


@dataclass(frozen=True)
class ToolCall:
    spec: ToolSpec
    argument: str
    normalized_argument: str = ""
    idempotency_key: str = ""
    targets: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PolicyDecision:
    outcome: PolicyOutcome
    decision_id: str
    reason_code: str
    message: str
    rule_ids: tuple[str, ...]
    args_hash: str
    policy_hash: str
    effective_argument: str
    approval_action: str = ""
    approval_target: str = ""
    approval_ttl_seconds: int = 0

    @property
    def allowed(self) -> bool:
        return self.outcome is PolicyOutcome.ALLOW

    @property
    def needs_approval(self) -> bool:
        return self.outcome is PolicyOutcome.NEEDS_APPROVAL

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "decision_id": self.decision_id,
            "reason_code": self.reason_code,
            "message": self.message,
            "rule_ids": list(self.rule_ids),
            "args_hash": self.args_hash,
            "policy_hash": self.policy_hash,
            "effective_argument": self.effective_argument,
            "approval": {
                "action": self.approval_action,
                "target": self.approval_target,
                "ttl_seconds": self.approval_ttl_seconds,
            },
        }


def canonical_argument(call: ToolCall) -> str:
    return str(call.normalized_argument or call.argument or "")


def hash_tool_argument(name: str, argument: str) -> str:
    payload = str(name) + "\0" + str(argument or "")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def argument_hash(call: ToolCall) -> str:
    return hash_tool_argument(call.spec.name, canonical_argument(call))


def policy_pack_hash(version: str = POLICY_PACK_VERSION) -> str:
    payload = "|".join((str(version), str(APPROVAL_TTL_SECONDS),
                        str(CAPABILITY_LEASE_RENEW_MARGIN_S), *_POLICY_RULE_IDS))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _decision(call: ToolCall, context: PolicyContext, outcome: PolicyOutcome,
              reason_code: str, message: str, *rule_ids: str) -> PolicyDecision:
    arg = canonical_argument(call)
    digest = argument_hash(call)
    pack_hash = policy_pack_hash(context.policy_pack_version)
    approval = outcome is PolicyOutcome.NEEDS_APPROVAL
    return PolicyDecision(
        outcome=outcome,
        decision_id="policy-" + digest[:20],
        reason_code=reason_code,
        message=message,
        rule_ids=tuple(rule_ids),
        args_hash=digest,
        policy_hash=pack_hash,
        effective_argument=arg,
        approval_action=call.spec.name if approval else "",
        approval_target=digest if approval else "",
        approval_ttl_seconds=APPROVAL_TTL_SECONDS if approval else 0,
    )


def evaluate_policy(context: PolicyContext, call: ToolCall) -> PolicyDecision:
    spec = call.spec
    if not context.tool_allowed:
        return _decision(call, context, PolicyOutcome.DENY, "tool_not_allowlisted",
                         "当前 Agent 不在该工具的白名单内。", "tool.allowlist")
    if spec.capability in _WRITE_CAPABILITIES and context.write_intent != "granted":
        if context.depth > 0 and context.write_intent == "denied":
            return _decision(call, context, PolicyOutcome.NEEDS_APPROVAL,
                             "delegated_write_unapproved",
                             "委派子代理没有可用的写授权租约。", "write.delegated_approval")
        reason = "write_intent_uncertain" if context.write_intent == "uncertain" else "write_not_authorized"
        return _decision(call, context, PolicyOutcome.DENY, reason,
                         "当前调用未获得写授权。", "write.authorization")
    if spec.group == "web" and not context.web_allowed:
        return _decision(call, context, PolicyOutcome.DENY, "web_disabled",
                         "联网搜索未开启。", "web.enabled")
    if not context.lease_allowed:
        return _decision(call, context, PolicyOutcome.DENY, "lease_blocked",
                         context.lease_reason or "当前能力租约不允许该工具。", "capability.lease")
    if not context.stage_allowed:
        return _decision(call, context, PolicyOutcome.DENY, "project_stage_blocked",
                         context.stage_reason or "试做区禁止调用该工具。", "project.stage")
    if not context.budget_ok:
        return _decision(call, context, PolicyOutcome.DENY, "budget_exhausted",
                         "本轮预算已耗尽。", "budget")
    if not context.deadline_ok:
        return _decision(call, context, PolicyOutcome.DENY, "deadline_exceeded",
                         "本轮已超出时间上限。", "deadline")
    return _decision(call, context, PolicyOutcome.ALLOW, "allowed", "允许执行。", "default.allow")


__all__ = [
    "POLICY_PACK_VERSION", "PolicyContext", "PolicyDecision", "PolicyOutcome",
    "ToolCall", "argument_hash", "canonical_argument", "evaluate_policy",
    "hash_tool_argument", "policy_pack_hash",
]
