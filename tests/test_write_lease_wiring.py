"""门级接线：顶层直接执行，委派写操作必须持有父级结构化租约。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

import agent as agent_mod  # noqa: E402
import tools as T  # noqa: E402
from agent_runtime.tools import Capability  # noqa: E402
from config import set_runtime  # noqa: E402

_FINAL = "Final Answer: done"


def _act(tool: str, argument: str) -> str:
    return f"Action: {tool}\nAction Input: {argument}"


class _ScriptedLLM:
    provider = "fake"
    model = "fake"

    def __init__(self, scripts):
        self.scripts = scripts
        self.i = 0
        self.last_usage = {}

    def chat(self, messages, stream=True, **kwargs):
        script = self.scripts[min(self.i, len(self.scripts) - 1)]
        self.i += 1
        self.last_usage = {"prompt_tokens": 7, "completion_tokens": 3}
        return iter(script) if stream else script

    def count_tokens(self, text):
        return max(1, len(str(text)) // 3)


def _lease(*capabilities: str, expires_at: float = 9e9) -> dict:
    return {
        "id": "lease-test", "capabilities": list(capabilities),
        "status": "active", "expires_at_epoch": expires_at, "source": "test",
    }


def _drive(question: str, *, depth: int = 0, lease=None):
    called: list[str] = []
    old_tools = agent_mod.TOOLS

    def recorder(arg):
        called.append(arg)
        return "已写入"

    try:
        agent_mod.TOOLS = {"apply_edit": {"func": recorder},
                           "read_file": {"func": lambda _a: "内容"}}
        a = agent_mod.Agent(
            llm=_ScriptedLLM([_act("apply_edit", "path: x"), _FINAL]),
            tool_registry=dict(agent_mod.TOOLS), depth=depth,
            tool_allowlist=["apply_edit", "read_file"] if depth else None)
        if lease is not None:
            a.capability_lease = dict(lease)
        events = list(a.run(question, stream=True))
        return a, called, events
    finally:
        agent_mod.TOOLS = old_tools
        set_runtime("code_root", "")


@pytest.mark.parametrize("question", ["请修改 a.txt", "分析一下架构", "取消修改", "不要修改"])
def test_top_level_write_is_not_blocked_by_language_classification(question):
    a, called, events = _drive(question)
    assert called, f"顶层回合不应再按句子分类拦写：{question}"
    assert a.capability_lease == {}
    assert not [e for e in events if e.get("type") == "needs_confirmation"]


def test_child_without_lease_is_blocked_and_asks_for_confirmation():
    _a, called, events = _drive("coder", depth=1)
    assert not called
    assert any(e.get("type") == "needs_confirmation" for e in events)


def test_child_with_write_lease_runs_normally():
    lease = _lease(Capability.WRITE_LOCAL.value, Capability.READ_LOCAL.value,
                   Capability.READ_EXTERNAL.value)
    _a, called, events = _drive("coder", depth=1, lease=lease)
    assert called
    assert not [e for e in events if e.get("type") == "needs_confirmation"]


def test_child_with_expired_lease_is_blocked():
    lease = _lease(Capability.WRITE_LOCAL.value, Capability.READ_LOCAL.value,
                   expires_at=time.time() - 1)
    _a, called, events = _drive("coder", depth=1, lease=lease)
    assert not called
    assert any(e.get("type") == "needs_confirmation" for e in events)


def test_child_cannot_mint_its_own_lease():
    a = agent_mod.Agent(llm=None, tool_registry=dict(T.TOOLS), depth=1,
                        tool_allowlist=["apply_edit"])
    assert not hasattr(a, "_mint_write_lease")
    assert a.capability_lease == {}
