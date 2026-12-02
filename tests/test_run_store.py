from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent_runtime.run_store import RunConflict, RunStore, reduce_status


class RunStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dm_run_store_")
        self.db = Path(self.tmp.name) / "runs.sqlite3"
        self.store = RunStore(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_run_is_idempotent_by_request_id(self):
        first = self.store.create_run(run_id="run-1", request_id="turn-1",
                                      project_id="p", session_id="s")
        second = self.store.create_run(run_id="different", request_id="turn-1",
                                       project_id="p", session_id="s")
        self.assertEqual(first["run_id"], "run-1")
        self.assertEqual(second["run_id"], "run-1")
        self.assertEqual(self.store.list_events("run-1")[0]["type"], "run.created")

    def test_same_run_with_different_request_conflicts(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        with self.assertRaises(RunConflict):
            self.store.create_run(run_id="run-1", request_id="turn-2")

    def test_event_cursor_is_monotonic_and_deduplicated(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        first = self.store.append_event("run-1", "run.started", {"x": 1}, event_id="e1")
        duplicate = self.store.append_event("run-1", "run.started", {"x": 999}, event_id="e1")
        second = self.store.append_event("run-1", "llm.started", {"call": 1})
        self.assertEqual(first.seq, 2)
        self.assertEqual(duplicate.seq, 2)
        self.assertEqual(second.seq, 3)
        self.assertEqual([e["seq"] for e in self.store.list_events("run-1", after=2)], [3])
        self.assertEqual(self.store.get_run("run-1")["status"], "waiting_llm")

    def test_multiple_instances_serialize_event_sequence(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        second = RunStore(self.db)

        def append(index):
            store = self.store if index % 2 else second
            return store.append_event("run-1", "checkpoint.saved", {"i": index},
                                      event_id=f"event-{index}")

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(append, range(20)))
        events = self.store.list_events("run-1")
        self.assertEqual([event["seq"] for event in events], list(range(1, 22)))
        self.assertEqual(self.store.get_run("run-1")["version"], 21)

    def test_multiple_instances_claim_same_operation_once(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        second = RunStore(self.db)

        def claim(_index):
            store = self.store if _index % 2 else second
            return store.claim_dispatch("run-1", node_id="n1", tool="apply_edit",
                                        argument_hash="abc")

        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(claim, range(2)))
        self.assertEqual(sum(bool(row["created"]) for row in claims), 1)
        self.assertEqual(claims[0]["claim_key"], claims[1]["claim_key"])

    def test_turn_generation_tracks_resume_without_reusing_old_final(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        self.store.append_event("run-1", "turn.started", {"turn_id": "t1"})
        self.assertEqual(self.store.turn_generation("run-1"), ("t1", "t1"))
        self.store.append_event("run-1", "turn.finalized", {"turn_id": "t1",
                                                            "outcome": "failed"})
        self.assertEqual(self.store.turn_generation("run-1"), ("", "t1"))
        self.store.append_event("run-1", "turn.started", {"turn_id": "t2"})
        self.assertEqual(self.store.turn_generation("run-1"), ("t2", "t2"))

    def test_turn_generation_ignores_old_non_lifecycle_events(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        self.store.append_event("run-1", "turn.started", {"turn_id": "t1"})
        self.store.append_event("run-1", "turn.finalized", {"turn_id": "t1",
                                                            "outcome": "failed"})
        for index in range(1005):
            self.store.append_event("run-1", "checkpoint.saved", {"i": index})
        self.store.append_event("run-1", "turn.started", {"turn_id": "t2"})
        self.assertEqual(self.store.turn_generation("run-1"), ("t2", "t2"))

    def test_start_turn_and_settlement_are_atomic(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        self.store.append_event("run-1", "turn.started", {"turn_id": "t1"})
        self.store.append_event("run-1", "turn.finalized", {"turn_id": "t1",
                                                            "outcome": "waiting_approval"})
        second = RunStore(self.db)
        barrier = threading.Barrier(2)

        def start():
            barrier.wait()
            try:
                second.start_turn("run-1", "t2", resumed=True)
                return "started"
            except RunConflict:
                return "rejected"

        def settle():
            barrier.wait()
            return self.store.settle_turn_if_inactive("run-1", outcome="completed")

        with ThreadPoolExecutor(max_workers=2) as pool:
            start_future = pool.submit(start)
            settle_future = pool.submit(settle)
            start_result = start_future.result()
            settled = settle_future.result()
        if start_result == "started":
            self.assertFalse(settled)
            self.assertEqual(self.store.turn_generation("run-1")[0], "t2")
        else:
            self.assertTrue(settled)
            self.assertEqual(self.store.get_run("run-1")["status"], "succeeded")

    def test_expected_version_conflict_is_rejected(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        with self.assertRaises(RunConflict):
            self.store.append_event("run-1", "run.started", expected_version=99)
        self.assertEqual(self.store.get_run("run-1")["status"], "created")

    def test_checkpoint_blob_roundtrip_and_dedup(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        payload = {"trail": [{"role": "user", "content": "hello"}], "phase": "running"}
        first = self.store.save_checkpoint("run-1", "cp-1", payload=payload)
        second = self.store.save_checkpoint("run-1", "cp-2", payload=payload)
        self.assertEqual(first["payload_hash"], second["payload_hash"])
        self.assertEqual(self.store.get_checkpoint("cp-1")["payload"], payload)
        self.assertEqual(self.store.get_run("run-1")["last_event_seq"], 3)

    def test_dispatch_claim_is_exactly_once_and_unknown_is_sticky(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        claim = self.store.claim_dispatch("run-1", node_id="n1", tool="apply_edit",
                                          argument_hash="abc", attempt_group="a")
        again = self.store.claim_dispatch("run-1", node_id="n1", tool="apply_edit",
                                          argument_hash="abc", attempt_group="a")
        self.assertEqual(claim["claim_key"], again["claim_key"])
        self.assertTrue(claim["created"])
        self.assertFalse(again["created"])
        self.store.mark_dispatch_unknown("run-1", claim["claim_key"], reason="crash")
        with self.assertRaises(RunConflict):
            self.store.complete_dispatch("run-1", claim["claim_key"], ok=True)
        self.assertEqual(self.store.get_run("run-1")["status"], "unknown")

    def test_completed_dispatch_replays_without_second_event(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        claim = self.store.claim_dispatch("run-1", node_id="n1", tool="read_file",
                                          argument_hash="abc")
        self.store.complete_dispatch("run-1", claim["claim_key"], ok=True,
                                     result_ref="blob-1")
        before = len(self.store.list_events("run-1"))
        self.store.complete_dispatch("run-1", claim["claim_key"], ok=True,
                                     result_ref="blob-1")
        self.assertEqual(len(self.store.list_events("run-1")), before)
        self.store.mark_dispatch_unknown("run-1", claim["claim_key"], reason="late timeout")
        self.assertEqual(len(self.store.list_events("run-1")), before)

    def test_unknown_dispatch_is_idempotent(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        claim = self.store.claim_dispatch("run-1", node_id="n1", tool="apply_edit",
                                          argument_hash="abc")
        self.store.mark_dispatch_unknown("run-1", claim["claim_key"], reason="crash")
        before = len(self.store.list_events("run-1"))
        self.store.mark_dispatch_unknown("run-1", claim["claim_key"], reason="retry")
        self.assertEqual(len(self.store.list_events("run-1")), before)

    def test_terminal_status_does_not_regress_but_failed_can_resume(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        self.store.append_event("run-1", "turn.finalized", {"outcome": "completed"})
        self.store.append_event("run-1", "llm.started", {"call": 1})
        self.assertEqual(self.store.get_run("run-1")["status"], "succeeded")

        self.store.create_run(run_id="run-2", request_id="turn-2")
        self.store.append_event("run-2", "llm.failed", {"error": "boom"})
        self.store.append_event("run-2", "run.resume_requested")
        self.assertEqual(self.store.get_run("run-2")["status"], "resuming")
        self.store.append_event("run-2", "run.started", {"resumed": True})
        self.assertEqual(self.store.get_run("run-2")["status"], "running")

    def test_outbox_receives_every_event_and_can_be_acknowledged(self):
        self.store.create_run(run_id="run-1", request_id="turn-1")
        self.store.append_event("run-1", "run.started")
        pending = self.store.pending_outbox()
        self.assertEqual(len(pending), 2)
        self.assertTrue(self.store.mark_outbox_delivered(pending[0]["event_id"]))
        self.assertEqual(len(self.store.pending_outbox()), 1)

    def test_reducer_terminal_outcomes(self):
        self.assertEqual(reduce_status("running", "turn.finalized", {"outcome": "completed"}),
                         "succeeded")
        self.assertEqual(reduce_status("running", "turn.finalized", {"outcome": "interrupted"}),
                         "interrupted")
        self.assertEqual(reduce_status("running", "turn.finalized", {"outcome": "waiting_approval"}),
                         "waiting_approval")
        self.assertEqual(reduce_status("running", "tool.failed", {"idempotency_in_doubt": True}),
                         "unknown")
        self.assertEqual(reduce_status("failed", "tool.failed", {"idempotency_in_doubt": True}),
                         "unknown")


if __name__ == "__main__":
    unittest.main()
