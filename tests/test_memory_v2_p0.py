"""记忆系统 v2 · P0 回归：开关门、宪法注入顺序与上限、保存/哈希审计、
索引重建幂等、路径越界、turn trace 快照。
"""
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import agent as agent_mod
import agent_memory as legacy_memory
import agent_trace
import config
import tools as agent_tools
from agent_runtime.memory import (
    consolidate,
    constitution,
    context_panel,
    episodes,
    errors,
    feedback,
    graph,
    health,
    hooks,
    index,
    injection,
    metrics,
    migrate,
    promote,
    receipts,
    profile,
    store,
    taskbook,
    turns,
)
from agent_trace import Turn


class _LLM:
    provider = "stub"
    model = "stub"

    def count_tokens(self, text):
        return max(1, len(str(text or "")) // 4)

    def chat(self, messages, stream=True, enable_thinking=None, **kw):
        return iter(["Final Answer: 好"])


class _MemBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dm_memv2_")
        self._env = {key: os.environ.get(key)
                     for key in ("DOCMIND_MEMORY_DIR", "DOCMIND_MEMORY_V2")}
        os.environ["DOCMIND_MEMORY_DIR"] = os.path.join(self.tmp, "memory")
        os.environ["DOCMIND_MEMORY_V2"] = "1"
        self._runtime = dict(config._RUNTIME)
        config._RUNTIME.pop("memory_v2", None)
        self._old_mem_db = legacy_memory.DB_PATH
        legacy_memory.DB_PATH = os.path.join(self.tmp, "legacy_memory.sqlite3")

    def tearDown(self):
        # 固化任务是异步的（模块级单 worker）。不排空，它就会在本用例还原环境变量
        # **之后**才落地，写进下一个用例的存储 —— 实测能把 30 红放大到 148 红。
        consolidate.drain()
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        config._RUNTIME.clear()
        config._RUNTIME.update(self._runtime)
        legacy_memory.DB_PATH = self._old_mem_db

    def build(self, question="你好"):
        return agent_mod.Agent(llm=_LLM(), session_id="memv2")._build_messages(question)

    def ledger_events(self):
        path = os.path.join(store.root(), "ledger.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as handle:
            import json
            return [json.loads(line)["event"] for line in handle if line.strip()]


class SemanticFlagTests(_MemBase):
    def test_runtime_flag_enables_embed_path(self):
        config.set_runtime("memory_semantic", True)
        self.assertTrue(index._embed_enabled())


class OutputCapTests(unittest.TestCase):
    def test_qwen_output_budget_is_capped(self):
        self.assertLessEqual(config.output_token_budget("qwen", "qwen-plus", 1_000_000), 32768)


class FlagTests(_MemBase):
    def test_v2_flag_runtime_over_env(self):
        os.environ["DOCMIND_MEMORY_V2"] = "0"
        self.assertFalse(config.get_memory_v2())
        config.set_runtime("memory_v2", True)
        self.assertTrue(config.get_memory_v2())

    def test_off_adds_nothing_and_writes_no_file(self):
        os.environ.pop("DOCMIND_MEMORY_V2", None)
        self.assertEqual(injection.build_injection(), [])
        messages = self.build()
        self.assertNotIn("系统宪法", str(messages[1]["content"]))
        self.assertFalse(os.path.exists(os.path.join(store.root(), "constitution.md")))


class ConstitutionTests(_MemBase):
    def test_first_injection_after_base_prompt(self):
        messages = self.build()
        self.assertTrue(str(messages[1]["content"]).startswith("【常驻守则 v0"))
        # 时间块不再固定在 [2]：它为跨回合前缀缓存挪到了历史之后的受保护尾部
        # （2026-10-31 两边界契约），这里按内容找、并钉住它的新位置。
        time_idx = next(i for i, m in enumerate(messages)
                        if "当前时间" in str(m.get("content") or ""))
        self.assertEqual(time_idx, len(messages) - 2)
        self.assertLessEqual(len(messages[1]["content"]), constitution.INJECT_MAX_CHARS)

    def test_time_block_sits_after_history_inside_its_own_protected_tail(self):
        """时间块在历史之后、当前问题之前，且被 `_head_tail_start` 结构性保护。

        这条守卫的历史：最初时间块在固定头区第 3 条，跨回合前缀从那里分叉（按回合
        命中率仅 12.91%）；第一次裸挪进历史区被 `_fit_budget` 的成对不变量当场拦下。
        现在的契约是**先改裁剪器再挪消息**：可裁区间 = [_head_fixed_end,
        _head_tail_start)，尾部这条 system 与当前问题一样永不可裁。
        """
        agent = agent_mod.Agent(llm=_LLM(), session_id="memv2")
        agent.history = [{"user": "旧问", "assistant": "旧答", "ts": ""}]
        first = agent._build_messages("同一问")
        time_idx = first.index(
            next(m for m in first if "当前时间" in str(m.get("content") or "")))
        self.assertEqual(time_idx, agent._head_tail_start, "时间块必须是尾部保护区的第一条")
        self.assertGreater(time_idx, agent._head_fixed_end, "时间块必须在历史之后")
        self.assertEqual(time_idx, len(first) - 2, "时间块必须紧贴当前问题之前")
        self.assertTrue(all(m.get("role") in ("user", "assistant")
                            for m in first[agent._head_fixed_end:agent._head_tail_start]),
                        "可裁区混进了非历史消息")

    def test_bootstrap_once_then_save_bumps_version(self):
        first = constitution.load(ensure=True)
        second = constitution.load(ensure=True)
        self.assertEqual(first["version"], 0)
        self.assertEqual(second["version"], 0)
        self.assertEqual(self.ledger_events().count("constitution.bootstrap"), 1)
        saved = constitution.save(body="新的正文", base_version=0)
        self.assertEqual(saved["version"], 1)
        self.assertTrue(saved["hash_ok"])
        with self.assertRaises(constitution.VersionConflict):
            constitution.save(body="过期写入", base_version=0)

    def test_hand_edit_is_audited_and_still_injected(self):
        constitution.load(ensure=True)
        target = os.path.join(store.root(), "constitution.md")
        text = store.read_text(target).replace("你是 DocMind", "你是 DocMind（手改）")
        store.atomic_write(target, text)
        doc = constitution.load(ensure=True)
        self.assertFalse(doc["hash_ok"])
        self.assertIn("常驻守则", doc["text"])
        self.assertIn("constitution.hash_mismatch", self.ledger_events())

    def test_injection_is_capped(self):
        constitution.load(ensure=True)
        doc = constitution.save(body="长" * 2000)
        self.assertLessEqual(len(doc["text"]), constitution.INJECT_MAX_CHARS)
        self.assertLessEqual(len(injection.build_injection()[0]["text"]),
                             constitution.INJECT_MAX_CHARS)

    def test_broken_yaml_fails_closed(self):
        constitution.load(ensure=True)
        target = os.path.join(store.root(), "constitution.md")
        store.atomic_write(target, "---\nversion: [坏掉的\n---\n正文\n")
        doc = constitution.load(ensure=True)
        self.assertTrue(doc["error"])
        self.assertEqual(doc["text"], "")
        self.assertEqual(injection.build_injection(), [])
        self.assertIn("constitution.invalid", self.ledger_events())


class StoreTests(_MemBase):
    def test_path_traversal_rejected(self):
        with self.assertRaises(ValueError):
            store.safe_path("..", "escape.md")
        with self.assertRaises(ValueError):
            store.safe_path("/abs/path.md")

    def test_turn_record_carries_injection_only_when_present(self):
        empty = Turn(session_id="s").to_record()
        self.assertNotIn("injection", empty)
        turn = Turn(session_id="s")
        turn.add_injection([{"layer_key": "rule", "chars": 12, "hash": "abc",
                             "version": 3, "text": "宪法正文"}])
        record = turn.to_record()
        self.assertEqual(record["injection"][0]["layer_key"], "rule")
        self.assertEqual(record["injection"][0]["version"], 3)


class _RecordTurn:
    """record_turn 用到的 Turn 结构化字段子集。"""

    def __init__(self):
        self.steps = [
            {"action": "read_file", "ok": True, "arg_chars": 10, "obs_chars": 20, "latency_ms": 5},
            {"action": "run_command", "ok": False, "arg_chars": 8, "obs_chars": 30, "latency_ms": 7},
        ]
        self.failure_count = 1
        self.last_failure = "命令退出码 1：pytest 失败"
        self.last_failure_tool = "run_command"
        self.prompt_tokens = 120
        self.completion_tokens = 30


class _TestVerifiedTurn(_RecordTurn):
    def __init__(self):
        super().__init__()
        self.failure_count = 0
        self.last_failure = None
        self.last_failure_tool = ""
        self.verification_targets = {"a.py": True}
        self.test_command_ok = True
        self.test_command = "python -m pytest -q"
        self.test_command_targets = {"a.py": True}


class EpisodeTests(_MemBase):
    def test_append_and_latest_tail(self):
        for i in range(5):
            episodes.append("prj", "s1", {"goal": f"目标 {i}", "result": {"status": "completed"}})
        rows = episodes.latest("prj", "s1", 2)
        self.assertEqual([row["goal"] for row in rows], ["目标 4", "目标 3"])
        self.assertEqual(len(episodes.latest("prj", "s2", 2)), 0)

    def test_episode_has_no_verbatim_body(self):
        episodes.append("prj", "s1", {"goal": "q", "result": {"summary": "短结论"}})
        row = episodes.latest("prj", "s1", 1)[0]
        self.assertNotIn("trail", row)
        self.assertEqual(row["result"]["summary"], "短结论")


class HooksTests(_MemBase):
    def test_dedupe_and_pin_render(self):
        first = hooks.add("prj", "s1", "user_agreement", "以后都用中文", verified=True)
        second = hooks.add("prj", "s1", "user_agreement", "以后都用中文", verified=True)
        self.assertEqual(first["id"], second["id"])
        hooks.add("prj", "s1", "fact", "入口文件是 main.py", verified=False)
        text = hooks.render("prj", "s1")
        self.assertIn("约定", text)
        self.assertIn("main.py", text)
        self.assertIn("未验证", text)
        self.assertLessEqual(len(injection.build_session_injection("s1", "prj")[0]["text"]), 600)

    def test_cap_keeps_newest(self):
        for i in range(90):
            hooks.add("prj", "s1", "fact", f"事实 {i}")
        rows = hooks.items("prj", "s1")
        self.assertLessEqual(len(rows), hooks.MAX_ITEMS)
        self.assertTrue(any(row["text"] == "事实 89" for row in rows))

    def test_remove(self):
        row = hooks.add("prj", "s1", "fact", "可删除")
        self.assertTrue(hooks.remove("prj", "s1", row["id"]))
        self.assertFalse([r for r in hooks.items("prj", "s1") if r["id"] == row["id"]])


class CrossSessionErrorTests(_MemBase):
    def test_project_rollup_is_visible_in_new_session(self):
        sig = errors.signature("run_command", "exit 1\n pytest failed")
        errors.record("prj", "s1", sig, tool="run_command", cause="exit 1 pytest failed")
        errors.record("prj", "s2", sig, tool="run_command", cause="exit 1 pytest failed")
        self.assertEqual(errors.top_project("prj", 1)[0]["occurrences"], 2)
        block = injection.build_session_injection("s3", "prj")
        self.assertTrue(block)
        self.assertIn("跨会话易错", block[0]["text"])
        self.assertIn("pytest", block[0]["text"])


class ErrorsTests(_MemBase):
    def test_signature_dedupes_and_counts(self):
        sig = errors.signature("run_command", "exit 1\n  pytest failed")
        errors.record("prj", "s1", sig, tool="run_command", cause="exit 1 pytest failed")
        errors.record("prj", "s1", sig, tool="run_command", cause="exit 1 pytest failed")
        rows = errors.top("prj", "s1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["occurrences"], 2)
        self.assertIn("易错", errors.render("prj", "s1"))

    def test_mark_verified(self):
        sig = errors.signature("t", "boom")
        errors.record("prj", "s1", sig, tool="t", cause="boom")
        self.assertTrue(errors.mark_verified("prj", "s1", sig, fix="换用 --basetemp")["verified"])


class ReceiptTests(_MemBase):
    def test_record_get_list(self):
        rid = receipts.record("prj", session="s1", type="verify", result="pass",
                              cmd="self_verify", evidence='{"a.py": true}')
        row = receipts.get("prj", rid)
        self.assertEqual((row["type"], row["result"]), ("verify", "pass"))
        self.assertEqual(receipts.list_receipts("prj")[0]["id"], rid)

    def test_invalid_type_rejected(self):
        with self.assertRaises(ValueError):
            receipts.record("prj", type="made-up", result="pass")


class TurnRecordTests(_MemBase):
    def test_record_turn_writes_episode_hooks_errors_receipts(self):
        journal = {"file_changes": [{"path": "a.py"}],
                   "verification": {"a.py": True}, "verified": True,
                   "last_action": "run_command", "last_obs": "pytest 失败"}
        result = turns.record_turn(
            session_id="s1", project_id="prj",
            question="记住：以后都先跑测试", final_text="完成", status="completed",
            turn=_RecordTurn(), journal=journal, next_step="补测试")
        self.assertTrue(result["episode"].startswith("ep-"))
        self.assertEqual(len(result["receipts"]), 1)
        self.assertEqual(result["errors"], 1)
        row = episodes.latest("prj", "s1", 1)[0]
        self.assertEqual(row["files"], ["a.py"])
        self.assertEqual(row["next"], "补测试")
        self.assertEqual(row["receipts"], result["receipts"])
        self.assertEqual(receipts.get("prj", result["receipts"][0])["result"], "pass")
        kinds = {item["kind"] for item in hooks.items("prj", "s1")}
        self.assertIn("user_agreement", kinds)
        self.assertIn("error", kinds)
        self.assertEqual(errors.top("prj", "s1")[0]["occurrences"], 1)

    def test_flag_off_writes_nothing(self):
        os.environ.pop("DOCMIND_MEMORY_V2", None)
        result = turns.record_turn(
            session_id="s1", project_id="prj", question="记住这个",
            final_text="完成", status="completed", turn=_RecordTurn(), journal={})
        self.assertEqual(result, {})
        self.assertEqual(episodes.latest("prj", "s1", 1), [])
        self.assertEqual(hooks.items("prj", "s1"), [])

    def test_passing_test_command_writes_test_receipt(self):
        result = turns.record_turn(
            session_id="s1", project_id="prj", question="修一下并跑测试",
            final_text="已修复，7 passed", status="completed",
            turn=_TestVerifiedTurn(), journal={"file_changes": [{"path": "a.py"}]},
            next_step="")
        self.assertEqual(len(result["receipts"]), 1)
        receipt = receipts.get("prj", result["receipts"][0])
        self.assertEqual((receipt["type"], receipt["result"]), ("test", "pass"))
        self.assertIn("pytest", receipt["cmd"])

    def test_test_receipt_coexists_with_failed_self_verify(self):
        result = turns.record_turn(
            session_id="s1", project_id="prj", question="修复并跑测试",
            final_text="pytest 通过", status="completed", turn=_TestVerifiedTurn(),
            journal={"file_changes": [{"path": "a.py"}],
                     "verification": {"a.py": False}, "verified": False},
            next_step="")
        rows = [receipts.get("prj", rid) for rid in result["receipts"]]
        kinds = {(row["type"], row["result"]) for row in rows if row}
        self.assertIn(("verify", "fail"), kinds)
        self.assertIn(("test", "pass"), kinds)

    def test_error_hook_uses_failing_tool_and_actionable_tail(self):
        turn = _RecordTurn()
        turn.last_failure = (
            "PytestCacheWarning: could not create cache path 拒绝访问\n"
            "=========================== short test summary info ===========================\n"
            "FAILED tests/test_calc.py::test_compute_empty_raises - DID NOT RAISE\n"
            "2 failed, 3 passed, 2 warnings in 0.67s")
        journal = {"last_action": "grep", "last_obs": "匹配成功", "file_changes": []}
        turns.record_turn(
            session_id="s1", project_id="prj", question="跑测试", final_text="完成",
            status="completed", turn=turn, journal=journal, next_step="")
        rows = [item for item in hooks.items("prj", "s1") if item["kind"] == "error"]
        self.assertEqual(len(rows), 1)
        self.assertIn("run_command 失败", rows[0]["text"])
        self.assertIn("FAILED tests/test_calc.py", rows[0]["text"])
        self.assertNotIn("PytestCacheWarning", rows[0]["text"])
        self.assertEqual(errors.top("prj", "s1")[0]["tool"], "run_command")

    def test_failed_verification_writes_fail_receipt(self):
        journal = {"verification": {"a.py": False}, "verified": False,
                   "last_action": "write_file", "last_obs": "校验失败"}
        result = turns.record_turn(
            session_id="s1", project_id="prj", question="改一下", final_text="完成",
            status="completed", turn=_RecordTurn(), journal=journal, next_step="")
        self.assertEqual(receipts.get("prj", result["receipts"][0])["result"], "fail")

    def test_unverifiable_write_is_uncertain_not_failed(self):
        """`.md` 这类没有校验器的写入：没能校验 ≠ 校验失败。

        实测 30 天 3 条回执全是 `verify/fail/self_verify`，证据都是 docs 文件 ——
        全是「没有对应校验器」被记成了失败。
        """
        journal = {"verification": {"docs/x.md": None}, "verified": False,
                   "last_action": "create_file", "last_obs": "无可执行的校验"}
        result = turns.record_turn(
            session_id="s1", project_id="prj", question="写个文档", final_text="完成",
            status="completed", turn=_RecordTurn(), journal=journal, next_step="")
        self.assertEqual(receipts.get("prj", result["receipts"][0])["result"], "uncertain")

    def test_one_real_failure_outranks_an_unknown(self):
        journal = {"verification": {"docs/x.md": None, "a.py": False}, "verified": False,
                   "last_action": "create_file", "last_obs": "py_compile 失败"}
        result = turns.record_turn(
            session_id="s1", project_id="prj", question="写文档并改代码", final_text="完成",
            status="completed", turn=_RecordTurn(), journal=journal, next_step="")
        self.assertEqual(receipts.get("prj", result["receipts"][0])["result"], "fail")


class SessionInjectionTests(_MemBase):
    def test_l4_block_reaches_prompt_and_trace(self):
        hooks.add("prj", "s1", "user_agreement", "以后都用中文", verified=True)
        episodes.append("prj", "s1", {"goal": "q", "next": "补测试",
                                      "result": {"status": "completed"}})
        agent = agent_mod.Agent(llm=_LLM(), session_id="s1", project_id="prj")
        messages = agent._build_messages("继续")
        text = "\n".join(str(m.get("content") or "") for m in messages)
        self.assertIn("【会话钩子", text)
        self.assertIn("以后都用中文", text)
        self.assertIn("下一步", text)
        self.assertEqual([b["layer_key"] for b in agent._last_injection], ["rule", "hook"])
        turn = Turn(session_id="s1")
        turn.add_injection(agent._last_injection)
        self.assertEqual(turn.to_record()["injection"][1]["layer_key"], "hook")

    def test_l4_absent_when_off(self):
        os.environ.pop("DOCMIND_MEMORY_V2", None)
        hooks.add("prj", "s1", "user_agreement", "以后都用中文", verified=True)
        messages = agent_mod.Agent(
            llm=_LLM(), session_id="s1", project_id="prj")._build_messages("继续")
        self.assertNotIn("【会话钩子", "\n".join(str(m.get("content") or "") for m in messages))


class TaskbookTests(_MemBase):
    def _plan(self, *items):
        return {"title": "长任务", "items": list(items)}

    def test_small_plan_stays_a_plan(self):
        from unittest.mock import patch
        with patch("agent_runtime.plan_state.read",
                   return_value=self._plan({"key": "a", "text": "甲", "done": False})):
            self.assertIsNone(taskbook.sync_from_plan("prj", "root"))
        self.assertFalse(os.path.exists(taskbook.book_path("prj")))

    def test_plan_creates_book_and_mirrors_states(self):
        from unittest.mock import patch
        plan = self._plan({"key": "a", "text": "甲", "done": False},
                          {"key": "b", "text": "乙", "done": False},
                          {"key": "c", "text": "丙", "done": True})
        with patch("agent_runtime.plan_state.read", return_value=plan):
            book = taskbook.sync_from_plan("prj", "root")
        states = {item["key"]: item["state"] for item in book["items"]}
        self.assertEqual(states, {"a": "todo", "b": "todo", "c": "done_pending_merge"})
        self.assertIn("参考", taskbook.summary("prj"))

    def test_done_requires_pass_receipt_and_merge(self):
        taskbook.open_book("prj", "任务", [{"text": "条目一"}])
        key = taskbook.items("prj")[0]["key"]
        with self.assertRaises(ValueError):
            taskbook.complete("prj", key, receipt_ids=())
        rid = receipts.record("prj", type="verify", result="pass")
        item = taskbook.complete("prj", key, receipt_ids=[rid])
        self.assertEqual(item["state"], "done_pending_merge")
        item = taskbook.complete("prj", key, receipt_ids=[rid], merge="abc1234")
        self.assertEqual(item["state"], "done")

    def test_user_override_is_recorded(self):
        taskbook.open_book("prj", "任务", [{"text": "条目一"}])
        key = taskbook.items("prj")[0]["key"]
        item = taskbook.complete("prj", key, user_override=True)
        self.assertEqual(item["state"], "done")
        self.assertTrue(item["user_override"])

    def test_claim_conflict_and_expiry_shape(self):
        taskbook.open_book("prj", "任务", [{"text": "条目一"}])
        key = taskbook.items("prj")[0]["key"]
        self.assertTrue(taskbook.claim("prj", key, "w1")["ok"])
        conflict = taskbook.claim("prj", key, "w2")
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["claimed_by"], "w1")

    def test_fallback_draft_only_after_fifteen_steps(self):
        self.assertIsNone(taskbook.maybe_draft("prj", "问题", "下一步", 14))
        book = taskbook.maybe_draft("prj", "问题", "下一步", 15)
        self.assertEqual(len(book["items"]), 1)
        self.assertEqual(book["items"][0]["state"], "doing")

    def test_injection_and_prompt(self):
        taskbook.open_book("prj", "任务", [{"text": "补测试"}, {"text": "跑验收"}])
        block = injection.build_taskbook_injection("prj")[0]
        self.assertEqual(block["layer_key"], "taskbook")
        self.assertLessEqual(len(block["text"]), 400)
        messages = agent_mod.Agent(
            llm=_LLM(), session_id="s1", project_id="prj")._build_messages("继续")
        text = "\n".join(str(m.get("content") or "") for m in messages)
        self.assertIn("【任务书", text)


class FeedbackTests(_MemBase):
    def test_record_latest_and_task_filter(self):
        feedback.record("prj", session="s1", stars=5, task="tb-1")
        feedback.record("prj", session="s1", stars=2, task="tb-1", note="慢")
        feedback.record("prj", session="s1", stars=4, task="tb-2")
        self.assertEqual(feedback.latest("prj", "s1")["stars"], 4)
        rows = feedback.list_for_task("prj", "tb-1", "s1")
        self.assertEqual([row["stars"] for row in rows], [5, 2])

    def test_stars_must_be_one_to_five(self):
        for bad in (0, 6, "x", None):
            with self.assertRaises(ValueError):
                feedback.record("prj", stars=bad)


class FinalEventTests(_MemBase):
    def test_deliverable_flag_only_when_v2_on(self):
        agent = agent_mod.Agent(llm=_LLM(), session_id="s1", project_id="prj")
        agent._pending_file_changes = [{"path": "a.py"}]
        event = agent._final_event("完成", None)
        self.assertTrue(event["deliverable"])
        self.assertEqual(event["task"], "")
        os.environ.pop("DOCMIND_MEMORY_V2", None)
        plain = agent._final_event("完成", None)
        self.assertNotIn("deliverable", plain)
        self.assertNotIn("task", plain)

    def test_verification_counts_as_deliverable(self):
        agent = agent_mod.Agent(llm=_LLM(), session_id="s1", project_id="prj")
        agent._pending_file_changes = []

        class _T:
            def __init__(self):
                self.verification_targets = {"a.py": True}

        self.assertTrue(agent._final_event("完成", _T())["deliverable"])


class _MemoryLLM:
    provider = "stub"
    model = "stub"

    def __init__(self, output):
        self.output = output
        self.last_usage = {"prompt_tokens": 11, "completion_tokens": 5}

    def clone(self):
        return _MemoryLLM(self.output)

    def chat(self, messages, stream=False, temperature=0.0, **kw):
        return self.output


class PromoteTests(_MemBase):
    TEXT = "合并前先跑完整测试，能显著降低回归率"

    def _candidate(self, text=None, importance=0.8, task="tb-1"):
        rid = receipts.record("prj", type="verify", result="pass")
        candidate = promote.create_candidate(
            "prj", "fact", text or self.TEXT, importance=importance,
            receipt_ids=[rid], task=task)
        return candidate, rid

    def test_requires_adoption_before_promotion(self):
        self._candidate()
        self.assertEqual(promote.sweep("prj")["promoted"], 0)
        self.assertEqual(promote.shared_items(), [])
        feedback.record("prj", session="s1", stars=5, task="tb-1")
        self.assertEqual(promote.sweep("prj")["promoted"], 1)
        shared = promote.shared_items()
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]["scope"], "global")
        self.assertTrue(shared[0]["pinned"])
        block = injection.build_shared_injection()[0]
        self.assertEqual(block["layer_key"], "shared")
        self.assertIn("先跑完整测试", block["text"])

    def test_secret_and_context_rejected(self):
        rid = receipts.record("prj", type="verify", result="pass")
        promote.create_candidate("prj", "fact", "api_key=sk-abcdefghijklmnop 用于鉴权",
                                 importance=0.9, receipt_ids=[rid], task="t1")
        promote.create_candidate("prj", "fact", "本项目的入口在注册表里，先读再改",
                                 importance=0.9, receipt_ids=[rid], task="t1")
        feedback.record("prj", session="s1", stars=5, task="t1")
        self.assertEqual(promote.sweep("prj")["promoted"], 0)
        self.assertEqual(promote.shared_items(), [])

    def test_absolute_path_is_redacted_before_promotion(self):
        rid = receipts.record("prj", type="verify", result="pass")
        promote.create_candidate(
            "prj", "fact", "配置文件在 D:\\work\\proj\\conf.ini，改完要重启验证",
            importance=0.9, receipt_ids=[rid], task="t2")
        feedback.record("prj", session="s1", stars=5, task="t2")
        self.assertEqual(promote.sweep("prj")["promoted"], 1)
        body = promote.shared_items()[0]["body"]
        self.assertIn("<path>", body)
        self.assertNotIn("D:\\work", body)

    def test_low_importance_and_no_receipt_stay_candidates(self):
        promote.create_candidate("prj", "fact", "低价值的一次性观察，先记下来", importance=0.2)
        candidate, _ = self._candidate(importance=0.9)
        self.assertEqual(promote.sweep("prj")["promoted"], 0)
        self.assertEqual(len(promote.candidates("prj")), 2)
        self.assertEqual(candidate["status"], "candidate")

    def test_promotion_is_idempotent(self):
        self._candidate()
        feedback.record("prj", session="s1", stars=5, task="tb-1")
        self.assertEqual(promote.sweep("prj")["promoted"], 1)
        self.assertEqual(promote.sweep("prj")["promoted"], 0)
        self.assertEqual(len(promote.shared_items()), 1)

    def test_project_candidate_indexed(self):
        self._candidate()
        out = index.rebuild(verify=True)
        self.assertEqual((out["items"], out["verified"]), (1, True))


