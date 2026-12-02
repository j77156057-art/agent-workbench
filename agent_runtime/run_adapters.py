"""Plan / DAG / Workflow / Job 接入外部 Run 状态机的轻量适配器。"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from .run_store import RunStore

_log = logging.getLogger(__name__)


class RunRecorder:
    def __init__(self, run_id: str, *, project_id: str = "", session_id: str = "",
                 kind: str = "generic", metadata: Mapping[str, Any] | None = None,
                 store: RunStore | None = None, strict: bool = False):
        self.run_id = str(run_id)
        if not self.run_id:
            raise ValueError("RunRecorder 缺少 run_id")
        self.store = store or RunStore()
        self.strict = strict
        if self.store.get_run(self.run_id) is None:
            self.store.create_run(
                run_id=self.run_id,
                request_id=self.run_id,
                project_id=str(project_id or ""),
                session_id=str(session_id or ""),
                metadata={"kind": kind, **dict(metadata or {})},
            )

    def event(self, event_type: str, payload: Mapping[str, Any] | None = None,
              *, event_id: str = "") -> None:
        try:
            self.store.append_event(self.run_id, event_type, payload or {}, event_id=event_id)
        except Exception:
            if self.strict:
                raise
            _log.warning("Run 事件写入失败：run=%s type=%s", self.run_id, event_type, exc_info=True)

    def checkpoint(self, checkpoint_id: str, payload: Mapping[str, Any] | None = None,
                   *, kind: str = "json") -> None:
        try:
            self.store.save_checkpoint(self.run_id, checkpoint_id, kind=kind, payload=payload or {})
        except Exception:
            if self.strict:
                raise
            _log.warning("Run checkpoint 写入失败：run=%s id=%s", self.run_id,
                         checkpoint_id, exc_info=True)


__all__ = ["RunRecorder"]
