# -*- coding: utf-8 -*-
"""运行洞察聚合 /api/insights/overview：只读聚合契约与边界（全部离线打桩，不读真实账本）。"""
import copy
import unittest
from unittest.mock import patch

import api
import agent_workbench
from agent_runtime import delegation
from starlette.testclient import TestClient


def _step(action, latency=0, arg=0, obs=0):
    return {"action": action, "latency_ms": latency, "arg_chars": arg, "obs_chars": obs}


ROWS = [
    {
        "turn_id": "t1", "ts": "2026-12-01T10:00:00", "session_id": "s1", "provider": "opencode",
        "model": "real-model", "question_chars": 10, "final_chars": 30, "prompt_tokens": 100,
        "completion_tokens": 50, "cache_read_tokens": 20, "cache_creation_tokens": 0,
        "total_tokens": 150, "elapsed_ms": 1000, "llm_ms": 700, "steps": [_step("read_file", 12, 8, 40)],
        "n_steps": 1, "outcome": "completed", "verified": True, "error": None, "aborted": False,
        "injection": [
            {"layer_key": "rule", "chars": 100, "text": "R"},
            {"layer_key": "legacy", "chars": 200, "text": "L" * 600},
        ],
    },
    {
        "turn_id": "t2", "ts": "2026-12-01T10:01:00", "session_id": "sub-anon-demo", "provider": "mock",
        "model": "mm", "question_chars": 5, "final_chars": 0, "prompt_tokens": 0,
        "completion_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 0,
        "total_tokens": 0, "elapsed_ms": 500, "llm_ms": 300,
        "steps": [_step("delegate", 4, 2, 10), _step("apply_edit", 6, 3, 12)],
        "n_steps": 2, "outcome": "failed", "verified": False, "error": "boom", "aborted": False,
        "injection": [],
    },
]
ROSTER = {
    "count": 3, "restored_from_sessions": 2, "other_project_sessions": 1, "source": "fixture", "error": "",
    "items": [
        {"agent_id": "main", "name": "平台助手", "role": "main", "role_label": "平台助手", "status": "active",
         "status_label": "在线", "message_count": 4, "last_active": "2026-12-01T10:00:00", "session_id": "s1",
         "is_main": True, "archive_source": "", "chat_session_id": "", "depth": None},
        {"agent_id": "ag-1", "name": "检索专员 · 1", "role": "researcher", "role_label": "检索专员", "status": "unknown",
         "status_label": "结果未知", "message_count": 2, "last_active": "2026-11-09T19:50:12", "session_id": "",
         "is_main": False, "archive_source": "sessions", "chat_session_id": "sub-ag-1", "depth": 1},
        {"agent_id": "ag-2", "name": "实现专员 · 2", "role": "coder", "role_label": "实现专员", "status": "unknown",
         "status_label": "结果未知", "message_count": 1, "last_active": "2026-11-09T19:46:00", "session_id": "",
         "is_main": False, "archive_source": "sessions", "chat_session_id": "sub-ag-2", "depth": 1},
    ],
}
TREE = {
    "nodes": [
        {"id": "main", "parent_id": "", "role": "main", "task": "主 Agent", "depth": 0, "status": "active", "children": [], "session_id": "s1"},
        {"id": "node-1", "parent_id": "main", "role": "researcher", "task": "查资料", "depth": 1, "status": "pending", "children": [], "session_id": "s1"},
    ],
    "pending": [{"id": "node-1"}], "alerts": [],
    "limits": {"max_depth": 4, "max_branches": 12, "max_children": 4},
    "heartbeat_config": {"interval_seconds": 15, "stale_factor": 3},
}
CURRENT_ROSTER = {
    "count": 1, "restored_from_sessions": 0, "other_project_sessions": 0, "source": "fixture", "error": "",
    "items": [ROSTER["items"][0]],
}
SESSION = {
    "turns": [
        {
            "user": "你好世界", "assistant": "回答内容", "turn_id": "own-1", "ts": "2026-12-01T10:00:00",
            "trace": [
                {"type": "action", "text": "read_file(path: a.py)"},
                {"type": "observation", "text": "hello", "ok": True},
                {"type": "thought", "text": "想一想"},
                {"type": "action", "text": "delegate(task: 查)"},
            ],
        },
        {"user": "再来", "assistant": "好", "turn_id": "own-2", "ts": "2026-12-01T10:01:00", "trace": []},
    ],
    "updated_at": "2026-12-01T10:01:00",
}