def _consolidate_episode(*, status="completed", actions=1,
                         summary="完成了一次可复用的改动，记录了合并前先跑测试的结论。",
                         receipts_list=(), task=""):
    return {"id": "ep-test", "session": "s1", "task": task,
            "actions": [{"tool": "x"}] * actions,
            "result": {"status": status, "summary": summary, "error": ""},
            "files": [], "errors": [], "next": "", "receipts": list(receipts_list)}


class ConsolidateTests(_MemBase):
    _episode = staticmethod(_consolidate_episode)

    def _out(self, keep=True, text="合并前先跑完整测试能降低回归率", kind="fact",
             importance=0.7, supersedes=None):
        data = {"keep": keep, "kind": kind, "title": "t",
                "text": text, "importance": importance}
        if supersedes is not None:
            data["supersedes"] = list(supersedes)
        return json.dumps(data, ensure_ascii=False)

    def test_keep_true_creates_candidate_and_meters(self):
        result = consolidate_run(self, self._out())
        self.assertTrue(result["kept"])
        self.assertEqual(len(promote.candidates("prj")), 1)
        report = metrics.report()
        self.assertEqual(report["consolidate_calls"], 1)
        self.assertEqual(report["errors"], 0)

    def test_keep_false_and_trivial_are_skipped(self):
        result = consolidate_run(self, self._out(keep=False))
        self.assertFalse(result["kept"])
        self.assertEqual(promote.candidates("prj"), [])
        result = consolidate_run(self, self._out(), episode=self._episode(actions=0, summary="好"))
        self.assertFalse(result["ok"])
        self.assertEqual(metrics.report()["skipped"], 2)

    def test_new_evidence_supersedes_stale_candidate(self):
        old = promote.create_candidate(
            "prj", "fact", "空输入当前会静默返回零，两个测试失败", importance=0.6)
        result = consolidate_run(
            self, self._out(text="compute 对空列表已改为抛 ERR_EMPTY_INPUT，回归全部通过",
                            importance=0.8, supersedes=[old["id"]]))
        self.assertTrue(result["kept"])
        self.assertEqual(result["superseded"], [old["id"]])
        rows = {item["id"]: item for item in promote.candidates("prj")}
        self.assertEqual(rows[old["id"]]["status"], "superseded")
        self.assertEqual(rows[old["id"]]["superseded_by"], result["candidate"])
        new_edges = rows[result["candidate"]]["edges"]
        self.assertTrue(any(edge["type"] == "supersedes" and edge["to"] == old["id"]
                            for edge in new_edges))
        retrievable = {item["id"] for item in promote.retrievable("prj")}
        self.assertNotIn(old["id"], retrievable, "过时候选不得继续出现在可召回列表")
        self.assertIn(result["candidate"], retrievable)

    def test_shared_supersede_waits_for_promotion(self):
        promote.seed_shared("fact", "旧共享结论：空输入返回 0 是正常行为",
                            importance=0.8, confidence=0.85, status="active")
        old = promote.shared_items()[0]
        result = consolidate_run(
            self, self._out(text="新共享结论：空输入必须抛 ERR_EMPTY_INPUT",
                            importance=0.9, supersedes=[old["id"]]))
        self.assertTrue(result["kept"])
        self.assertEqual(result["pending_shared"], [old["id"]])
        candidate = next(item for item in promote.candidates("prj")
                         if item["id"] == result["candidate"])
        self.assertEqual(candidate.get("pending_supersedes"), [old["id"]])
        self.assertEqual(promote.shared_item(old["id"])["status"], "active",
                         "新候选未晋升前，旧共享条目不能提前失效")

    def test_unknown_supersede_id_is_ignored(self):
        result = consolidate_run(
            self, self._out(text="空列表改为抛 ERR_EMPTY_INPUT，测试通过",
                            supersedes=["mem-does-not-exist"]))
        self.assertTrue(result["kept"])
        self.assertEqual(result["superseded"], [])

    def test_unverified_turn_is_not_consolidated(self):
        result = consolidate_run(self, self._out(), episode=self._episode(
            summary="修改尚未完成验证，不能确认任务成功。请检查校验结果后继续修复或补齐验证环境。"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "unverified_turn")
        self.assertEqual(metrics.report()["skipped"], 1)

    def test_pass_receipt_outranks_the_unverified_wording(self):
        """「尚未完成验证」只说明没跑完整套件；pass 回执说明验证确实跑过并通过。"""
        rid = receipts.record("prj", type="verify", result="pass")
        result = consolidate_run(self, self._out(), episode=self._episode(
            summary="改完一处；尚未完成验证，不能确认整套套件都过。",
            receipts_list=[rid]))
        self.assertTrue(result.get("kept"), result)
        candidate = next(item for item in promote.candidates("prj")
                         if item["id"] == result["candidate"])
        self.assertEqual(candidate.get("receipts"), [rid],
                         "带回执的回合被固化后，候选必须继承这条证据")

    def test_failed_receipt_does_not_unlock_an_unverified_turn(self):
        rid = receipts.record("prj", type="verify", result="fail")
        result = consolidate_run(self, self._out(), episode=self._episode(
            summary="修改尚未完成验证，不能确认任务成功。", receipts_list=[rid]))
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "unverified_turn")
        self.assertEqual(promote.candidates("prj"), [])

    def test_receipt_and_rating_promote_in_same_run(self):
        rid = receipts.record("prj", type="verify", result="pass")
        feedback.record("prj", session="s1", stars=5, task="tb-1")
        result = consolidate_run(self, self._out(importance=0.8),
                                 episode=self._episode(receipts_list=[rid], task="tb-1"))
        self.assertEqual(result["promoted"], 1)
        self.assertEqual(len(promote.shared_items()), 1)


