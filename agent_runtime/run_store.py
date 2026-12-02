"""外部 Run 状态机：SQLite WAL 权威存储，旧 journal/session/trace 作为投影。"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config import STATE_ROOT, state_path

DEFAULT_DB_PATH = state_path("DOCMIND_RUN_STORE_DB", os.path.join(STATE_ROOT, ".docmind_runs.sqlite3"))
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "interrupted", "unknown"})
VALID_STATUSES = frozenset({
    "created", "queued", "running", "waiting_approval", "waiting_tool", "waiting_llm",
    "paused", "resuming", *TERMINAL_STATUSES,
})


class RunStoreError(RuntimeError):
    pass


class RunConflict(RunStoreError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def reduce_status(status: str, event_type: str, payload: Mapping[str, Any]) -> str:
    """纯状态迁移；未知事件不改变状态，非法迁移 fail-closed。"""
    event_type = str(event_type or "")
    if status in TERMINAL_STATUSES:
        if event_type == "run.resume_requested" and status in {"failed", "interrupted"}:
            return "resuming"
        if event_type == "tool.failed" and payload.get("idempotency_in_doubt"):
            return "unknown"
        return status
    if event_type == "run.created":
        return "created"
    if event_type == "run.queued":
        return "queued"
    if event_type in {"run.started", "run.resumed"}:
        return "running"
    if event_type == "run.resume_requested":
        return "resuming"
    if event_type == "run.stop_requested":
        return "paused"
    if event_type == "run.cancelled":
        return "cancelled"
    if event_type == "run.interrupted":
        return "interrupted"
    if event_type == "run.unknown":
        return "unknown"
    if event_type == "llm.started":
        return "waiting_llm"
    if event_type in {"llm.completed", "llm.failed"}:
        return "failed" if event_type == "llm.failed" else "running"
    if event_type in {"tool.proposed", "tool.claimed", "tool.started"}:
        return "waiting_tool" if event_type != "tool.started" else "running"
    if event_type == "policy.decided":
        return "waiting_approval" if payload.get("outcome") == "needs_approval" else "running"
    if event_type in {"approval.requested"}:
        return "waiting_approval"
    if event_type in {"approval.decided", "tool.completed"}:
        return "running"
    if event_type == "tool.failed":
        return "unknown" if payload.get("idempotency_in_doubt") else "running"
    if event_type == "checkpoint.saved":
        return status
    if event_type == "turn.finalized":
        outcome = str(payload.get("outcome") or "")
        if outcome in {"completed", "succeeded", "ok", "verbatim"}:
            return "succeeded"
        if outcome in {"awaiting_approval", "waiting_approval"}:
            return "waiting_approval"
        if outcome in {"cancelled", "stopped"}:
            return "cancelled"
        if outcome in {"interrupted", "aborted"}:
            return "interrupted"
        return "failed"
    if event_type in {"plan.iteration.started", "plan.iteration.completed",
                      "plan.review.scheduled", "dag.node.started", "dag.node.completed",
                      "workflow.started", "workflow.phase.changed", "job.started"}:
        if event_type == "workflow.phase.changed" and payload.get("status") in {
            "awaiting_choice", "awaiting_approval", "waiting_approval"
        }:
            return "waiting_approval"
        return "running"
    if event_type in {"plan.stopped", "job.cancelled"}:
        return "cancelled"
    if event_type in {"plan.interrupted", "workflow.interrupted", "job.interrupted"}:
        return "interrupted"
    if event_type in {"dag.completed", "workflow.completed", "job.completed"}:
        if payload.get("status") in {"waiting_approval", "awaiting_approval", "awaiting_choice"}:
            return "waiting_approval"
        if payload.get("status") in {"interrupted", "unknown"}:
            return "interrupted"
        return "succeeded" if payload.get("ok") else "failed"
    if event_type == "job.failed":
        return "failed"
    return status


@dataclass(frozen=True)
class RunEvent:
    event_id: str
    run_id: str
    seq: int
    event_type: str
    actor: str
    payload: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "seq": self.seq,
            "type": self.event_type,
            "actor": self.actor,
            "payload": self.payload,
            "created_at": self.created_at,
        }


class RunStore:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        self.db_path = str(db_path)
        if not self.db_path:
            raise RunStoreError("RunStore 数据库路径为空")
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _write_conn(self):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                yield conn

    def create_run(self, *, run_id: str = "", request_id: str = "",
                   project_id: str = "", session_id: str = "",
                   metadata: Mapping[str, Any] | None = None) -> dict[str, Any]:
        run_id = str(run_id or "run-" + uuid.uuid4().hex[:20])
        request_id = str(request_id or run_id)
        now = _now()
        with self._lock, self._write_conn() as conn:
            existing = conn.execute("SELECT * FROM runs WHERE request_id=?", (request_id,)).fetchone()
            if existing:
                return self._run_dict(existing)
            same_run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if same_run:
                raise RunConflict("run_id 已绑定另一个 request_id")
            conn.execute(
                "INSERT INTO runs(run_id, request_id, project_id, session_id, status, version, "
                "last_event_seq, metadata, created_at, updated_at) VALUES (?, ?, ?, ?, 'created', 0, 0, ?, ?, ?)",
                (run_id, request_id, project_id, session_id, _json(dict(metadata or {})), now, now),
            )
            self._append_event(conn, run_id, "run.created", {
                "project_id": project_id, "session_id": session_id,
            }, actor="system")
            row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            return self._run_dict(row)

    def append_event(self, run_id: str, event_type: str, payload: Mapping[str, Any] | None = None,
                     *, event_id: str = "", actor: str = "agent",
                     expected_version: int | None = None) -> RunEvent:
        with self._lock, self._write_conn() as conn:
            return self._append_event(
                conn, run_id, event_type, payload or {}, event_id=event_id, actor=actor,
                expected_version=expected_version,
            )

    def _append_event(self, conn: sqlite3.Connection, run_id: str, event_type: str,
                      payload: Mapping[str, Any], *, event_id: str = "", actor: str = "agent",
                      expected_version: int | None = None) -> RunEvent:
        row = conn.execute("SELECT * FROM runs WHERE run_id=?", (str(run_id),)).fetchone()
        if not row:
            raise RunStoreError(f"Run 不存在：{run_id}")
        if expected_version is not None and int(row["version"]) != int(expected_version):
            raise RunConflict(f"Run 版本冲突：期望 {expected_version}，实际 {row['version']}")
        event_id = str(event_id or "evt-" + uuid.uuid4().hex[:24])
        existing = conn.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        if existing:
            if existing["run_id"] != run_id:
                raise RunConflict("event_id 已属于另一个 Run")
            return self._event_dict(existing)
        seq = int(row["last_event_seq"]) + 1
        status = reduce_status(str(row["status"]), event_type, payload)
        if status not in VALID_STATUSES:
            raise RunStoreError(f"非法 Run 状态：{status}")
        now = _now()
        conn.execute(
            "INSERT INTO events(event_id, run_id, seq, type, actor, payload, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (event_id, run_id, seq, event_type, actor, _json(dict(payload)), now),
        )
        conn.execute(
            "UPDATE runs SET status=?, version=version+1, last_event_seq=?, updated_at=? WHERE run_id=?",
            (status, seq, now, run_id),
        )
        conn.execute(
            "INSERT INTO transitions(run_id, seq, from_status, to_status, event_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, seq, row["status"], status, event_id, now),
        )
        conn.execute(
            "INSERT INTO outbox(event_id, run_id, type, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (event_id, run_id, event_type, _json(dict(payload)), now),
        )
        return RunEvent(event_id, run_id, seq, event_type, actor, dict(payload), now)

    @staticmethod
    def _turn_generation(rows) -> tuple[str, str]:
        started = None
        finalized: dict[str, int] = {}
        last_finalized = ("", 0)
        for row in rows:
            event_type = str(row["type"] or "")
            try:
                payload = json.loads(row["payload"] or "{}")
            except (TypeError, ValueError):
                payload = {}
            turn_id = str(payload.get("turn_id") or "") if isinstance(payload, dict) else ""
            seq = int(row["seq"] or 0)
            if event_type == "turn.started":
                started = (turn_id, seq)
            elif event_type == "turn.finalized":
                finalized[turn_id] = max(seq, finalized.get(turn_id, 0))
                last_finalized = (turn_id, seq)
        if started is None:
            return "", last_finalized[0]
        turn_id, seq = started
        active = turn_id if finalized.get(turn_id, 0) < seq else ""
        return active, turn_id

    def _turn_rows(self, conn: sqlite3.Connection, run_id: str):
        return conn.execute(
            "SELECT seq, type, payload FROM events WHERE run_id=? "
            "AND type IN ('turn.started', 'turn.finalized') ORDER BY seq",
            (str(run_id),),
        ).fetchall()

    def turn_generation(self, run_id: str) -> tuple[str, str]:
        """Return (active_turn_id, latest_turn_id) for resume-safe settlement."""
        with self._lock, closing(self._connect()) as conn:
            return self._turn_generation(self._turn_rows(conn, run_id))

    def start_turn(self, run_id: str, turn_id: str, *, resumed: bool = False,
                   checkpoint_id: str = "") -> None:
        with self._lock, self._write_conn() as conn:
            row = conn.execute("SELECT status FROM runs WHERE run_id=?", (str(run_id),)).fetchone()
            if not row:
                raise RunStoreError(f"Run 不存在：{run_id}")
            if str(row["status"]) in {"succeeded", "cancelled", "unknown"}:
                raise RunConflict(f"Run {run_id} 已处于不可恢复终态：{row['status']}")
            if resumed:
                self._append_event(conn, run_id, "run.resume_requested", {
                    "checkpoint_id": str(checkpoint_id or ""),
                })
            self._append_event(conn, run_id, "run.started", {"resumed": bool(resumed)})
            self._append_event(conn, run_id, "turn.started", {"turn_id": str(turn_id or "")})

    def settle_turn_if_inactive(self, run_id: str, *, outcome: str, turn_id: str = "",
                                event_id: str = "") -> bool:
        with self._lock, self._write_conn() as conn:
            row = conn.execute("SELECT status FROM runs WHERE run_id=?", (str(run_id),)).fetchone()
            if not row or str(row["status"]) not in {"waiting_approval", "running"}:
                return False
            active_turn, latest_turn = self._turn_generation(self._turn_rows(conn, run_id))
            if active_turn or not latest_turn:
                return False
            self._append_event(conn, run_id, "turn.finalized", {
                "turn_id": str(turn_id or latest_turn),
                "outcome": str(outcome), "checkpoint_id": "",
            }, event_id=event_id or f"{run_id}:{latest_turn}:bridge-final")
            return True

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id=?", (str(run_id),)).fetchone()
        return self._run_dict(row) if row else None

    def list_events(self, run_id: str, *, after: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(1000, int(limit or 200)))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                (str(run_id), max(0, int(after or 0)), limit),
            ).fetchall()
        return [self._event_dict(row).to_dict() for row in rows]

    def save_checkpoint(self, run_id: str, checkpoint_id: str, *, kind: str = "journal",
                        payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        blob = _json(dict(payload or {})).encode("utf-8")
        digest = hashlib.sha256(blob).hexdigest()
        now = _now()
        with self._lock, self._write_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO blobs(hash, content, created_at) VALUES (?, ?, ?)",
                (digest, blob, now),
            )
            conn.execute(
                "INSERT INTO checkpoints(checkpoint_id, run_id, kind, payload_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(checkpoint_id) DO UPDATE SET "
                "kind=excluded.kind, payload_hash=excluded.payload_hash, created_at=excluded.created_at",
                (str(checkpoint_id), str(run_id), str(kind), digest, now),
            )
            self._append_event(conn, run_id, "checkpoint.saved", {
                "checkpoint_id": checkpoint_id, "kind": kind, "payload_hash": digest,
            }, actor="system")
            return {"checkpoint_id": checkpoint_id, "payload_hash": digest, "created_at": now}

    def get_checkpoint(self, checkpoint_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT c.*, b.content FROM checkpoints c LEFT JOIN blobs b ON b.hash=c.payload_hash "
                "WHERE c.checkpoint_id=?", (str(checkpoint_id),),
            ).fetchone()
        if not row:
            return None
        value = dict(row)
        try:
            value["payload"] = json.loads(value.pop("content") or "{}")
        except (TypeError, ValueError):
            value["payload"] = {}
        return value

    def claim_dispatch(self, run_id: str, *, node_id: str, tool: str,
                       argument_hash: str, attempt_group: str = "default") -> dict[str, Any]:
        key = "|".join([str(run_id), str(node_id), str(tool), str(argument_hash), str(attempt_group)])
        now = _now()
        with self._lock, self._write_conn() as conn:
            existing = conn.execute("SELECT * FROM dispatch_claims WHERE claim_key=?", (key,)).fetchone()
            if existing:
                row = dict(existing)
                row["created"] = False
                return row
            conn.execute(
                "INSERT INTO dispatch_claims(claim_key, run_id, node_id, tool, args_hash, attempt_group, "
                "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)",
                (key, run_id, node_id, tool, argument_hash, attempt_group, now, now),
            )
            self._append_event(conn, run_id, "tool.claimed", {
                "node_id": node_id, "tool": tool, "args_hash": argument_hash,
                "attempt_group": attempt_group, "claim_key": key,
            })
            row = dict(conn.execute("SELECT * FROM dispatch_claims WHERE claim_key=?", (key,)).fetchone())
            row["created"] = True
            return row

    def complete_dispatch(self, run_id: str, claim_key: str, *, ok: bool,
                          result_ref: str = "", error_kind: str = "") -> dict[str, Any]:
        now = _now()
        with self._lock, self._write_conn() as conn:
            row = conn.execute("SELECT * FROM dispatch_claims WHERE claim_key=?", (claim_key,)).fetchone()
            if not row:
                raise RunStoreError("dispatch claim 不存在")
            if str(row["run_id"]) != str(run_id):
                raise RunConflict("dispatch claim 不属于该 Run")
            if row["status"] == "completed":
                return dict(row)
            if row["status"] == "unknown":
                raise RunConflict("模糊副作用 claim 不能自动标记完成")
            conn.execute(
                "UPDATE dispatch_claims SET status='completed', ok=?, result_ref=?, error_kind=?, "
                "updated_at=? WHERE claim_key=?",
                (int(bool(ok)), result_ref, error_kind, now, claim_key),
            )
            self._append_event(conn, run_id, "tool.completed" if ok else "tool.failed", {
                "node_id": row["node_id"], "tool": row["tool"], "args_hash": row["args_hash"],
                "claim_key": claim_key, "ok": bool(ok), "result_ref": result_ref,
                "error_kind": error_kind,
            })
            return dict(conn.execute("SELECT * FROM dispatch_claims WHERE claim_key=?", (claim_key,)).fetchone())

    def mark_dispatch_unknown(self, run_id: str, claim_key: str, *, reason: str) -> dict[str, Any]:
        now = _now()
        with self._lock, self._write_conn() as conn:
            row = conn.execute("SELECT * FROM dispatch_claims WHERE claim_key=?", (claim_key,)).fetchone()
            if not row:
                raise RunStoreError("dispatch claim 不存在")
            if str(row["run_id"]) != str(run_id):
                raise RunConflict("dispatch claim 不属于该 Run")
            if row["status"] in {"completed", "unknown"}:
                return dict(row)
            conn.execute(
                "UPDATE dispatch_claims SET status='unknown', error_kind='idempotency_in_doubt', "
                "updated_at=? WHERE claim_key=?", (now, claim_key),
            )
            self._append_event(conn, run_id, "tool.failed", {
                "node_id": row["node_id"], "tool": row["tool"], "args_hash": row["args_hash"],
                "claim_key": claim_key, "ok": False, "error_kind": "idempotency_in_doubt",
                "idempotency_in_doubt": True, "reason": reason,
            })
            return dict(conn.execute("SELECT * FROM dispatch_claims WHERE claim_key=?", (claim_key,)).fetchone())

    def pending_outbox(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE delivered=0 ORDER BY event_id LIMIT ?",
                (max(1, min(1000, int(limit or 200))),),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_outbox_delivered(self, event_id: str) -> bool:
        with self._lock, self._write_conn() as conn:
            cursor = conn.execute("UPDATE outbox SET delivered=1 WHERE event_id=?", (str(event_id),))
            return cursor.rowcount > 0

    @staticmethod
    def _run_dict(row: sqlite3.Row) -> dict[str, Any]:
        value = dict(row)
        try:
            value["metadata"] = json.loads(value.get("metadata") or "{}")
        except (TypeError, ValueError):
            value["metadata"] = {}
        return value

    @staticmethod
    def _event_dict(row: sqlite3.Row) -> RunEvent:
        try:
            payload = json.loads(row["payload"] or "{}")
        except (TypeError, ValueError):
            payload = {}
        return RunEvent(
            event_id=row["event_id"], run_id=row["run_id"], seq=int(row["seq"]),
            event_type=row["type"], actor=row["actor"], payload=payload,
            created_at=row["created_at"],
        )


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    last_event_seq INTEGER NOT NULL DEFAULT 0,
    metadata TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    seq INTEGER NOT NULL,
    type TEXT NOT NULL,
    actor TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(run_id, seq)
);
CREATE TABLE IF NOT EXISTS transitions (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    seq INTEGER NOT NULL,
    from_status TEXT NOT NULL,
    to_status TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, seq)
);
CREATE TABLE IF NOT EXISTS checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    kind TEXT NOT NULL,
    payload_hash TEXT NOT NULL REFERENCES blobs(hash),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blobs (
    hash TEXT PRIMARY KEY,
    content BLOB NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dispatch_claims (
    claim_key TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    node_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_hash TEXT NOT NULL,
    attempt_group TEXT NOT NULL,
    status TEXT NOT NULL,
    ok INTEGER,
    result_ref TEXT NOT NULL DEFAULT '',
    error_kind TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY REFERENCES events(event_id),
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    type TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events(run_id, seq);
CREATE INDEX IF NOT EXISTS idx_runs_session ON runs(session_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_outbox_pending ON outbox(delivered, created_at);
"""


__all__ = [
    "DEFAULT_DB_PATH",
    "TERMINAL_STATUSES",
    "VALID_STATUSES",
    "RunConflict",
    "RunEvent",
    "RunStore",
    "RunStoreError",
    "reduce_status",
]
