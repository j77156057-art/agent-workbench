# -*- coding: utf-8 -*-
""" /trace 来源分类、筛选、搜索、分页与旧接口兼容（临时账本，离线）。"""
import json
import os
import shutil
import tempfile
import unittest

import agent_trace
import api
from starlette.testclient import TestClient


def _row(**kw):
    base = {
        "session_id": "s", "turn_id": "t", "provider": "opencode", "model": "m",
        "outcome": "completed", "prompt_tokens": 0, "completion_tokens": 0,
        "elapsed_ms": 100, "error": None, "aborted": False, "steps": [], "ts": "2026-12-01T10:00:00",
    }
    base.update(kw)
    return base


# 写入顺序 = 旧→新；stub 最新。
ROWS = [
    _row(session_id="sub-test-1", turn_id="turn-fake-1", provider="fake", model="fake-x",
         prompt_tokens=10, completion_tokens=5, elapsed_ms=100, outcome="completed", ts="2026-12-01T10:00:01"),
    _row(session_id="legacy-1", turn_id="turn-legacy-1", provider="", model="old-model",
         prompt_tokens=0, completion_tokens=0, elapsed_ms=50, outcome="format_stall", ts="2026-12-01T10:00:02"),
    _row(session_id="sess-mock", turn_id="turn-mock-1", provider="mock", model="mock-m",
         prompt_tokens=20, completion_tokens=10, elapsed_ms=200, outcome="failed", error="mock boom",
         aborted=True, ts="2026-12-01T10:00:03"),
    _row(session_id="web-real-1", turn_id="turn-real-ok", provider="opencode", model="deepseek-v4.1-flash",
         prompt_tokens=100, completion_tokens=40, elapsed_ms=900, outcome="completed", ts="2026-12-01T10:00:04"),
    _row(session_id="web-real-2", turn_id="turn-real-err", provider="opencode", model="DeepSeek-V4.1-Flash",
         prompt_tokens=50, completion_tokens=0, elapsed_ms=500, outcome="failed", error="401 expired",
         ts="2026-12-01T10:00:05"),
    _row(session_id="test-stub", turn_id="turn-stub", provider="STUB", model="stub-1",
         prompt_tokens=2, completion_tokens=1, elapsed_ms=60, outcome="empty", ts="2026-12-01T10:00:06"),
]


class TraceQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dm_tq_")
        self._old_file = agent_trace.TRACE_FILE
        self._old_enabled = agent_trace.TRACE_ENABLED
        agent_trace.TRACE_FILE = os.path.join(self.tmp, "traces.jsonl")
        agent_trace.TRACE_ENABLED = True
        for r in ROWS:
            self.assertTrue(agent_trace.record(r))
        # 损坏行必须被跳过，不拖垮筛选
        with open(agent_trace.TRACE_FILE, "a", encoding="utf-8") as f:
            f.write("{broken json\n")

    def tearDown(self):
        agent_trace.TRACE_FILE = self._old_file
        agent_trace.TRACE_ENABLED = self._old_enabled
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_source_classification_counts_and_order(self):
        self.assertEqual(agent_trace.trace_source({"provider": "opencode"}), "real")
        self.assertEqual(agent_trace.trace_source({"provider": " DeepSeek "}), "real")
        self.assertEqual(agent_trace.trace_source({"provider": "stub"}), "test")
        self.assertEqual(agent_trace.trace_source({"provider": "FAKE"}), "test")
        self.assertEqual(agent_trace.trace_source({"provider": "mock"}), "test")
        self.assertEqual(agent_trace.trace_source({"provider": "test"}), "test")
        self.assertEqual(agent_trace.trace_source({"provider": ""}), "unknown")
        self.assertEqual(agent_trace.trace_source({}), "unknown")
        got = agent_trace.query_trace(source="all")
        self.assertEqual(got["source_counts"], {"all": 6, "real": 2, "unknown": 1, "test": 3})
        self.assertEqual(got["total"], 6)
        self.assertEqual(got["total_pages"], 1)
        self.assertEqual([r["turn_id"] for r in got["items"]],
                         ["turn-stub", "turn-real-err", "turn-real-ok", "turn-mock-1", "turn-legacy-1", "turn-fake-1"])
        self.assertEqual([r["source"] for r in got["items"]], ["test", "real", "real", "test", "unknown", "test"])
        s = got["summary"]
        self.assertEqual((s["turns"], s["total_tokens"], s["errors"], s["aborted"]), (6, 238, 2, 1))
        self.assertEqual(s["prompt_tokens"], 182)
        self.assertEqual(s["completion_tokens"], 56)
        self.assertEqual(got["filters"], {"source": "all", "result": "all", "q": ""})
        self.assertEqual(got["page"], 1)
        self.assertEqual(got["page_size"], 50)

    def test_source_filters_scope_both_items_and_summary(self):
        real = agent_trace.query_trace(source="real")
        self.assertEqual([r["turn_id"] for r in real["items"]], ["turn-real-err", "turn-real-ok"])
        self.assertEqual((real["summary"]["turns"], real["summary"]["total_tokens"], real["summary"]["errors"]),
                         (2, 190, 1))
        self.assertEqual(real["source_counts"], {"all": 6, "real": 2, "unknown": 1, "test": 3})
        test = agent_trace.query_trace(source="test")
        self.assertEqual([r["turn_id"] for r in test["items"]], ["turn-stub", "turn-mock-1", "turn-fake-1"])
        self.assertEqual((test["summary"]["turns"], test["summary"]["total_tokens"], test["summary"]["errors"]),
                         (3, 48, 1))
        unk = agent_trace.query_trace(source="unknown")
        self.assertEqual([r["turn_id"] for r in unk["items"]], ["turn-legacy-1"])
        self.assertEqual((unk["summary"]["turns"], unk["summary"]["total_tokens"]), (1, 0))
        self.assertEqual(unk["source_counts"], {"all": 6, "real": 2, "unknown": 1, "test": 3})

    def test_result_groups_and_search(self):
        ok = agent_trace.query_trace(source="all", result="ok")
        self.assertEqual([r["turn_id"] for r in ok["items"]], ["turn-real-ok", "turn-fake-1"])
        self.assertEqual((ok["total"], ok["summary"]["total_tokens"]), (2, 155))
        issue = agent_trace.query_trace(source="all", result="issue")
        self.assertEqual(issue["total"], 4)
        self.assertEqual((issue["summary"]["turns"], issue["summary"]["total_tokens"]), (4, 83))
        self.assertTrue(all(r["outcome"] not in ("completed", "verbatim") for r in issue["items"]))
        combo = agent_trace.query_trace(source="test", result="issue")
        self.assertEqual([r["turn_id"] for r in combo["items"]], ["turn-stub", "turn-mock-1"])
        self.assertEqual(combo["source_counts"]["test"], 3)
        # 大小写不敏感；session / turn / model / provider 均可搜
        for q, expected in (("DEEPSEEK", 2), ("web-real-2", 1), ("turn-real-ERR", 1), ("OPENCODE", 2)):
            got = agent_trace.query_trace(source="real", q=q)
            self.assertEqual(got["total"], expected, q)
            self.assertEqual(got["summary"]["turns"], expected)
            self.assertEqual(got["filters"]["q"], q)
        self.assertEqual(agent_trace.query_trace(q="turn-mock")["total"], 1)
        self.assertEqual(agent_trace.query_trace(q="  sub-  ")["total"], 1)
        self.assertEqual(agent_trace.query_trace(q=".*[bad")["total"], 0)
        long_q = "x" * 120
        capped = agent_trace.query_trace(q=long_q)
        self.assertEqual(len(capped["filters"]["q"]), 80)
        self.assertEqual(capped["items"], [])

    def test_pagination_clamps_and_empty_summary(self):
        p1 = agent_trace.query_trace(source="test", page_size=2)
        self.assertEqual((p1["total"], p1["total_pages"], p1["page"]), (3, 2, 1))
        self.assertEqual([r["turn_id"] for r in p1["items"]], ["turn-stub", "turn-mock-1"])
        p2 = agent_trace.query_trace(source="test", page_size=2, page=2)
        self.assertEqual([r["turn_id"] for r in p2["items"]], ["turn-fake-1"])
        self.assertEqual(p2["items"][0]["source"], "test")
        self.assertEqual(p2["summary"]["turns"], 3, "summary 必须聚合全部筛选结果而非当前页")
        self.assertEqual(p2["summary"]["total_tokens"], 48)
        # 越界页码落到最后一页；负数/非法归 1；页大小钳制 1–100
        self.assertEqual(agent_trace.query_trace(source="test", page_size=2, page=99)["page"], 2)
        self.assertEqual(agent_trace.query_trace(source="test", page_size=2, page=-5)["page"], 1)
        self.assertEqual(agent_trace.query_trace(source="test", page_size=2, page="bad")["page"], 1)
        s0 = agent_trace.query_trace(source="test", page_size=0)
        self.assertEqual((s0["page_size"], len(s0["items"]), s0["total_pages"]), (1, 1, 3))
        s1 = agent_trace.query_trace(source="test", page_size=999)
        self.assertEqual((s1["page_size"], len(s1["items"])), (100, 3))
        self.assertEqual(agent_trace.query_trace(page_size="bad")["page_size"], 50)
        # 空结果：页码固定 1、总页数 0、summary 为完整零值结构
        empty = agent_trace.query_trace(source="real", q="no-such-record")
        self.assertEqual((empty["total"], empty["total_pages"], empty["page"], empty["items"]), (0, 0, 1, []))
        self.assertEqual((empty["summary"]["turns"], empty["summary"]["total_tokens"], empty["summary"]["errors"]), (0, 0, 0))
        self.assertEqual(empty["source_counts"], {"all": 6, "real": 2, "unknown": 1, "test": 3})

    def test_invalid_enums_fallback_and_summary_is_backward_compatible(self):
        fallback = agent_trace.query_trace(source="bogus", result="weird", page=0, page_size=-1)
        self.assertEqual((fallback["filters"]["source"], fallback["filters"]["result"]), ("all", "all"))
        self.assertEqual((fallback["total"], fallback["page"]), (6, 1))
        self.assertEqual(fallback["summary"], agent_trace.summary())
        self.assertEqual(agent_trace.summary()["turns"], 6)
        self.assertEqual(agent_trace.summary()["by_provider"]["mock"]["turns"], 1)
        # recent 的旧语义保持不变（正序、无 source 字段、限制条数）
        self.assertEqual([r["turn_id"] for r in agent_trace.recent(3)], ["turn-real-err", "turn-stub"])
        self.assertNotIn("source", agent_trace.recent(3)[-1])


class TraceApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dm_tqa_")
        self._old_file = agent_trace.TRACE_FILE
        self._old_enabled = agent_trace.TRACE_ENABLED
        agent_trace.TRACE_FILE = os.path.join(self.tmp, "traces.jsonl")
        agent_trace.TRACE_ENABLED = True
        for r in ROWS:
            agent_trace.record(r)
        self.client = TestClient(api.app)

    def tearDown(self):
        agent_trace.TRACE_FILE = self._old_file
        agent_trace.TRACE_ENABLED = self._old_enabled
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_legacy_limit_contract_unchanged(self):
        d = self.client.get("/api/trace?limit=2").json()
        self.assertTrue(d["ok"])
        self.assertEqual([r["turn_id"] for r in d["items"]], ["turn-real-err", "turn-stub"])
        self.assertNotIn("source", d["items"][0])
        self.assertEqual(d["summary"]["turns"], 6)
        self.assertEqual(d["summary"]["total_tokens"], 238)
        self.assertNotIn("total_pages", d)
        self.assertNotIn("source_counts", d)

    def test_query_mode_and_new_parameters_trigger(self):
        d = self.client.get("/api/trace?page=1&page_size=2&source=test&result=all&q=").json()
        self.assertTrue(d["ok"])
        self.assertEqual([r["turn_id"] for r in d["items"]], ["turn-stub", "turn-mock-1"])
        self.assertTrue(all(r["source"] == "test" for r in d["items"]))
        self.assertEqual(d["source_counts"], {"all": 6, "real": 2, "unknown": 1, "test": 3})
        self.assertEqual((d["page"], d["page_size"], d["total"], d["total_pages"]), (1, 2, 3, 2))
        self.assertEqual(d["summary"]["turns"], 3)
        self.assertEqual(d["summary"]["total_tokens"], 48)
        # 只出现 source 也进入新查询模式，忽略旧 limit
        d2 = self.client.get("/api/trace?limit=1&source=real").json()
        self.assertEqual(len(d2["items"]), 2)
        self.assertEqual(d2["total"], 2)
        self.assertEqual(d2["items"][0]["turn_id"], "turn-real-err")
        self.assertEqual(d2["items"][0]["source"], "real")
        # 只出现 q（哪怕空串）同样进入新模式
        d3 = self.client.get("/api/trace?q=").json()
        self.assertEqual((d3["total"], d3["page_size"], len(d3["items"])), (6, 50, 6))
        self.assertEqual(self.client.get("/api/trace?page=2&page_size=2&source=test").json()["total_pages"], 2)

    def test_api_invalid_params_and_empty_query(self):
        d = self.client.get("/api/trace?source=bogus&result=weird&page=-3&page_size=999").json()
        self.assertTrue(d["ok"])
        self.assertEqual((d["filters"]["source"], d["filters"]["result"]), ("all", "all"))
        self.assertEqual((d["page"], d["page_size"], d["total"]), (1, 100, 6))
        e = self.client.get("/api/trace?page=1&source=real&q=no-such").json()
        self.assertEqual((e["items"], e["total"], e["total_pages"], e["summary"]["turns"]), ([], 0, 0, 0))
        self.assertEqual(e["source_counts"]["test"], 3)

    def test_clear_then_query_is_empty(self):
        c = self.client.post("/api/trace/clear").json()
        self.assertTrue(c["ok"])
        d = self.client.get("/api/trace?page=1&page_size=50&source=all").json()
        self.assertEqual((d["total"], d["total_pages"], d["page"], d["items"]), (0, 0, 1, []))
        self.assertEqual(d["source_counts"], {"all": 0, "real": 0, "unknown": 0, "test": 0})
        self.assertEqual(d["summary"]["turns"], 0)


if __name__ == "__main__":
    unittest.main()
