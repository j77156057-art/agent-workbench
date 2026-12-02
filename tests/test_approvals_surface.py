"""工具动作审批面回归：保留真实门禁，移除无执行消费者的旧外部文件授权面。"""
import os
import unittest
from unittest.mock import patch

import skills
from tests.test_agent_trace import _IsoBase


class ApprovalsSurfaceTests(_IsoBase):
    def test_approvals_endpoints_alive_and_gate_loop(self):
        import api
        from starlette.testclient import TestClient

        with patch.object(skills, "SKILLS_DIR", os.path.join(self.tmp, "skills")):
            skills.save_user_skill("ci-skill", "描述", "旧正文", version="1.0.0")
            with patch.object(api, "_request_project_id", return_value="p-approvals"), \
                    patch.object(api, "_project_root_or_error", return_value=str(self.tmp)):
                with TestClient(api.app) as client:
                    self.assertEqual(client.get("/api/agent/approvals").status_code, 404)
                    self.assertEqual(client.post("/api/agent/permission", json={}).status_code, 404)
                    routing = client.get("/api/agent/routing")
                    self.assertEqual(routing.status_code, 200)
                    gated = client.post("/api/skills/update", json={
                        "name": "ci-skill", "description": "描述",
                        "body": "新正文", "version": "1.1.0"})
                    self.assertTrue(gated.json()["approval_required"])
                    pending = client.get("/api/agent/approval-requests").json()["items"]
                    self.assertTrue(any(x["action"] == "update_skill" for x in pending))
                    approved = client.post("/api/approval", json={
                        "action": "update_skill", "target": "ci-skill",
                        "approved": True, "user": "test"})
                    self.assertTrue(approved.json()["ok"])
                    done = client.post("/api/skills/update", json={
                        "name": "ci-skill", "description": "描述",
                        "body": "新正文", "version": "1.1.0"})
                    self.assertTrue(done.json()["ok"])
            saved = skills.get("ci-skill")
            self.assertIn("新正文", saved)


if __name__ == "__main__":
    unittest.main()