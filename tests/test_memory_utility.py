import json
import unittest
from datetime import UTC, datetime, timedelta

from agent_runtime.memory_utility import (
    assess_rules,
    assess_with_judge,
    calibrate_judge,
    judge_item,
)


class _LLM:
    def __init__(self, payload):
        self.payload = payload

    def chat(self, _messages, **_kwargs):
        return json.dumps(self.payload, ensure_ascii=False) if isinstance(self.payload, dict) else self.payload


class MemoryUtilityRuleTests(unittest.TestCase):
    def test_relevant_item_is_useful_now(self):
        got = assess_rules({
            "id": "m1", "title": "登录接口修复",
            "body": "登录接口使用 token 刷新，修复时检查 auth middleware",
            "scope": "project", "project_id": "p1", "confidence": 0.9,
        }, "修复登录接口 token 刷新问题", project_id="p1")
        self.assertEqual(got["status"], "useful_now")
        self.assertGreaterEqual(got["score"], 0.45)

    def test_irrelevant_item_is_suppressed(self):
        got = assess_rules({"id": "m1", "body": "咖啡店菜单和拿铁配方"},
                           "修复登录接口 token 刷新问题", project_id="p1")
        self.assertEqual(got["status"], "suppress")

    def test_project_mismatch_is_hard_suppressed(self):
        got = assess_rules({"id": "m1", "body": "登录接口修复",
                            "scope": "project", "project_id": "p2"},
                           "修复登录接口", project_id="p1")
        self.assertEqual(got["status"], "suppress")
        self.assertEqual(got["reasons"][0]["code"], "project_mismatch")

    def test_stale_item_needs_validation(self):
        old = (datetime.now(UTC) - timedelta(days=120)).isoformat()
        got = assess_rules({"id": "m1", "body": "登录接口修复", "updated": old},
                           "修复登录接口", project_id="p1")
        self.assertEqual(got["status"], "needs_validation")
        self.assertTrue(any(row["code"] == "stale" for row in got["reasons"]))

    def test_missing_task_is_unknown(self):
        got = assess_rules({"id": "m1", "body": "登录接口修复"}, "")
        self.assertEqual(got["status"], "unknown")
        self.assertIsNone(got["score"])

    def test_secret_content_is_suppressed(self):
        got = assess_rules({"id": "m1", "body": "API_KEY=sk-1234567890abcdef1234567890abcdef"},
                           "检查登录接口", project_id="p1")
        self.assertEqual(got["status"], "suppress")
        self.assertEqual(got["reasons"][0]["code"], "sensitive_content")


class MemoryUtilityJudgeTests(unittest.TestCase):
    def test_judge_contract_is_validated(self):
        item = {"id": "m1", "body": "登录接口修复"}
        good = judge_item(_LLM({"status": "useful_now", "score": 0.8,
                                "reason": "与当前任务直接相关", "evidence": ["登录接口"]}),
                          item, "修复登录接口")
        self.assertEqual(good["status"], "passed")
        bad = judge_item(_LLM({"status": "useful_now", "score": True}), item, "修复登录接口")
        self.assertEqual(bad["status"], "error")

    def test_calibration_requires_coverage_and_agreement(self):
        item = {"id": "m1", "body": "登录接口修复"}
        examples = [{"task": "修复登录接口", "item": item, "expected": "useful_now"}
                    for _ in range(5)]
        good = calibrate_judge(_LLM({"status": "useful_now", "score": 0.9,
                                     "reason": "相关", "evidence": []}), examples)
        self.assertTrue(good["approved"])
        bad = calibrate_judge(_LLM({"status": "suppress", "score": 0.1,
                                    "reason": "无关", "evidence": []}), examples)
        self.assertFalse(bad["approved"])

    def test_uncalibrated_judge_cannot_override_rules(self):
        item = {"id": "m1", "body": "登录接口修复", "scope": "project", "project_id": "p2"}
        got = assess_with_judge(item, "修复登录接口", project_id="p1",
                                llm=_LLM({"status": "useful_now", "score": 0.9,
                                          "reason": "相关", "evidence": []}),
                                calibration={"approved": True})
        self.assertEqual(got["status"], "suppress")


if __name__ == "__main__":
    unittest.main()