def consolidate_run(case, output, episode=None):
    from agent_runtime.memory import consolidate
    return consolidate.run_once("prj", "s1", _MemoryLLM(output),
                                episode or _consolidate_episode())


class MigrateTests(_MemBase):
    def _legacy_db(self):
        path = os.path.join(self.tmp, "legacy.sqlite3")
        connection = sqlite3.connect(path)
        connection.executescript("""
        CREATE TABLE memories (
          scope TEXT, id TEXT, kind TEXT, title TEXT, content TEXT, evidence TEXT,
          source TEXT, repeats INTEGER, updated TEXT, status TEXT, backed INTEGER,
          importance REAL);
        CREATE TABLE checkpoints (
          scope TEXT, id TEXT, session TEXT, question TEXT, status TEXT, reason TEXT,
          events TEXT, answer TEXT, updated TEXT, journal TEXT);
        """)
        rows = [
            ("prj", "f1", "fact", "入口", "入口文件是 main.py，启动前先跑测试", "", "agent", 1,
             "2026-10-01", "active", 0, 0.7),
            ("prj", "d1", "episode", "蒸馏", "模型报告（已蒸馏）：合并前必须跑完整测试，否则回归率高",
             "", "model_report", 1, "2026-10-02", "active", 1, 0.8),
            ("prj", "e1", "episode", "转写", "模型报告（尚需核对验收）：逐字转写内容", "", "model_report",
             1, "2026-10-03", "active", 0, 0.5),
            ("prj", "p1", "preference", "语言", "使用中文沟通", "使用中文沟通", "user_explicit",
             1, "2026-10-04", "active", 0, 0.5),
            ("prj", "r1", "episode", "退休", "模型报告（尚需核对验收）：旧结论", "", "model_report",
             1, "2026-10-05", "retired", 0, 0.5),
        ]
        connection.executemany(
            "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        connection.execute(
            "INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("prj", "c1", "s1", "问题", "completed", "", "[]", "答案", "2026-10-06", "{}"))
        connection.commit()
        connection.close()
        return path

    def test_migration_exports_and_is_idempotent(self):
        db = self._legacy_db()
        with patch.object(migrate, "_migrate_experience", lambda result: None):
            first = migrate.run(db_path=db)
            self.assertEqual(first["archived"], 5)
            self.assertEqual(first["seeded_facts"], 2)
            self.assertEqual(first["preferences"], 1)
            self.assertEqual(first["checkpoints"], 1)
            self.assertEqual(first["retired"], 1)
            self.assertEqual(len(promote.shared_items()), 0, "迁移不得把项目记忆灌进 global")
            project_candidates = [item for item in promote.candidates("prj")
                                  if item.get("status") == "candidate"]
            self.assertEqual(len(project_candidates), 2)
            self.assertFalse(any(item["pinned"] for item in project_candidates))
            archive = os.path.join(store.root(), "archive", "legacy", "episodes.jsonl")
            self.assertTrue(os.path.exists(archive))
            second = migrate.run(db_path=db)
            self.assertTrue(second.get("skipped"))
            forced = migrate.run(db_path=db, force=True)
            self.assertEqual(forced["seeded_facts"], 2)
            project_files = []
            for kind in ("facts", "lessons"):
                directory = os.path.join(store.root(), "projects", "prj", kind)
                if os.path.isdir(directory):
                    project_files.extend(os.listdir(directory))
            self.assertEqual(len(project_files), 2, "重跑不得重复")


class ProfileBackfillTests(_MemBase):
    def _db(self):
        path = os.path.join(self.tmp, "legacy_profile.sqlite3")
        connection = sqlite3.connect(path)
        connection.executescript("""
        CREATE TABLE memories (
          scope TEXT, id TEXT, kind TEXT, title TEXT, content TEXT, evidence TEXT,
          source TEXT, repeats INTEGER, updated TEXT, status TEXT, backed INTEGER,
          importance REAL);
        CREATE TABLE checkpoints (
          scope TEXT, id TEXT, session TEXT, question TEXT, status TEXT, reason TEXT,
          events TEXT, answer TEXT, updated TEXT, journal TEXT);
        CREATE TABLE user_profiles (
          user_id TEXT PRIMARY KEY, display_name TEXT, language TEXT, timezone TEXT,
          location TEXT, preferences TEXT, goals TEXT, notes TEXT, updated TEXT,
          learned TEXT);
        """)
        connection.execute(
            "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("prj", "p1", "preference", "语言", "使用中文沟通", "", "user_explicit",
             1, "2026-10-04", "active", 0, 0.5))
        connection.execute(
            "INSERT INTO user_profiles VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("local-user", "", "", "", "", "{}", "[]", "喜欢简短回答",
             "2026-10-04", "{}"))
        journal = json.dumps({"executed": [
            ["read_file", "path: agent.py"],
            ["create_file", "path: web/src/App.vue"],
            ["run_command", "command: pytest -q"],
        ], "file_changes": []}, ensure_ascii=False)
        connection.execute(
            "INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("prj", "c1", "s1", "请用中文回答，回答简洁点", "completed", "",
             "[]", "好", "2026-10-06", journal))
        connection.commit()
        connection.close()
        return path

    def test_backfill_imports_preference_and_history_without_inference(self):
        db = self._db()
        result = migrate.backfill_profile(db_path=db)
        self.assertTrue(result["ok"])
        self.assertEqual(result["declared"], 2, "notes + language")
        self.assertEqual(result["learned_records"], 1)
        data = profile.load()
        self.assertEqual(data["notes"], "喜欢简短回答")
        self.assertEqual(data["language"], "中文")
        self.assertEqual(data["timezone"], "", "未被旧库声明的字段不得猜测")
        learned = data["learned"]
        styles = {row["value"]: row["count"] for row in learned["answer_style"]}
        self.assertGreaterEqual(styles.get("中文", 0), 1)
        self.assertGreaterEqual(styles.get("简洁", 0), 1)
        focus = {row["value"]: row["count"] for row in learned["focus"]}
        self.assertEqual(focus.get(".py"), 1)
        self.assertEqual(focus.get(".vue"), 1)
        tasks = {row["value"]: row["count"] for row in learned["tasks"]}
        self.assertGreaterEqual(tasks.get("files", 0), 2)
        self.assertGreaterEqual(tasks.get("jobs", 0), 1)
        self.assertTrue(migrate.backfill_profile(db_path=db).get("skipped"))


