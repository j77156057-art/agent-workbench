from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

import api
from agent_runtime.run_store import RunStore


def _request() -> Request:
    return Request({"type": "http", "method": "GET", "path": "/api/runs/run-1",
                    "headers": [(b"host", b"testserver")]})


class RunApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dm_run_api_")
        self.store = RunStore(Path(self.tmp.name) / "runs.sqlite3")
        self.store.create_run(run_id="run-1", request_id="turn-1",
                              project_id="", session_id="s")
        self.store.append_event("run-1", "run.started")

    def tearDown(self):
        self.tmp.cleanup()

    def test_get_run_enforces_session_ownership(self):
        with patch.object(api, "RunStore", lambda: self.store):
            ok = asyncio.run(api.get_run("run-1", session_id="s", request=_request()))
            denied = asyncio.run(api.get_run("run-1", session_id="other", request=_request()))
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["run"]["status"], "running")
        self.assertEqual(denied.status_code, 404)

    def test_job_run_ownership_uses_canonical_cwd(self):
        self.store.create_run(run_id="job-1", request_id="job-1",
                              project_id="legacy-path-id", session_id="background",
                              metadata={"kind": "job", "cwd": self.tmp.name})
        with patch.object(api, "RunStore", lambda: self.store), \
                patch.object(api, "_ctx_project_id", return_value="pid-current"), \
                patch.object(api, "_project_root_or_error", return_value=self.tmp.name):
            result = asyncio.run(api.get_run("job-1", session_id="background", request=_request()))
            events = asyncio.run(api.get_run_events(
                "job-1", session_id="background", request=_request()))
        self.assertTrue(result["ok"])
        self.assertTrue(events["ok"])

    def test_events_use_seq_cursor(self):
        with patch.object(api, "RunStore", lambda: self.store):
            result = asyncio.run(api.get_run_events(
                "run-1", session_id="s", after=1, limit=10, request=_request()))
        self.assertTrue(result["ok"])
        self.assertEqual([event["seq"] for event in result["events"]], [2])
        self.assertEqual(result["last_event_seq"], 2)


if __name__ == "__main__":
    unittest.main()
