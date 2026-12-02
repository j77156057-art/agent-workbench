import unittest

from agent_runtime.visual_contract import (
    VisualContractError,
    evaluate_contract,
    normalize_contract,
)


def _contract(**overrides):
    raw = {
        "id": "memory-panel",
        "goal": "当前项目的记忆状态可见且可核对",
        "expected": {
            "route": "/workbench",
            "project_id": "project-a",
            "project_name": "项目甲",
            "active_tab": "记忆",
            "visible_text": ["项目候选", "stale-a"],
            "selectors": {".memory-panel": 1, ".memory-row": 1},
            "api_values": {"project_id": "project-a", "candidate": 1},
            "dom_values": {"candidate_count": 1},
        },
        "forbidden": {
            "visible_text": ["加载失败", "project-b"],
            "project_ids": ["project-b"],
        },
        "required_evidence": ["screenshot", "dom", "api"],
    }
    raw.update(overrides)
    return raw


def _evidence(**overrides):
    raw = {
        "route": "/workbench?docmind=1",
        "project_id": "project-a",
        "project_name": "项目甲",
        "active_tab": "记忆",
        "visible_text": "记忆面板 项目候选 stale-a",
        "selectors": {".memory-panel": 1, ".memory-row": 1},
        "api": {"project_id": "project-a", "candidate": 1},
        "screenshot": ".docmind/visual-evidence/memory.png",
        "dom": {"active_tab": "记忆", "candidate_count": 1},
        "runtime_errors": [],
        "console_errors": [],
        "failed_requests": [],
    }
    raw.update(overrides)
    return raw


class VisualContractTests(unittest.TestCase):
    def test_complete_evidence_passes(self):
        result = evaluate_contract(_contract(), _evidence())
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["passed"])
        self.assertEqual(result["missing_evidence"], [])

    def test_blank_page_fails_required_content_and_selectors(self):
        result = evaluate_contract(_contract(), _evidence(
            visible_text="", selectors={".memory-panel": 1, ".memory-row": 0}))
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["passed"])
        self.assertTrue(any(row["name"] == "visible_text:0" and row["ok"] is False
                            for row in result["checks"]))

    def test_wrong_project_is_a_failure_even_when_route_and_text_match(self):
        result = evaluate_contract(_contract(), _evidence(
            project_id="project-b", api={"project_id": "project-b", "candidate": 1}))
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any(row["name"] == "forbidden_project" and row["ok"] is False
                            for row in result["checks"]))

    def test_wrong_visible_project_name_fails(self):
        result = evaluate_contract(_contract(), _evidence(project_name="项目乙"))
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any(row["name"] == "project_name" and row["ok"] is False
                            for row in result["checks"]))

    def test_dom_and_api_count_mismatch_fails(self):
        result = evaluate_contract(_contract(), _evidence(
            dom={"active_tab": "记忆", "candidate_count": 0}))
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any(row["name"] == "dom:candidate_count" and row["ok"] is False
                            for row in result["checks"]))

    def test_boolean_cannot_masquerade_as_count(self):
        result = evaluate_contract(_contract(), _evidence(
            api={"project_id": "project-a", "candidate": True, "shared_active": 2,
                 "context_ok": True, "context_project": "project-a"}))
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any(row["name"] == "api:candidate" and row["ok"] is False
                            for row in result["checks"]))

    def test_missing_required_evidence_is_inconclusive_not_pass(self):
        evidence = _evidence()
        evidence.pop("api")
        result = evaluate_contract(_contract(), evidence)
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["passed"])
        self.assertEqual(result["missing_evidence"], ["api"])

    def test_forbidden_error_text_and_console_error_fail(self):
        result = evaluate_contract(_contract(), _evidence(
            visible_text="项目候选 stale-a 加载失败", console_errors=["boom"]))
        self.assertEqual(result["status"], "failed")
        names = {row["name"] for row in result["checks"] if row["ok"] is False}
        self.assertIn("forbidden_text:0", names)
        self.assertIn("console_errors", names)

    def test_route_query_is_ignored_but_wrong_route_fails(self):
        self.assertEqual(evaluate_contract(_contract(), _evidence())["status"], "passed")
        wrong = evaluate_contract(_contract(), _evidence(route="/trace"))
        self.assertEqual(wrong["status"], "failed")

    def test_contract_rejects_boolean_selector_counts_and_unknown_evidence(self):
        with self.assertRaises(VisualContractError):
            normalize_contract(_contract(expected={
                "selectors": {".memory-panel": True}, "visible_text": [],
                "api_values": {},
            }))
        with self.assertRaises(VisualContractError):
            normalize_contract(_contract(required_evidence=["screenshot", "guess"]))

    def test_truncated_page_text_is_inconclusive(self):
        result = evaluate_contract(_contract(), _evidence(text_truncated=True))
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["passed"])

    def test_route_only_contract_does_not_require_project_evidence(self):
        contract = {"id": "route", "goal": "路由正确", "expected": {"route": "/workbench"}}
        result = evaluate_contract(contract, {"route": "/workbench"})
        self.assertEqual(result["status"], "passed")

    def test_non_object_evidence_cannot_pass(self):
        result = evaluate_contract(_contract(), None)
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["passed"])


if __name__ == "__main__":
    unittest.main()