class SharedInjectionTests(_MemBase):
    def test_pinned_shared_reaches_prompt(self):
        rid = receipts.record("prj", type="verify", result="pass")
        promote.create_candidate("prj", "fact", "合并前先跑完整测试，能显著降低回归率",
                                 importance=0.9, receipt_ids=[rid], task="tb-1")
        feedback.record("prj", session="s1", stars=5, task="tb-1")
        promote.sweep("prj")
        agent = agent_mod.Agent(llm=_LLM(), session_id="s1", project_id="prj")
        messages = agent._build_messages("继续")
        text = "\n".join(str(m.get("content") or "") for m in messages)
        self.assertIn("【共享记忆", text)
        self.assertIn("先跑完整测试", text)
        self.assertEqual([block["layer_key"] for block in agent._last_injection], ["rule", "shared"])


def _pinned_shared(text="合并前先跑完整测试，能显著降低回归率", importance=0.9):
    rid = receipts.record("prj", type="verify", result="pass")
    promote.create_candidate("prj", "fact", text, importance=importance,
                             receipt_ids=[rid], task="tb-1")
    feedback.record("prj", session="s1", stars=5, task="tb-1")
    promote.sweep("prj")


class DedupeSweepTests(_MemBase):
    def test_historical_duplicates_merge(self):
        with patch.object(promote, "find_similar", return_value=(0.0, None)):
            promote.create_candidate("prj", "fact", "合并前先跑完整测试，能降低回归率",
                                     importance=0.6)
            promote.create_candidate("prj", "fact", "合并前先跑完整测试，可降低回归率",
                                     importance=0.9)
        self.assertEqual(len(promote.candidates("prj")), 2)
        result = promote.dedupe_candidates("prj")
        self.assertEqual(result["merged"], 1)
        active = [item for item in promote.candidates("prj")
                  if item.get("status") == "candidate"]
        self.assertEqual(len(active), 1)
        self.assertEqual(int(active[0]["usage"]), 1)