class InsightsOverviewTests(unittest.TestCase):
    def _get(self, session=None, rows=None, roster=None, current=None):
        with patch.object(api.agent_trace, "recent", return_value=[dict(r) for r in (rows or ROWS)]) as recent, \
             patch.object(api.agent_trace, "summary", return_value={"turns": 10}), \
             patch.object(api, "_request_project_id", return_value="prj-test"), \
             patch.object(api.session_store, "load", return_value=session or SESSION), \
             patch.object(agent_workbench, "roster", side_effect=[roster or ROSTER, current or CURRENT_ROSTER]), \
             patch.object(delegation, "tree", return_value=TREE), \
             patch("config.get_runtime", side_effect=lambda key: {"llm_provider": "opencode", "llm_model": "real-model"}.get(key)), \
             patch("config.model_capability", return_value={"context_window": 65536}):
            with TestClient(api.app) as client:
                res = client.get("/api/insights/overview?limit=2&session_id=s1")
        self.assertEqual(res.status_code, 200)
        return res.json(), recent.call_args

    def test_aggregates_trace_and_flags_partial_scope(self):
        d, recent_call = self._get()
        self.assertTrue(d["ok"])
        self.assertEqual(recent_call.args[0], 2, "limit must reach agent_trace.recent")
        self.assertEqual(d["scope"]["sampled_turns"], 2)
        self.assertEqual(d["scope"]["ledger_turns"], 10)
        self.assertFalse(d["scope"]["is_complete"], "2/10 sampled must not claim complete ledger")
        t = d["trace"]["totals"]
        self.assertEqual(t["turns"], 2)
        self.assertEqual(t["steps"], 3)
        self.assertEqual(t["delegation_calls"], 1)
        self.assertEqual(t["model_replies"], 1)
        self.assertEqual(t["errors"], 1)
        self.assertEqual(t["verified"], 1)
        self.assertEqual(t["avg_elapsed_ms"], 750)
        self.assertEqual(t["llm_ms"], 1000)
        self.assertEqual(t["orchestration_ms"], 500, "orchestration = elapsed - llm, per row")
        self.assertEqual(d["trace"]["tokens"], {"prompt": 100, "completion": 50, "cache_read": 20, "cache_creation": 0, "total": 150})
        self.assertEqual(d["trace"]["chars"]["question"], 15)
        self.assertEqual(d["trace"]["chars"]["final"], 30)
        self.assertEqual(d["trace"]["chars"]["injection"], 300)
        self.assertEqual([o["key"] for o in d["trace"]["outcomes"]], ["completed", "failed"])
        self.assertEqual([p["provider"] for p in d["trace"]["providers"]], ["opencode", "mock"])
        self.assertEqual(d["trace"]["providers"][0]["tokens"], 150)

    def test_injection_layers_tools_timeline_and_latest_preview(self):
        d, _ = self._get()
        inj = d["trace"]["injection"]
        self.assertEqual((inj["turns"], inj["blocks"], inj["chars"]), (1, 2, 300))
        self.assertEqual([l["key"] for l in inj["layers"]], ["legacy", "rule"], "layers sorted by chars desc")
        self.assertEqual(inj["layers"][0]["label"], "项目长期记忆")
        self.assertEqual(inj["latest"]["turn_id"], "t1")
        self.assertEqual(inj["latest"]["layers"][0]["text"], "R", "latest snapshot keeps recorded layer order")
        self.assertEqual(len(inj["latest"]["layers"][1]["text"]), 420, "preview must be truncated, not full memory text")
        acts = {a["action"]: a for a in d["trace"]["tools"]["by_action"]}
        self.assertEqual(acts["read_file"]["count"], 1)
        self.assertEqual(acts["read_file"]["latency_ms"], 12)
        self.assertEqual(acts["apply_edit"]["count"], 1)
        cats = {c["key"]: c["count"] for c in d["trace"]["tools"]["by_category"]}
        self.assertEqual(cats, {"inspect": 1, "delegate": 1, "edit": 1})
        self.assertEqual(d["trace"]["tools"]["total"], 3)
        self.assertEqual(len(d["trace"]["timeline"]), 2)
        self.assertEqual([r["turn_id"] for r in d["trace"]["timeline"]], ["t1", "t2"])
        self.assertEqual(d["trace"]["timeline"][0]["injected_chars"], 300)

    def test_persisted_turn_usage_snapshot_is_preferred_over_ledger_fallback(self):
        session = copy.deepcopy(SESSION)
        session["turns"][1]["usage"] = {
            "used_tokens": 4096, "context_window": 65536, "prompt_budget": 60000,
            "percent": 7, "level": "ok", "history_tokens": 1200,
            "compact_trigger_tokens": 48000, "compact_percent": 3,
            "text": "snapshot must not carry prompt text",
        }
        d, _ = self._get(session=session)
        own = d["session"]["latest_token_turn"]
        self.assertEqual(own["turn_id"], "own-2", "completed turn snapshot must beat the older ledger fallback")
        self.assertEqual(own["usage_source"], "turn_snapshot")
        self.assertEqual(own["prompt_tokens"], 4096)
        self.assertEqual(own["context_window"], 65536)
        self.assertEqual(own["percent"], 7)
        self.assertEqual(own["history_tokens"], 1200)
        self.assertEqual(own["compact_percent"], 3)
        self.assertEqual(own["level"], "ok")
        self.assertEqual(own["completion_tokens"], 0)
        self.assertNotIn("text", own, "usage snapshot response must stay numeric (no prompt正文)")
        by_turn = d["conversation"]["by_turn"]
        self.assertEqual(by_turn[1]["context_used_tokens"], 4096)
        self.assertEqual(by_turn[1]["context_window"], 65536)
        self.assertEqual(by_turn[1]["context_percent"], 7)
        self.assertNotIn("context_used_tokens", by_turn[0], "missing old-turn snapshot stays omitted, not estimated")
        # 旧会话没有 usage 时既有账本回落保持原样，并标明来源。
        legacy, _ = self._get()
        self.assertEqual(legacy["session"]["latest_token_turn"]["turn_id"], "t1")
        self.assertEqual(legacy["session"]["latest_token_turn"]["usage_source"], "ledger")

    def test_model_session_fleet_and_delegation_are_filled_read_only(self):
        d, _ = self._get()
        self.assertEqual(d["model"], {"provider": "opencode", "model": "real-model", "context_window": 65536})
        self.assertEqual(d["session"]["turns"], 2)
        self.assertEqual(d["session"]["user_chars"], len("你好世界") + len("再来"))
        self.assertEqual(d["session"]["assistant_chars"], len("回答内容") + len("好"))
        self.assertEqual(d["session"]["trace_steps"], 4)
        self.assertEqual(d["session"]["turns"], 2)
        own = d["session"]["latest_token_turn"]
        self.assertEqual(own["turn_id"], "t1", "fallback must use the current session's own turn")
        self.assertEqual((own["prompt_tokens"], own["completion_tokens"]), (100, 50))
        conv = d["conversation"]
        self.assertEqual(conv["turns"], 2)
        self.assertEqual((conv["actions"], conv["observations"], conv["thoughts"], conv["reflections"]), (2, 1, 1, 0))
        self.assertEqual(conv["trace_events"], 4)
        self.assertEqual(conv["delegation_calls"], 1)
        self.assertEqual(conv["observation_chars"], 5)
        self.assertEqual(conv["thought_chars"], 3)
        tools = {t["action"]: t for t in conv["tool_counts"]}
        self.assertEqual(tools["read_file"]["label"], "读取文件")
        self.assertEqual(tools["read_file"]["category"], "inspect")
        self.assertEqual(tools["delegate"]["category"], "delegate")
        self.assertEqual(conv["by_turn"][0]["index"], 1)
        self.assertEqual(conv["by_turn"][0]["events"], 4)
        self.assertEqual(conv["by_turn"][1]["events"], 0)
        self.assertEqual(conv["first_ts"], "2026-12-01T10:00:00")
        self.assertEqual(conv["last_ts"], "2026-12-01T10:01:00")
        fl = d["fleet"]
        self.assertEqual(fl["current_roster"]["count"], 1, "current conversation roster excludes restored archive agents")
        self.assertEqual([a["agent_id"] for a in fl["current_roster"]["items"]], ["main"])
        self.assertEqual(fl["roster"]["count"], 3)
        self.assertEqual(fl["roster"]["restored_from_sessions"], 2)
        self.assertEqual(fl["roster"]["other_project_sessions"], 1)
        self.assertEqual([a["agent_id"] for a in fl["roster"]["items"]], ["main", "ag-1", "ag-2"])
        self.assertEqual(fl["delegation"]["pending_count"], 1)
        self.assertEqual(fl["delegation"]["alerts_count"], 0)
        self.assertEqual(fl["delegation"]["limits"]["max_depth"], 4)
        self.assertEqual(len(fl["delegation"]["nodes"]), 2)
        self.assertEqual(fl["trace"]["totals"]["turns"], 1)
        self.assertEqual(fl["trace"]["totals"]["sessions"], 1)
        self.assertEqual(fl["trace"]["timeline"][0]["session_id"], "sub-anon-demo")
        self.assertTrue(fl["trace"]["timeline"][0]["has_error"])
        self.assertEqual(fl["trace"]["top_sessions"][0]["turns"], 1)

    def test_current_conversation_subagent_runs_are_excluded_from_history_totals(self):
        # 真实委派后，本轮成员的 sub-* trace 也落在本机账本里。当前花名册的
        # chat_session_id 是精确的排除集合，不能再把它们算成“历史子运行”。
        child = copy.deepcopy(ROSTER["items"][1])
        child.update({"status": "completed", "status_label": "已完成", "session_id": "s1"})
        current = copy.deepcopy(CURRENT_ROSTER)
        current["items"].append(child)
        current["count"] = len(current["items"])
        roster = copy.deepcopy(current)  # 真实场景：项目档案 == 当前花名册，没有其它会话归档
        row = {
            "turn_id": "sub-live-1", "ts": "2026-12-01T10:02:00", "session_id": "sub-ag-1",
            "provider": "opencode", "model": "real-model", "question_chars": 30,
            "final_chars": 10, "prompt_tokens": 500, "completion_tokens": 20,
            "cache_read_tokens": 0, "cache_creation_tokens": 0, "total_tokens": 520,
            "elapsed_ms": 900, "llm_ms": 600, "llm_calls": 1,
            "steps": [{"action": "read_file", "latency_ms": 1, "arg_chars": 12, "obs_chars": 40}],
            "n_steps": 1, "outcome": "completed", "verified": True, "error": None,
            "aborted": False, "injection": [],
        }
        rows = [copy.deepcopy(ROWS[0]), row]
        d, _ = self._get(rows=rows, roster=roster, current=current)
        fl = d["fleet"]
        self.assertEqual([a["agent_id"] for a in fl["current_roster"]["items"]], ["main", "ag-1"])
        self.assertEqual(fl["roster"]["count"], 2)
        self.assertEqual(fl["current_roster"]["count"], 2)
        self.assertEqual(fl["trace"]["totals"]["turns"], 0, "本轮子 Agent 的 trace 不得计为历史子运行")
        self.assertEqual(fl["trace"]["totals"]["sessions"], 0)
        self.assertEqual(fl["trace"]["totals"]["tokens"], 0)
        self.assertEqual(fl["trace"]["timeline"], [])
        self.assertEqual(fl["trace"]["top_sessions"], [])
        # 其它会话/更早账本里的 sub-* 运行仍保留为历史。
        another = copy.deepcopy(row)
        another.update({"turn_id": "sub-other-1", "session_id": "sub-anon-other"})
        d2, _ = self._get(rows=[copy.deepcopy(ROWS[0]), row, another], roster=roster, current=current)
        hist = d2["fleet"]["trace"]
        self.assertEqual(hist["totals"]["turns"], 1)
        self.assertEqual([t["session_id"] for t in hist["timeline"]], ["sub-anon-other"])

    def test_unknown_roster_or_delegation_errors_do_not_500(self):
        with patch.object(api.agent_trace, "recent", return_value=[]), \
             patch.object(api.agent_trace, "summary", return_value={"turns": 0}), \
             patch.object(api, "_request_project_id", return_value=""), \
             patch.object(api.session_store, "load", side_effect=RuntimeError("disk down")), \
             patch.object(agent_workbench, "roster", side_effect=RuntimeError("roster down")), \
             patch.object(delegation, "tree", side_effect=RuntimeError("tree down")), \
             patch("config.get_runtime", side_effect=RuntimeError("cfg down")):
            with TestClient(api.app) as client:
                res = client.get("/api/insights/overview?limit=0&session_id=")
        self.assertEqual(res.status_code, 200)
        d = res.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["trace"]["totals"]["turns"], 0)
        self.assertEqual(d["model"]["context_window"], 0)
        self.assertEqual(d["fleet"]["roster"]["error"], "roster down")
        self.assertEqual(d["fleet"]["current_roster"]["error"], "roster down")
        self.assertEqual(d["fleet"]["delegation"]["error"], "tree down")
        self.assertEqual(d["session"]["turns"], 0)
        self.assertEqual(d["conversation"]["turns"], 0)
        self.assertEqual(d["conversation"]["trace_events"], 0)
        self.assertEqual(d["conversation"]["tool_counts"], [])
        self.assertIsNone(d["session"]["latest_token_turn"])
        self.assertEqual(d["trace"]["injection"]["latest"], None)


if __name__ == "__main__":
    unittest.main()
