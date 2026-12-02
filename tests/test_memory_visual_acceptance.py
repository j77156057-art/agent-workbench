import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_runtime import memory_visual_acceptance as acceptance
from agent_runtime.visual_contract import evaluate_contract


class MemoryVisualAcceptanceTests(unittest.TestCase):
    def test_health_counts_require_real_labels(self):
        got = acceptance._health_counts("2 共享 active\n1 共享 pin\n1 项目候选\n0 已晋升")
        self.assertEqual(got, {"shared_active_count": 2, "candidate_count": 1})
        self.assertEqual(acceptance._health_counts("没有数字"), {
            "shared_active_count": None, "candidate_count": None,
        })

    def test_contract_cross_checks_dom_and_api(self):
        contract = acceptance.build_contract("project-a")
        evidence = {
            "route": "/workbench",
            "project_id": "project-a",
            "project_name": "memory-visual-acceptance",
            "active_tab": "健康",
            "visible_text": "项目候选 共享 active 学习环漏斗",
            "selectors": {"[data-memory-panel]": 1, ".mp-health-grid": 1, ".mp-funnel": 1},
            "dom": {"candidate_count": 1, "shared_active_count": 2},
            "api": {"project_id": "project-a", "candidate": 1, "shared_active": 2,
                    "context_ok": True, "context_project": "project-a"},
            "screenshot": ".docmind/page-action/memory.png",
        }
        self.assertEqual(evaluate_contract(contract, evidence)["status"], "passed")
        evidence["dom"]["candidate_count"] = 0
        self.assertEqual(evaluate_contract(contract, evidence)["status"], "failed")

    def test_missing_frontend_build_fails_before_starting_browser(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "api.py").write_text("# fixture\n", encoding="utf-8")
            with mock.patch.object(acceptance.dev_server, "start") as start:
                report = acceptance.run(root)
        self.assertFalse(report["passed"])
        self.assertIn("构建", report["error"])
        start.assert_not_called()

    def test_cleanup_preserves_preexisting_pages_and_verifies_own_page(self):
        state = {"job_id": "job", "page": "ours"}
        with tempfile.TemporaryDirectory(), \
                mock.patch.object(acceptance.dev_server, "stop", return_value={"ok": True}), \
                mock.patch.object(acceptance.page_action, "close_page",
                                  return_value={"ok": True}) as close_page, \
                mock.patch.object(acceptance.page_action, "live_pages",
                                  return_value=[{"page": "other"}]), \
                mock.patch.object(acceptance.page_action, "close_all") as close_all:
            report = acceptance._cleanup(state, None, {"other"})
        self.assertTrue(report["page_closed"])
        self.assertTrue(report["page_reaped"])
        self.assertTrue(report["preexisting_pages_preserved"])
        close_page.assert_called_once_with("ours")
        close_all.assert_not_called()

    def test_cleanup_fails_when_own_page_is_still_live(self):
        with tempfile.TemporaryDirectory(), \
                mock.patch.object(acceptance.dev_server, "stop", return_value={"ok": True}), \
                mock.patch.object(acceptance.page_action, "close_page", return_value={"ok": False}), \
                mock.patch.object(acceptance.page_action, "live_pages",
                                  return_value=[{"page": "ours"}]):
            report = acceptance._cleanup({"job_id": "job", "page": "ours"}, None, set())
        self.assertFalse(report["page_closed"])
        self.assertFalse(report["page_reaped"])

    def test_hidden_panel_text_is_not_visual_evidence(self):
        with mock.patch.object(acceptance.page_action, "read_page",
                               return_value={"text": "项目候选", "visible": False}), \
                self.assertRaises(acceptance.app_test.AppTestError):
            acceptance._collect_dom(Path("."), "page")

    def test_screenshot_must_be_readable_png_inside_project(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            shot = base / "shot.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\npayload")
            got = acceptance._verify_screenshot(base, "shot.png")
            self.assertEqual(got["bytes"], 15)
            self.assertEqual(len(got["sha256"]), 64)
            with self.assertRaises(acceptance.app_test.AppTestError):
                acceptance._verify_screenshot(base, "../outside.png")
            shot.write_bytes(b"not png")
            with self.assertRaises(acceptance.app_test.AppTestError):
                acceptance._verify_screenshot(base, "shot.png")

    def test_render_reports_failed_checks_and_screenshot(self):
        text = acceptance.render({
            "passed": False, "status": "failed", "project_id": "p",
            "checks": [{"name": "project_id", "ok": False, "detail": "wrong"}],
            "missing_evidence": [], "evidence": {"screenshot": "shot.png"},
            "cleanup": {"removed": True}, "elapsed": 1.0, "error": "",
        })
        self.assertIn("project_id", text)
        self.assertIn("shot.png", text)


if __name__ == "__main__":
    unittest.main()