class ProjectScopedIdTests(_MemBase):
    def test_same_text_across_projects_gets_distinct_ids(self):
        text = "同一文案在不同项目必须分开：先复现再修复，减少盲目改动"
        first = promote.create_candidate("prj-a", "fact", text, importance=0.8)
        second = promote.create_candidate("prj-b", "fact", text, importance=0.8)
        self.assertNotEqual(first["id"], second["id"])
        index.rebuild(verify=True)
        self.assertEqual(index.stats()["items"], 2)


class DedupeTests(_MemBase):
    def test_near_duplicate_merges_into_one(self):
        first = promote.create_candidate(
            "prj", "fact", "合并前先跑完整测试，能降低回归率", importance=0.6)
        second = promote.create_candidate(
            "prj", "fact", "合并前先跑完整测试，可降低回归率", importance=0.9)
        self.assertEqual(first["id"], second["id"])
        self.assertTrue(second.get("_merged"))
        rows = promote.candidates("prj")
        self.assertEqual(len(rows), 1)
        self.assertEqual(int(rows[0]["usage"]), 1)
        self.assertEqual(float(rows[0]["importance"]), 0.9)

    def test_different_kind_not_merged(self):
        fact = promote.create_candidate(
            "prj", "fact", "合并前先跑完整测试，能降低回归率", importance=0.6)
        lesson = promote.create_candidate(
            "prj", "lesson", "合并前先跑完整测试，能降低回归率", importance=0.6)
        self.assertNotEqual(fact["id"], lesson["id"])


class SharedMaintenanceTests(_MemBase):
    def _seed(self, text, kind="fact"):
        promote.seed_shared(kind, text, importance=0.8, confidence=0.85, status="active")
        return next(item for item in promote.shared_items(include_inactive=True)
                    if item.get("body") == text)

    def test_supersede_shared_marks_old_and_links_new(self):
        old = self._seed("旧结论：合并前不需要跑测试，直接提交即可")
        new = self._seed("新结论：合并前必须先跑完整测试，再提交")
        result = promote.supersede_shared(old["id"], new["id"], reason="test")
        self.assertEqual(result["status"], "superseded")
        self.assertEqual(result["superseded_by"], new["id"])
        active = {item["id"] for item in promote.shared_items()}
        self.assertNotIn(old["id"], active)
        self.assertIn(new["id"], active)
        archived = promote.shared_item(old["id"])
        self.assertEqual(archived["status"], "superseded")
        self.assertEqual(archived["valid_until"], archived["superseded_at"])
        new_row = promote.shared_item(new["id"])
        self.assertTrue(any(edge["type"] == "supersedes" and edge["to"] == old["id"]
                            for edge in new_row["edges"]))
        self.assertNotIn(old["id"], {item["id"] for item in promote.retrievable("prj")})

    def test_promotion_applies_pending_shared_supersede(self):
        old = self._seed("旧结论：空输入返回 0 是正常行为")
        rid = receipts.record("prj", type="verify", result="pass")
        candidate = promote.create_candidate(
            "prj", "fact", "新结论：空输入必须抛 ERR_EMPTY_INPUT，不能返回 0",
            importance=0.9, receipt_ids=[rid], task="tb-shared",
            pending_supersedes=[old["id"]])
        result = promote.adopt("prj", candidate["id"])
        self.assertTrue(result["promoted"])
        self.assertEqual(result["superseded"], [old["id"]])
        self.assertEqual(promote.shared_item(old["id"])["status"], "superseded")

    def test_shared_dedupe_dry_run_and_apply(self):
        first = self._seed("共享结论：先跑测试再合并，能降低回归率")
        second = self._seed("共享结论：先跑测试再合并，可降低回归率")
        preview = promote.dedupe_shared(apply=False)
        self.assertEqual(preview["duplicates"], 1)
        self.assertEqual(len(promote.shared_items()), 2)
        applied = promote.dedupe_shared(apply=True)
        self.assertEqual(applied["duplicates"], 1)
        self.assertEqual(len(promote.shared_items()), 1)
        rows = {item["id"]: item for item in promote.shared_items(include_inactive=True)}
        self.assertIn(rows[first["id"]]["status"], ("active", "superseded"))
        self.assertIn(rows[second["id"]]["status"], ("active", "superseded"))

    def test_gc_archives_old_superseded_file(self):
        old = promote.create_candidate("prj", "fact", "旧候选：空输入返回 0，稍后再改",
                                       importance=0.6)
        new = promote.create_candidate("prj", "fact", "新候选：空输入已改为抛异常",
                                       importance=0.8)
        promote.supersede("prj", old["id"], new["id"], reason="test")
        result = health.gc("prj", retention_days=0, apply=True)
        self.assertEqual(result["archived"], 1)
        self.assertFalse(os.path.exists(old["path"]))
        archive = store.safe_path("archive", "memory", "project", "facts",
                                  os.path.basename(old["path"]))
        self.assertTrue(os.path.exists(archive))

    def test_health_report_and_maintain_dry_run(self):
        self._seed("共享健康检查：先复现再修复，减少盲目改动")
        promote.create_candidate("prj", "fact", "项目健康检查：先跑测试再合并",
                                 importance=0.7)
        index.rebuild()
        report = health.report("prj")
        self.assertEqual(report["shared"]["active"], 1)
        self.assertEqual(report["project"]["candidate"], 1)
        self.assertTrue(report["warnings"])
        dry = health.maintain("prj", apply=False)
        self.assertFalse(dry["apply"])
        self.assertFalse(dry["candidates"]["apply"])
        self.assertFalse(dry["shared"]["apply"])

    def test_health_names_missing_evidence_as_the_bottleneck(self):
        """没有回执时要说「候选没证据」，不能只报「没晋升」——后者会让人去点采纳。"""
        promote.create_candidate("prj", "fact", "项目候选：先跑测试再合并", importance=0.7)
        report = health.report("prj")
        codes = {w["code"] for w in report["warnings"]}
        self.assertIn("no_receipt", codes)
        self.assertEqual(report["receipts"]["total"], 0)
        self.assertEqual(report["receipts"]["days"], health.RECEIPT_WINDOW_DAYS)

    def test_only_failed_receipts_is_reported_separately(self):
        receipts.record("prj", type="verify", result="fail")
        report = health.report("prj")
        codes = {w["code"] for w in report["warnings"]}
        self.assertIn("no_pass_receipt", codes)
        self.assertNotIn("no_receipt", codes)
        self.assertEqual((report["receipts"]["total"], report["receipts"]["fail"]), (1, 1))

    def test_a_pass_receipt_clears_the_evidence_warning(self):
        receipts.record("prj", type="verify", result="pass")
        report = health.report("prj")
        codes = {w["code"] for w in report["warnings"]}
        self.assertNotIn("no_receipt", codes)
        self.assertNotIn("no_pass_receipt", codes)
        self.assertEqual(report["receipts"]["pass"], 1)

    def test_receipts_outside_the_window_are_ignored(self):
        from datetime import datetime, timedelta, timezone
        rid = receipts.record("prj", type="verify", result="pass")
        path = os.path.join(receipts._dir("prj"), rid + ".json")
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        payload["ts"] = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        report = health.report("prj")
        self.assertEqual(report["receipts"]["total"], 0,
                         "60 天前的回执被算进「近 30 天」了")
        self.assertIn("no_receipt", {w["code"] for w in report["warnings"]})


class EpisodeRetentionTests(_MemBase):
    def test_compact_archives_old_and_keeps_recent(self):
        for n in range(30):
            episodes.append("prj", "s1", {"goal": "目标 %d" % n})
        removed = episodes.compact("prj", "s1", keep=10)
        self.assertEqual(removed, 20)
        latest = episodes.latest("prj", "s1", 10)
        self.assertEqual(len(latest), 10)
        archive = store.safe_path("projects", "prj", "archive", "episodes")
        files = os.listdir(archive)
        self.assertEqual(len(files), 1)
        with open(os.path.join(archive, files[0]), "r", encoding="utf-8") as handle:
            self.assertEqual(len([line for line in handle if line.strip()]), 20)


class LearningLoopTests(_MemBase):
    def test_adopt_creates_review_receipt_and_promotes(self):
        candidate = promote.create_candidate(
            "prj", "fact", "用户采纳的候选：先复现再修复，减少盲目改动", importance=0.8)
        result = promote.adopt("prj", candidate["id"])
        self.assertTrue(result["promoted"])
        shared = promote.shared_items()
        self.assertEqual(len(shared), 1)
        self.assertTrue(shared[0]["pinned"])
        rows = receipts.list_receipts("prj", limit=5)
        self.assertTrue(any(row.get("type") == "review" for row in rows))

    def test_feedback_freezes_and_then_promotes(self):
        promote.create_candidate(
            "prj", "fact", "任务候选：先复现再修复，减少盲目改动",
            importance=0.8, task="tb-x")
        promote.apply_feedback("prj", "tb-x", 2)
        candidate = promote.candidates("prj")[0]
        self.assertTrue(candidate["promotion_frozen"])
        self.assertEqual(promote.sweep("prj")["promoted"], 0)
        out = promote.apply_feedback("prj", "tb-x", 5)
        self.assertEqual(out["promoted"], 1)
        self.assertEqual(len(promote.shared_items()), 1)

    def test_touch_increments_usage(self):
        candidate = promote.create_candidate(
            "prj", "fact", "检索命中的候选：先复现再修复，减少盲目改动", importance=0.8)
        self.assertEqual(promote.touch([candidate["id"]], "prj"), 1)
        self.assertEqual(int(promote.candidates("prj")[0]["usage"]), 1)


