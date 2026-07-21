"""Public-safe SQLite bridge used by :mod:`runtime.coordinator_spawn`.

The production bridge also opens remote agent sessions and resolves private channel
identities. This version keeps only the durable coordination contract so the public
runtime can be imported, exercised, and tested without credentials.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import json
import os
from pathlib import Path
import sqlite3
import uuid
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = Path.cwd() / "data" / "status_ledger.db"
SCHEMA_PATH = ROOT / "schema" / "status_ledger.sql"

AGENT_REGISTRY = {
    "coordinator": {"session_key": "public-demo/coordinator"},
    "researcher": {"session_key": "public-demo/researcher"},
    "reviewer": {"session_key": "public-demo/reviewer"},
    "notifier": {"session_key": "public-demo/notifier"},
}


class TaskStatus(StrEnum):
    SENT = "SENT"
    ACKED = "ACKED"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    RESULT = "RESULT"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class CoordinatorTask:
    task_id: str
    from_agent: str
    to_agent: str
    kind: str
    status: str
    payload: dict[str, Any]


class CoordinatorBridge:
    """Credential-free coordination bridge backed by the shared SQLite ledger."""

    def __init__(self, db_path: str | os.PathLike[str] | None = None) -> None:
        configured = os.environ.get("STATUS_LEDGER_DB")
        self.db_path = str(Path(db_path or configured or DEFAULT_DB).resolve())
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_events'"
            ).fetchone()
            if not exists:
                conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    def _ensure_task(
        self,
        task_id: str,
        *,
        from_agent: str = "coordinator",
        to_agent: str = "coordinator",
        kind: str = "workflow",
        payload: dict[str, Any] | None = None,
    ) -> None:
        now = iso_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO coordinator_tasks
                (task_id, from_agent, to_agent, kind, status, payload_json,
                 sent_at, updated_at)
                VALUES (?, ?, ?, ?, 'SENT', ?, ?, ?)
                """,
                (
                    task_id,
                    from_agent,
                    to_agent,
                    kind,
                    json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                    now,
                    now,
                ),
            )

    def assign_task(
        self,
        *,
        to_agent: str,
        kind: str,
        payload: dict[str, Any],
        from_agent: str = "coordinator",
        task_id: str | None = None,
    ) -> str:
        assigned_id = task_id or f"coord_{uuid.uuid4().hex[:12]}"
        self._ensure_task(
            assigned_id,
            from_agent=from_agent,
            to_agent=to_agent,
            kind=kind,
            payload=payload,
        )
        self._append_event(
            assigned_id,
            "task_assigned",
            from_agent,
            {"to_agent": to_agent, "kind": kind},
        )
        return assigned_id

    def _update_task(self, task_id: str, **changes: Any) -> None:
        allowed = {
            "status",
            "acked_at",
            "started_at",
            "last_progress_at",
            "finished_at",
            "timeout_at",
            "result_json",
            "error_json",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"unsupported coordinator task fields: {sorted(unknown)}")

        self._ensure_task(task_id)
        normalized = {
            key: value.value if isinstance(value, TaskStatus) else value
            for key, value in changes.items()
        }
        normalized["updated_at"] = iso_now()
        assignments = ", ".join(f"{key} = ?" for key in normalized)
        values = list(normalized.values()) + [task_id]
        with self._connect() as conn:
            conn.execute(
                f"UPDATE coordinator_tasks SET {assignments} WHERE task_id = ?",
                values,
            )

    def _append_event(
        self,
        task_id: str,
        event_type: str,
        from_agent: str,
        detail: dict[str, Any],
    ) -> None:
        self._ensure_task(task_id, from_agent=from_agent)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO coordinator_events
                (task_id, event_type, from_agent, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    event_type,
                    from_agent,
                    json.dumps(detail, ensure_ascii=False, sort_keys=True),
                    iso_now(),
                ),
            )

    def check_remote_ledger(self, task_id: str, _target_agent: str) -> str | None:
        """Resolve status from the shared public ledger instead of a remote session."""
        with self._connect() as conn:
            snapshot = conn.execute(
                "SELECT current_state FROM task_state_snapshot WHERE req = ?",
                (task_id,),
            ).fetchone()
            if snapshot:
                return str(snapshot["current_state"])
            task = conn.execute(
                "SELECT status FROM coordinator_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return str(task["status"]) if task else None
