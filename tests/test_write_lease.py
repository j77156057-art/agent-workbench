"""结构化能力租约的检查边界；顶层聊天不再铸造写意图租约。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

import agent  # noqa: E402
import tools as T  # noqa: E402
from agent_runtime.tools import Capability  # noqa: E402


def _lease(*capabilities: str, status: str = "active", expires_at: float = 9e9) -> dict:
    return {
        "id": "lease-test",
        "capabilities": list(capabilities),
        "created_at": "2026-11-28T00:00:00+00:00",
        "expires_at": "2026-11-28T00:05:00+00:00",
        "expires_at_epoch": expires_at,
        "status": status,
        "source": "test",
    }


@pytest.fixture()
def agent_with_tools():
    return agent.Agent(llm=None, tool_registry=dict(T.TOOLS))


def test_write_lease_must_still_allow_reading(agent_with_tools):
    agent_with_tools.capability_lease = _lease(
        Capability.WRITE_LOCAL.value, Capability.READ_LOCAL.value,
        Capability.READ_EXTERNAL.value)
    blocked, reason = agent_with_tools._lease_blocked("read_file")
    assert blocked is False, f"写租约把只读拦了：{reason}"


def test_write_lease_does_not_grant_unrelated_capabilities(agent_with_tools):
    agent_with_tools.capability_lease = _lease(
        Capability.WRITE_LOCAL.value, Capability.READ_LOCAL.value,
        Capability.READ_EXTERNAL.value)
    for tool, capability in (("run_command", "exec"),
                             ("dev_commit", "admin"),
                             ("web_search", "network")):
        if tool not in agent_with_tools.tools:
            continue
        blocked, reason = agent_with_tools._lease_blocked(tool)
        assert blocked is True, f"{tool}（{capability}）被写租约放行了"
        assert capability in reason


def test_a_narrow_lease_does_not_authorize_writes(agent_with_tools):
    agent_with_tools.capability_lease = _lease(Capability.READ_LOCAL.value)
    assert agent_with_tools._lease_blocked("apply_edit")[0] is True


def test_an_expired_lease_is_blocked(agent_with_tools):
    agent_with_tools.capability_lease = _lease(
        Capability.WRITE_LOCAL.value, Capability.READ_LOCAL.value,
        expires_at=time.time() - 1)
    blocked, reason = agent_with_tools._lease_blocked("apply_edit")
    assert blocked is True
    assert "过期" in reason


def test_a_released_lease_is_blocked(agent_with_tools):
    agent_with_tools.capability_lease = _lease(
        Capability.WRITE_LOCAL.value, status="released")
    blocked, reason = agent_with_tools._lease_blocked("apply_edit")
    assert blocked is True
    assert "释放" in reason


def test_no_lease_is_allowed_by_check_side_but_denied_for_delegation(agent_with_tools):
    assert agent_with_tools._lease_blocked("apply_edit")[0] is False
    agent_with_tools.depth = 1
    assert agent_with_tools._intent_for_delegated("apply_edit") == agent._WRITE_INTENT_DENIED


def test_top_level_turn_does_not_mint_a_write_lease(agent_with_tools):
    assert agent_with_tools.depth == 0
    assert agent_with_tools._policy_decide("apply_edit", "path: a.txt").allowed
    assert agent_with_tools.capability_lease == {}