class ContextPanelTests(_MemBase):
    def test_next_view_has_all_layers(self):
        view = context_panel.next_view("prj", "s1")
        keys = [layer["key"] for layer in view["layers"]]
        # 2026-11-17：legacy 升一等层（带 active 库存、可失效/删除），契约同步更新。
        self.assertEqual(keys, ["rule", "profile", "rules", "shared", "legacy",
                                "taskbook", "hook", "summary"])
        self.assertTrue(view["layers"][0]["editable"])
        self.assertIn("【常驻守则", view["layers"][0]["text"])
        self.assertEqual(view["layers"][0]["budget"], 600)
        legacy = next(layer for layer in view["layers"] if layer["key"] == "legacy")
        self.assertTrue(legacy["editable"])
        self.assertIsInstance(legacy["items"], list)

    def test_legacy_chars_counts_memory_body_not_injection_preamble(self):
        # 「项目长期记忆 N 字」必须反映真实记忆正文，不能把注入固定前言/JSON胶水
        # 算进去（曾把 20 字记忆报成 296 字，误导用户）。
        import agent_memory
        scope = agent_memory.scope_key("prj")
        content = "用户偏好用中文回答，代码注释也用中文。"
        agent_memory.remember(scope, "fact", "偏好语言", content, source="user")
        view = context_panel.next_view("prj", "s1")
        legacy = next(layer for layer in view["layers"] if layer["key"] == "legacy")
        self.assertEqual(legacy["chars"], len(content))
        self.assertGreater(len(legacy["text"]), legacy["chars"])  # 注入串含前言，比正文长

    def test_shared_and_taskbook_items_are_editable_data(self):
        _pinned_shared()
        taskbook.open_book("prj", "任务", [{"text": "补测试"}])
        view = context_panel.next_view("prj", "s1")
        l2 = next(layer for layer in view["layers"] if layer["key"] == "shared")
        self.assertEqual(len(l2["items"]), 1)
        self.assertIn("先跑完整测试", l2["text"])
        l3 = next(layer for layer in view["layers"] if layer["key"] == "taskbook")
        self.assertEqual(l3["items"][0]["text"], "补测试")

    def test_task_utility_is_attached_only_when_task_is_present(self):
        _pinned_shared()
        useful = context_panel.next_view("prj", "s1", task_text="合并前先跑完整测试")
        shared = next(layer for layer in useful["layers"] if layer["key"] == "shared")
        self.assertEqual(shared["items"][0]["utility"]["status"], "useful_now")
        self.assertTrue(useful["utility"]["task_evaluated"])
        self.assertGreaterEqual(useful["utility"]["summary"]["useful_now"], 1)

        irrelevant = context_panel.next_view("prj", "s1", task_text="修复登录接口 token 刷新")
        shared = next(layer for layer in irrelevant["layers"] if layer["key"] == "shared")
        self.assertEqual(shared["items"][0]["utility"]["status"], "suppress")

        no_task = context_panel.next_view("prj", "s1")
        shared = next(layer for layer in no_task["layers"] if layer["key"] == "shared")
        self.assertNotIn("utility", shared["items"][0])
        self.assertFalse(no_task["utility"]["task_evaluated"])

    def test_last_view_reads_turn_snapshot(self):
        target = os.path.join(self.tmp, "traces.jsonl")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "session_id": "s1", "turn_id": "t1", "ts": "2026-10-31",
                "injection": [{"layer_key": "rule", "chars": 3, "hash": "abc",
                               "version": 1, "text": "宪法快照"}],
            }, ensure_ascii=False) + "\n")
        with patch.object(agent_trace, "TRACE_FILE", target):
            view = context_panel.last_view("s1")
        self.assertEqual(view["mode"], "last")
        self.assertEqual(view["layers"][0]["text"], "宪法快照")
        self.assertFalse(view["layers"][0]["editable"])

    def test_constitution_save_conflict_and_edit_evidence_reset(self):
        first = context_panel.next_view("prj", "s1")["layers"][0]
        saved = context_panel.save_constitution(first["raw"], base_version=0)
        self.assertEqual(saved["version"], 1)
        with self.assertRaises(constitution.VersionConflict):
            context_panel.save_constitution(first["raw"], base_version=0)

        _pinned_shared()
        item = promote.pinned_shared(1)[0]
        edited = context_panel.edit_shared(item["id"], text="用户改过的共享结论，仍可读")
        self.assertEqual(edited["source"], "user_edit")
        self.assertEqual(edited["receipts"], [])
        self.assertEqual(edited["confidence"], 0.5)
        hits = index.search("用户改过", project="prj")
        self.assertTrue(any("用户改过" in row.get("body", "") for row in hits),
                        "编辑后索引必须立即同步")
        with self.assertRaises(ValueError):
            context_panel.edit_shared(item["id"], text="api_key=sk-abcdefghijklmnop")

    def test_hook_and_taskbook_edits(self):
        row = hooks.add("prj", "s1", "fact", "入口在 main.py")
        edited = context_panel.edit_hook("prj", "s1", row["id"], text="入口在 app.py")
        self.assertEqual(edited["text"], "入口在 app.py")
        self.assertTrue(context_panel.delete_hook("prj", "s1", row["id"]))

        taskbook.open_book("prj", "任务", [{"text": "补测试"}])
        key = taskbook.items("prj")[0]["key"]
        self.assertEqual(context_panel.edit_task_item("prj", key, "补单元测试")["text"],
                         "补单元测试")
        with self.assertRaises(ValueError):
            context_panel.complete_task_item("prj", key)
        self.assertEqual(context_panel.complete_task_item("prj", key, override=True)["state"],
                         "done")

    def test_delete_shared(self):
        _pinned_shared()
        item = promote.pinned_shared(1)[0]
        self.assertTrue(context_panel.delete_shared(item["id"]))
        self.assertEqual(promote.shared_items(), [])


class ProfileFileTests(_MemBase):
    def test_bootstrap_save_and_sqlite_merge(self):
        legacy_memory.update_profile("local-user", {"display_name": "小李", "language": "中文"})
        data = profile.load()
        self.assertEqual(data["display_name"], "小李")
        self.assertTrue(os.path.exists(profile.path()))
        self.assertTrue(os.path.exists(profile.learned_path()))
        self.assertIn("小李", profile.context())

        profile.save({"notes": "喜欢简短回答"})
        self.assertEqual(legacy_memory.get_profile().get("notes"), "喜欢简短回答")
        legacy_memory.update_profile("local-user", {"location": "广州"})
        self.assertEqual(profile.load()["location"], "广州")

        view = context_panel.next_view("prj", "s1")
        l1 = next(layer for layer in view["layers"] if layer["key"] == "profile")
        self.assertEqual(l1["profile"]["display_name"], "小李")
        self.assertIn("小李", l1["text"])


class GraphRetrievalTests(_MemBase):
    def _shared(self, text, *, task):
        rid = receipts.record("prj", type="verify", result="pass")
        promote.create_candidate("prj", "fact", text, importance=0.6,
                                 receipt_ids=[rid], task=task)
        feedback.record("prj", session="s1", stars=5, task=task)
        promote.sweep("prj")
        return next(item for item in promote.shared_items() if item["body"] == text)

    def test_pagerank_propagates_along_chain(self):
        scores = graph.personalized_pagerank(
            [("a", "b"), ("b", "c")], {"a": 1.0})
        self.assertGreater(scores["b"], 0)
        self.assertGreater(scores["c"], 0)
        self.assertGreater(scores["a"], scores["c"])

    def test_ppr_surfaces_two_hop_neighbor(self):
        a = self._shared("起点：先写测试再合并，降低回归", task="ga")
        b = self._shared("中间节点：核对日志后再改动", task="gb")
        c = self._shared("两跳结论：合并前保持验收回执", task="gc")
        promote.link(a["id"], b["id"], "refines")
        promote.link(b["id"], c["id"], "refines")
        index.rebuild(verify=True)
        rows = index.search("起点", limit=6, project="prj")
        ids = [row["id"] for row in rows]
        self.assertIn(c["id"], ids, "PPR 应把两跳关联条目带进结果")
        hit = next(row for row in rows if row["id"] == c["id"])
        self.assertGreater(hit.get("_graph", 0), 0)


class SearchEdgeTests(_MemBase):
    def _shared(self, text, *, importance=0.6, task="t"):
        rid = receipts.record("prj", type="verify", result="pass")
        promote.create_candidate("prj", "fact", text, importance=importance,
                                 receipt_ids=[rid], task=task)
        feedback.record("prj", session="s1", stars=5, task=task)
        promote.sweep("prj")
        return next(item for item in promote.shared_items() if item["body"] == text)

    def test_keyword_search_expands_one_hop(self):
        a = self._shared("回归失败时先看日志，再决定是否重跑", task="ta")
        b = self._shared("退出码非零先核对命令参数", task="tb")
        promote.link(a["id"], b["id"], "refines")
        index.rebuild(verify=True)
        rows = index.search("回归", limit=5)
        ids = [row["id"] for row in rows]
        self.assertIn(a["id"], ids)
        self.assertIn(b["id"], ids)
        related = next(row for row in rows if row["id"] == b["id"])
        self.assertEqual(related.get("related_to"), a["id"])

    def test_retrievable_list_and_promotion_reasons(self):
        a = self._shared("共享但未 pin 的结论：先复现再修复", task="ta")
        pending = promote.create_candidate("prj", "fact", "项目候选：还没过晋升门",
                                           importance=0.6)
        rows = promote.retrievable("prj", 30)
        self.assertTrue(any(row["id"] == a["id"] and row["scope"] == "global" for row in rows))
        self.assertTrue(any(row["id"] == pending["id"] and row["scope"] == "project" for row in rows))
        view = context_panel.next_view("prj", "s1")
        l2 = next(layer for layer in view["layers"] if layer["key"] == "shared")
        self.assertTrue(any(item["id"] == a["id"] for item in l2["retrievable_items"]))
        result = promote.promote("prj", pending["id"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["reasons"])

    def test_search_is_project_scoped(self):
        mine = self._shared("共享条目：先复现再修复，能减少盲目改动", task="ta")
        other = promote.create_candidate("prj-other", "fact",
                                         "别的项目候选：先复现再修复的私有结论",
                                         importance=0.8)
        index.rebuild(verify=True)
        rows = index.search("复现", project="prj")
        self.assertTrue(any(row["id"] == mine["id"] for row in rows))
        self.assertFalse(any(row["id"] == other["id"] for row in rows))
        rows_other = index.search("复现", project="prj-other")
        self.assertTrue(any(row["id"] == other["id"] for row in rows_other))

    def test_semantic_relevance_breaks_keyword_tie(self):
        a = self._shared("记录 甲 结论：先复现再修复", task="ta")
        self._shared("记录 乙 结论：核对日志后再改动", task="tb")

        def fake_embed(text):
            if "甲" in text:
                return [1.0, 0.0]
            if "乙" in text:
                return [0.0, 1.0]
            return [1.0, 0.0]

        config.set_runtime("memory_embed", True)
        with patch.object(index, "_embed_one", side_effect=fake_embed):
            index.rebuild(verify=True)
            rows = index.search("记录", limit=5, project="prj")
        self.assertEqual(rows[0]["id"], a["id"], "关键词打平时语义更近的条目应排第一")
        self.assertGreater(rows[0].get("_semantic", 0), 0)

    def test_memory_search_merges_v2(self):
        a = self._shared("共享检索命中：先复现再修复", task="ta")
        index.rebuild()
        out = json.loads(agent_tools.memory_search("复现"))
        self.assertTrue(any(item.get("source") == "memory_v2" and item.get("id") == a["id"]
                            for item in out["items"]))

    def test_promotion_preserves_edges(self):
        a = self._shared("关联目标条目：先写测试再合并，能降低回归", task="ta")
        rid = receipts.record("prj", type="verify", result="pass")
        promote.create_candidate("prj", "fact", "被关联的新结论：测试先行", importance=0.8,
                                 receipt_ids=[rid], task="tb",
                                 edges=[{"type": "refines", "to": a["id"]}])
        feedback.record("prj", session="s1", stars=5, task="tb")
        promote.sweep("prj")
        fresh = next(item for item in promote.shared_items()
                     if item["body"].startswith("被关联"))
        self.assertTrue(any(edge.get("to") == a["id"] and edge.get("type") == "refines"
                            for edge in fresh["edges"]))


class IndexTests(_MemBase):
    def _write_fact(self, name="m1.md", body="正文一"):
        directory = os.path.join(store.root(), "shared", "facts")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, name)
        store.atomic_write(path, (
            "---\nid: mem-1\nkind: fact\nscope: global\ntitle: 标题一\n"
            "confidence: 0.7\nedges:\n- type: refines\n  to: mem-0\n---\n" + body))
        return path

    def test_rebuild_is_idempotent_and_survives_index_loss(self):
        self._write_fact()
        first = index.rebuild(verify=True)
        self.assertEqual((first["items"], first["inserted"], first["verified"]), (1, 1, True))
        second = index.rebuild(verify=True)
        self.assertEqual((second["inserted"], second["updated"], second["unchanged"]),
                         (0, 0, 1))
        os.unlink(index.path())
        third = index.rebuild(verify=True)
        self.assertEqual((third["items"], third["verified"]), (1, True))
        self.assertEqual(index.stats()["edges"], 1)

    def test_edit_and_remove_are_picked_up(self):
        path = self._write_fact()
        index.rebuild()
        store.atomic_write(path, store.read_text(path).replace("正文一", "正文二"))
        edited = index.rebuild()
        self.assertEqual(edited["updated"], 1)
        os.unlink(path)
        removed = index.rebuild()
        self.assertEqual((removed["removed"], removed["items"]), (1, 0))


class ConsolidateDrainTests(_MemBase):
    """固化任务是异步的，测试必须能把它排干再还原环境。

    不排干的后果是实测出来的：临时目录里的回合，任务会在 tearDown 把
    `DOCMIND_MEMORY_DIR` 还原**之后**才落地，于是写进下一个用例的存储 ——
    完整 discover 里 30 红被放大到 148 红，而两两配对跑全绿。
    """

    def test_drain_reports_clean_and_clears_inflight(self):
        self.assertTrue(consolidate.drain())
        self.assertEqual(consolidate.inflight(), [])
        self.assertTrue(consolidate.schedule("prj-drain", "s-drain", _LLM(),
                                             {"summary": "需要固化的回合"}))
        self.assertTrue(consolidate.drain(timeout=180))
        self.assertEqual(consolidate.inflight(), [],
                         "排空之后还有任务在飞，它会漂到下一个用例")

    def test_drain_survives_a_failing_job(self):
        """worker 里的任务抛异常，也不许把排空方拖崩或留下心跳任务。"""
        def _boom(*_a, **_kw):
            raise RuntimeError("固化炸了")

        with patch.object(consolidate, "run_once", side_effect=_boom):
            self.assertTrue(consolidate.schedule("prj-drain", "s-boom", _LLM()))
            self.assertTrue(consolidate.drain(timeout=180))
        self.assertEqual(consolidate.inflight(), [])


class NextStepProducerTests(_MemBase):
    """「下一步」通道在普通回合里必须有生产者，且只认证据、不编造。

    原先唯一的生产者是 Plan 模式的 plan_state：普通回合没有计划文件，实测 77 个
    episode 里 0 条带 next，会话钩子（旧编号 L4，已废弃）的这一支等于没接线。
    """

    def _turn(self, targets=None, tested=None, ok=False):
        turn = Turn(session_id="s1", provider="p", model="m", question="改一下 a.py")
        turn.verification_targets = dict(targets or {})
        turn.test_command_targets = dict(tested if tested is not None else (targets or {}))
        turn.test_command_ok = ok
        return turn

    def _record(self, turn, journal=None, **kw):
        return turns.record_turn(session_id="s1", project_id="prj", question="改一下 a.py",
                                 final_text="改完了", turn=turn, journal=journal or {}, **kw)

    def test_unverified_changes_produce_a_next_step(self):
        result = self._record(self._turn({"a.py": 1}))
        self.assertTrue(result["record"]["next"].startswith("验证改动：a.py"),
                        result["record"]["next"])
        latest = episodes.latest("prj", "s1", 1)
        self.assertEqual(latest[0]["next"], result["record"]["next"])
        block = injection.build_session_injection("s1", "prj")
        self.assertTrue(block, "有 next 就必须进会话钩子注入")
        self.assertIn("[下一步]", block[0]["text"])

    def test_verified_turn_produces_no_next(self):
        """反向守卫：测试通过且覆盖的就是这批改动 → 没有待办，不许编一个下一步。"""
        result = self._record(self._turn({"a.py": 1}, ok=True))
        self.assertEqual(result["record"]["next"], "")

    def test_no_file_changes_produces_no_next(self):
        """反向守卫：纯问答回合没有验证缺口，next 必须留空。"""
        self.assertEqual(self._record(self._turn()).get("record", {}).get("next", ""), "")

    def test_journal_verified_suppresses_next(self):
        result = self._record(self._turn({"a.py": 1}),
                              journal={"verified": True, "verification": {"tests": True}})
        self.assertEqual(result["record"]["next"], "")

    def test_stale_test_snapshot_still_counts_as_unverified(self):
        """测试跑过但之后又改了文件（快照不一致）→ 仍是未验证，next 要回来。"""
        turn = self._turn({"a.py": 1, "b.py": 1}, tested={"a.py": 1}, ok=True)
        result = self._record(turn)
        self.assertTrue(result["record"]["next"].startswith("验证改动："))

    def test_plan_and_explicit_next_step_still_win(self):
        """接线顺序守卫：Plan 计划与调用方显式给的 next 优先于证据型推导。"""
        with patch.object(turns, "_plan_next_step", return_value="计划里的下一件"):
            self.assertEqual(self._record(self._turn({"a.py": 1}))["record"]["next"],
                             "计划里的下一件")
        self.assertEqual(self._record(self._turn({"a.py": 1}), next_step="用户指定的")
                         ["record"]["next"], "用户指定的")


class MetricsProjectScopeTests(_MemBase):
    """健康面板按项目看，固化错误警告不许被别的项目（尤其是评测流量）污染。"""

    def test_error_in_another_project_does_not_warn_here(self):
        metrics.record("consolidate.error", project="prj-eval", error="402 insufficient balance")
        metrics.record("consolidate", project="prj-real", latency_ms=10, tokens_in=5)
        self.assertEqual(metrics.report()["errors"], 1, "全局成本口径必须保持不变")
        self.assertEqual(metrics.report(project="prj-eval")["errors"], 1)
        self.assertEqual(metrics.report(project="prj-real")["errors"], 0)
        codes = {w["code"] for w in health.report("prj-real")["warnings"]}
        self.assertNotIn("consolidation_errors", codes,
                         "评测项目的 402 不该挂在真实项目的体检上")
        self.assertIn("consolidation_errors",
                      {w["code"] for w in health.report("prj-eval")["warnings"]})

    def test_scoped_stats_only_count_own_calls(self):
        metrics.record("consolidate", project="prj-a", latency_ms=10, tokens_in=5)
        metrics.record("consolidate", project="prj-b", latency_ms=20, tokens_in=7)
        scoped = metrics.report(project="prj-a")
        self.assertEqual(scoped["consolidate_calls"], 1)
        self.assertEqual(scoped["tokens_in"], 5)
        self.assertEqual(metrics.report()["consolidate_calls"], 2)


class FunnelTests(_MemBase):
    """学习环七级漏斗：每级都是上一级的子集，第一个归零处就是断点。

    加它的理由：此前只能报"真实项目 0 回执 / 46 条候选全来自评测"这种端点数，
    说不清断在哪一级，于是"量没起来"既没法归因、也没法判断有没有变好。
    """

    def _turn(self, test_command="", ok=False, targets=None):
        turn = Turn(session_id="s1", provider="p", model="m", question="q")
        turn.test_command = test_command
        turn.test_command_ok = ok
        turn.verification_targets = dict(targets or {})
        turn.test_command_targets = dict(targets or {}) if ok else {}
        return turn

    def _record(self, turn, files=()):
        journal = {"file_changes": [{"path": name} for name in files]}
        return turns.record_turn(session_id="s1", project_id="prj", question="q",
                                 final_text="答完了", turn=turn, journal=journal)

    def _counts(self):
        return health.funnel("prj")["counts"]

    def test_empty_project_says_no_real_turns(self):
        report = health.funnel("prj")
        self.assertEqual(report["counts"]["turns"], 0)
        self.assertEqual(report["stalled_at"], "还没有真实回合")

    def test_stalled_at_walks_forward_stage_by_stage(self):
        """逐级喂流量，断点必须**逐级往后挪** —— 这才叫漏斗，不是七个孤立计数。

        同单位段内才是「子集」关系，措辞用「断在」；跨单位处（回合→条目、条目→会话）
        没有包含关系，措辞必须是「交接处停在」，否则会谎报量纲。
        """
        self._record(self._turn())
        self.assertEqual(self._counts()["turns"], 1)
        self.assertEqual(health.funnel("prj")["stalled_at"],
                         "断在「真实回合 → 改了文件」（单位：回合）")

        self._record(self._turn(), files=("a.py",))
        self.assertEqual(self._counts()["with_changes"], 1)
        self.assertEqual(health.funnel("prj")["stalled_at"],
                         "断在「改了文件 → 跑过测试」（单位：回合）")

        self._record(self._turn(test_command="pytest -q"), files=("b.py",))
        self.assertEqual(self._counts()["test_run"], 1)
        self.assertEqual(self._counts()["with_receipt"], 0,
                         "跑了但没过：不算回执")
        self.assertEqual(health.funnel("prj")["stalled_at"],
                         "断在「跑过测试 → 拿到回执」（单位：回合）")

        self._record(self._turn(test_command="pytest -q", ok=True, targets={"b.py": 1}),
                     files=("b.py",))
        self.assertEqual(self._counts()["with_receipt"], 1)
        stalled = health.funnel("prj")["stalled_at"]
        self.assertIn("交接处停在", stalled)
        self.assertIn("拿到回执（回合）→ 被采纳（条目）", stalled)
        self.assertNotIn("断在", stalled, "跨单位处不许说成「断在」—— 两级不是同一个量纲")

        candidate = promote.create_candidate(
            "prj", "fact", "漏斗候选：先复现再修复，减少盲目改动", importance=0.8)
        promote.adopt("prj", candidate["id"])
        counts = self._counts()
        self.assertEqual(counts["adopted"], 1)
        self.assertEqual(counts["promoted"], 1)
        stalled = health.funnel("prj")["stalled_at"]
        self.assertIn("交接处停在", stalled)
        self.assertIn("晋升共享（条目）→ 共享层回注（会话）", stalled)

        metrics.record("memory.inject", project="prj", session="s1", layer="shared", chars=120)
        self.assertEqual(self._counts()["injected"], 1)
        self.assertEqual(health.funnel("prj")["stalled_at"], "",
                         "七级都通了就不该再报断点")

    def test_every_stage_declares_its_unit_and_scope(self):
        """口径必须写进结构里，不能只写在注释里等人读。"""
        stages = {s["key"]: s for s in health.funnel("prj")["stages"]}
        self.assertEqual(stages["turns"]["unit"], "turn")
        self.assertEqual(stages["with_receipt"]["unit"], "turn")
        self.assertEqual(stages["adopted"]["unit"], "item")
        self.assertEqual(stages["promoted"]["unit"], "item")
        self.assertEqual(stages["injected"]["unit"], "session")
        self.assertEqual(stages["injected"]["scope"], "project|global")
        self.assertNotEqual(stages["promoted"]["scope"], stages["injected"]["scope"])

    def test_injected_counts_sessions_not_events(self):
        """旧版直接把 `memory.inject` 的事件数当第七级 —— 一个回合刷 5 次就变 5。"""
        for n in range(3):
            metrics.record("memory.inject", project="prj", session="s%d" % (n % 2),
                           layer="shared", chars=50 + n)
        report = health.funnel("prj")
        self.assertEqual(report["counts"]["injected"], 2, "同一会话的多次注入被数成了两级")
        self.assertEqual(report["inject_events"], 3, "事件数要另存一份，别和会话数混")

    def test_item_stages_honour_the_same_time_window(self):
        """采纳/晋升是条目存量，旧版完全不卡窗口：30 天前晋升的也算进「最近 30 天」。"""
        candidate = promote.create_candidate(
            "prj", "fact", "窗口守卫：这条要在窗口外，不该被最近 30 天计入", importance=0.8)
        promote.adopt("prj", candidate["id"])
        self.assertEqual(self._counts()["promoted"], 1, "先确认窗口内算得到")
        item = next(row for row in promote.candidates("prj") if row.get("id") == candidate["id"])
        stale = dict(item)
        stale["updated"] = "2020-01-01T00:00:00+00:00"
        promote._write(item["path"], stale, item.get("body") or "")
        report = health.funnel("prj", days=30)
        self.assertEqual(report["counts"]["promoted"], 0, "窗口没生效：存量被当成了流量")
        self.assertEqual(report["stages"][5]["stock"], 1, "存量要另外报出来，不能悄悄消失")

    def test_unmeasurable_stage_is_never_called_a_breakpoint(self):
        """整级都没有判据字段时，那是量具不可判，不许读成「断在这里」。"""
        episodes.append("prj", "legacy", {"goal": "旧回合", "files": ["a.py"],
                                          "receipts": [], "result": {"status": "done"}})
        report = health.funnel("prj")
        self.assertEqual(report["unmeasurable"], ["test_run"])
        self.assertNotIn("跑过测试", report["stalled_at"])
        self.assertTrue([s for s in report["skipped_breakpoints"] if "跑过测试" in s["at"]])
        self.assertEqual(report["missing_field"]["test_run"], 1)
        self.assertEqual(report["missing_field"]["with_changes"], 0,
                         "files 键在、值为空 = 真没改文件，不是缺字段")

    def test_empty_files_with_receipt_is_a_real_shape_not_a_missing_field(self):
        """真实项目现在的形状：21 回合全都带 files/test_run 键，回执 3 条而改文件 0 条。

        这只说明「跑验证没改文件」，**不能**解释成缺字段 —— 上一轮我就是把它错归因成
        「早期回合缺字段」，这条守卫钉住那个错误结论。
        """
        for n in range(3):
            turns.record_turn(session_id="s%d" % n, project_id="prj", question="q",
                              final_text="答完", turn=self._turn(test_command="pytest -q", ok=True,
                                                                 targets={"x.py": 1}),
                              journal={"file_changes": []})
        report = health.funnel("prj")
        counts = report["counts"]
        self.assertEqual((counts["turns"], counts["with_changes"], counts["with_receipt"]),
                         (3, 0, 3))
        self.assertEqual(sum(report["missing_field"].values()), 0, "字段都在，不许报缺")
        self.assertEqual(report["stalled_at"], "断在「真实回合 → 改了文件」（单位：回合）",
                         "这就是真断点：回合有，改文件没有")
        kinds = {item["kind"] for item in report["inversions"]}
        self.assertIn("legitimate", kinds, "回执>改文件 该被判成合法形状，不是量具毛病")
        self.assertNotIn("missing_field", kinds)

    def test_metrics_rows_use_real_time_window_not_file_count(self):
        """`report(days=N)` 取的是「最后 N 个日文件」，中间空几天就会把窗口悄悄拉长。"""
        from agent_runtime.memory import store as mstore
        import json as _json
        target = mstore.safe_path("metrics", "2020-01-01.jsonl")
        mstore.ensure_dir(os.path.dirname(target))
        row = {"ts": "2020-01-01T00:00:00+00:00", "event": "memory.inject",
               "project": "prj", "session": "old", "layer": "shared", "chars": 10}
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(_json.dumps(row, ensure_ascii=False) + "\n")
        metrics.record("memory.inject", project="prj", session="now", layer="shared", chars=20)
        self.assertEqual(len(metrics.rows(days=30, project="prj", event="memory.inject")), 1,
                         "过期文件里的行被当成最近 30 天")
        self.assertEqual(health.funnel("prj")["counts"]["injected"], 1)

    def test_test_run_flag_is_persisted_on_the_episode(self):
        """`test_run` 必须落在 episode 上：actions 里只有工具名和 ok，认不出跑的是不是测试。"""
        result = self._record(self._turn(test_command="npm run test"), files=("c.py",))
        self.assertTrue(result["record"]["test_run"])
        result = self._record(self._turn(), files=("d.py",))
        self.assertFalse(result["record"]["test_run"])
        self.assertEqual(episodes.latest("prj", "s1", 1)[0].get("test_run"), False)

    def test_eval_traffic_does_not_fill_the_real_project_funnel(self):
        """隔离守卫：评测 scope 的回合不许进真实项目的漏斗。"""
        self._record(self._turn(), files=("a.py",))
        turns.record_turn(session_id="golden-1", project_id="eval-golden", question="q",
                          final_text="a", turn=self._turn(test_command="pytest -q", ok=True,
                                                          targets={"x.py": 1}),
                          journal={"file_changes": [{"path": "x.py"}]})
        counts = self._counts()
        self.assertEqual(counts["turns"], 1, "评测回合漏进真实项目漏斗了")
        self.assertEqual(counts["with_receipt"], 0)
        eval_counts = health.funnel("eval-golden")["counts"]
        self.assertEqual(eval_counts["turns"], 1)
        self.assertEqual(eval_counts["with_receipt"], 1)

    def test_legacy_episodes_are_reported_as_inversions_not_a_fake_breakpoint(self):
        """后加的字段（`test_run`）在历史回合里根本不存在 → 漏斗会倒挂。

        实测探针项目就是「真实回合 10 → 改了文件 0 → 跑过测试 0 → 拿到回执 4」。
        不报倒挂的话，`stalled_at` 会把缺字段的旧数据说成"断在 真实回合→改了文件"，
        那是纯误导；这条守卫钉住必须带提示。
        """
        episodes.append("prj", "legacy", {"goal": "旧回合", "receipts": ["rc-1"],
                                          "files": [], "result": {"status": "completed"}})
        report = health.funnel("prj")
        self.assertEqual(report["counts"]["turns"], 1)
        self.assertEqual(report["counts"]["with_receipt"], 1)
        self.assertEqual(report["counts"]["with_changes"], 0)
        self.assertTrue(report["inversions"], "后级多于前级没被检测出来")
        self.assertTrue(report["caveats"], "口径提示丢了")
        self.assertIn("判据字段缺失", report["caveats"][0])
        self.assertEqual(report["stalled_at"], "断在「真实回合 → 改了文件」（单位：回合）",
                         "断点措辞里不许混进口径说明，两者分开字段")

    def test_report_carries_the_funnel_and_metrics_tally_events(self):
        metrics.record("memory.inject", project="prj", chars=10)
        tally = metrics.report(project="prj")["by_event"]
        self.assertEqual(tally.get("memory.inject"), 1)
        self.assertIn("funnel", health.report("prj"))


if __name__ == "__main__":
    unittest.main()
