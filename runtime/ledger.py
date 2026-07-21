"""
ledger.py
Core event-ledger implementation for OpenClaw anti-ghost status reporting v2.

What this skeleton covers:
- append-only event write
- terminal state uniqueness
- basic transition validation
- task snapshot maintenance
- dedupe / cooldown checks
- stale task queries for heartbeat/watchdog

This is intentionally framework-agnostic so you can wire it into OpenClaw
message sending, agent hooks, or tool wrappers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import sqlite3
import uuid
from typing import Any, Optional

TERMINAL_STATES = {"RESULT", "FAILED", "CANCELLED"}
TASK_STATES = {"DISPATCHED", "ACKED", "RECEIVED", "RUNNING", "WAITING", "RESULT", "FAILED", "CANCELLED"}
SYSTEM_STATES = {"OFFLINE", "RECOVERED", "NOTE"}
ALL_STATES = TASK_STATES | SYSTEM_STATES

# ── Dispatch hooks ──────────────────────────────────────────────

import logging as _logging
_log = _logging.getLogger("openclaw.ledger")


def _resolve_rule_target(target: str, event: "StatusEvent", config: dict) -> str | None:
    """Resolve a rule target. 'from_chain:stage' looks up the pipeline chain."""
    if target == "event:actor":
        return event.actor
    if target.startswith("from_chain:"):
        stage_name = target.split(":", 1)[1]
        pipeline = event.payload.get("pipeline", config.get("default_pipeline", "standard"))
        chain = config.get("pipelines", {}).get(pipeline, {}).get("chain", [])
        for step in chain:
            if step.get("stage") == stage_name:
                return step.get("actor")
        return None
    return target  # literal: agent identifier (e.g. "agent_a", "notifier")


def _resolve_rules(event: "StatusEvent", config: dict) -> list[dict]:
    """Match event against transition_rules → list of {action_type, target}."""
    rules = config.get("transition_rules", [])
    matched = []

    for rule in rules:
        when = rule.get("when", {})

        # state must match
        if when.get("state") and when["state"] != event.state:
            continue

        # stage_prefix: prefix match on event.stage
        if when.get("stage_prefix"):
            stage = (event.stage or "").lower()
            if not stage.startswith(when["stage_prefix"]):
                continue

        # payload_match: all key-value pairs must match event.payload
        if when.get("payload_match"):
            payload = event.payload or {}
            match = True
            for k, v in when["payload_match"].items():
                if payload.get(k) != v:
                    match = False
                    break
            if not match:
                continue

        matched.extend(rule.get("then", []))

    return matched

ALLOWED_TRANSITIONS: dict[Optional[str], set[str]] = {
    None: {"DISPATCHED", "RECEIVED", "RESULT", "FAILED", "CANCELLED"},
    "DISPATCHED": {"ACKED", "RECEIVED", "RUNNING", "FAILED", "CANCELLED"},
    "ACKED": {"RUNNING", "WAITING", "RESULT", "FAILED", "CANCELLED"},
    "RECEIVED": {"RUNNING", "WAITING", "RESULT", "FAILED", "CANCELLED"},
    "RUNNING": {"WAITING", "RESULT", "FAILED", "CANCELLED"},
    "WAITING": {"RUNNING", "RESULT", "FAILED", "CANCELLED"},
    "RESULT": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def default_message_key(state: str, *, stage: str | None = None, waiting: str | None = None, reason: str | None = None) -> str:
    if state == "WAITING":
        return f"{state}:{waiting or 'unknown'}"
    if state in {"FAILED", "CANCELLED", "OFFLINE", "RECOVERED"}:
        return f"{state}:{reason or 'none'}"
    if state == "RUNNING":
        return f"{state}:{stage or 'default'}"
    return state


def default_dedupe_key(scope: str, req: str | None, state: str, actor: str, *, waiting: str | None = None, reason: str | None = None) -> str:
    if scope == "task":
        return f"task:{req}:{state}:{waiting or reason or '-'}"
    return f"{scope}:{actor}:{state}:{waiting or reason or '-'}"


@dataclass(slots=True)
class StatusEvent:
    state: str
    actor: str
    source: str
    scope: str = "task"
    req: str | None = None
    parent_req: str | None = None
    visible: bool = True
    reason: str | None = None
    stage: str | None = None
    waiting: str | None = None
    wait_class: str | None = None
    owner_chat: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    ts: str = field(default_factory=utc_now_iso)
    event_id: str = field(default_factory=lambda: f"evt_{uuid.uuid4().hex}")
    message_key: str | None = None
    dedupe_key: str | None = None

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def finalize_keys(self) -> None:
        if self.message_key is None:
            self.message_key = default_message_key(self.state, stage=self.stage, waiting=self.waiting, reason=self.reason)
        if self.dedupe_key is None:
            self.dedupe_key = default_dedupe_key(
                self.scope,
                self.req,
                self.state,
                self.actor,
                waiting=self.waiting,
                reason=self.reason,
            )


def _enqueue_dispatch(conn: sqlite3.Connection, event: "StatusEvent") -> None:
    """Write dispatch_queue entries after task_events insert.

    Called inside write_event() before commit. Uses transition_rules from
    pipeline_config.json for routing. Falls back to logging a warning if
    no rule matches for RESULT/FAILED states.
    """
    if event.scope != "task" or not event.req:
        return

    # Skip user notifications for internal infra tasks
    _is_internal = (event.req or "").startswith(("dispatcher_", "test_", "internal_"))

    # Load pipeline config
    try:
        configured_path = os.environ.get("OPENCLAW_PIPELINE_CONFIG")
        config_path = (
            Path(configured_path)
            if configured_path
            else Path(__file__).parent.parent / "config" / "pipeline.example.json"
        )
        if not config_path.exists():
            _log.warning("pipeline config not found at %s", config_path)
            return
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as e:
        _log.warning(f"Failed to load pipeline_config: {e}")
        return

    # Match transition rules
    actions = _resolve_rules(event, config)

    if not actions:
        if event.state in ("RESULT", "FAILED"):
            _log.warning(
                f"No transition rule matched: state={event.state} stage={event.stage} req={event.req}"
            )
        # Fallback: RESULT always notifies user
        if event.state == "RESULT":
            actions = [{"action_type": "notify_user_result_ready", "target": "notifier"}]
        else:
            return

    for action in actions:
        action_type = action["action_type"]

        # Skip user notifications for internal infra tasks
        if _is_internal and action_type == "notify_user_result_ready":
            continue

        target = _resolve_rule_target(action.get("target", ""), event, config)

        queue_id = f"disp_{event.event_id}_{action_type}"
        try:
            conn.execute(
                """
                INSERT INTO dispatch_queue
                (queue_id, source_event_id, task_id, action_type,
                 target_agent, pipeline, payload_json, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
                """,
                (
                    queue_id,
                    event.event_id,
                    event.req,
                    action_type,
                    target,
                    event.payload.get("pipeline", ""),
                    json.dumps(
                        {
                            "parent_req": event.parent_req,
                            "actor": event.actor,
                            "stage": event.stage,
                            "reason": event.reason,
                            "payload": event.payload,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
        except sqlite3.IntegrityError:
            pass  # idempotent: (source_event_id, action_type) UNIQUE


class TransitionError(RuntimeError):
    pass


class DuplicateTerminalError(RuntimeError):
    pass


class ReviewValidationError(RuntimeError):
    """Raised when review task RESULT is missing required fields."""
    pass


class Ledger:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_schema(self, ddl_sql: str) -> None:
        with self.connect() as conn:
            conn.executescript(ddl_sql)

    def get_snapshot(self, req: str) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute(
                "SELECT * FROM task_state_snapshot WHERE req = ?",
                (req,),
            ).fetchone()

    def has_terminal_state(self, req: str) -> bool:
        row = self.get_snapshot(req)
        return bool(row and row["terminal"] == 1)

    def get_current_state(self, req: str) -> str | None:
        row = self.get_snapshot(req)
        if not row:
            return None
        return str(row["current_state"])

    def validate_transition(self, req: str | None, next_state: str, scope: str) -> None:
        if next_state not in ALL_STATES:
            raise TransitionError(f"Unknown state: {next_state}")

        if scope != "task":
            return

        if not req:
            raise TransitionError("Task-scope events require req")

        current = self.get_current_state(req)
        allowed = ALLOWED_TRANSITIONS.get(current, set())
        if next_state not in allowed:
            raise TransitionError(f"Illegal transition: {current!r} -> {next_state!r}")

    def validate_review_result(self, event: "StatusEvent") -> None:
        """When a review task writes RESULT, enforce required fields.

        Rules:
        - review_outcome must be present (PASS / CHANGES_REQUESTED / CONDITIONAL_PASS)
        - finalized_at must be present
        """
        if event.state != "RESULT":
            return

        # Detect review tasks by stage or payload marker
        is_review = (
            (event.stage or "").startswith("review")
            or event.payload.get("task_type") == "review"
        )
        if not is_review:
            return

        outcome = event.payload.get("review_outcome")
        if not outcome:
            raise ReviewValidationError(
                f"Review task {event.req} RESULT requires review_outcome "
                f"(PASS / CHANGES_REQUESTED / CONDITIONAL_PASS)"
            )

        valid_outcomes = {"PASS", "CHANGES_REQUESTED", "CONDITIONAL_PASS"}
        if outcome not in valid_outcomes:
            raise ReviewValidationError(
                f"review_outcome={outcome!r} not in {valid_outcomes}"
            )

        finalized_at = event.payload.get("finalized_at")
        if not finalized_at:
            raise ReviewValidationError(
                f"Review task {event.req} RESULT requires finalized_at"
            )

    def ensure_no_second_terminal(self, req: str | None, scope: str, terminal: bool) -> None:
        if not terminal or scope != "task" or not req:
            return
        if self.has_terminal_state(req):
            raise DuplicateTerminalError(f"req {req} already has terminal state")

    def within_cooldown(self, dedupe_key: str, target: str, cooldown_seconds: int) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT sent_at
                FROM delivery_log
                WHERE dedupe_key = ? AND target = ? AND status = 'sent'
                ORDER BY sent_at DESC
                LIMIT 1
                """,
                (dedupe_key, target),
            ).fetchone()
        if not row:
            return False
        sent_at = datetime.fromisoformat(row["sent_at"].replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - sent_at) < timedelta(seconds=cooldown_seconds)

    def log_delivery(
        self,
        *,
        dedupe_key: str,
        message_key: str | None,
        target: str,
        status: str,
        event_id: str | None,
        req: str | None,
        reason: str | None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO delivery_log
                (dedupe_key, message_key, target, status, event_id, req, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (dedupe_key, message_key, target, status, event_id, req, reason),
            )

    def write_event(self, event: StatusEvent) -> StatusEvent:
        event.finalize_keys()
        self.ensure_no_second_terminal(event.req, event.scope, event.terminal)
        self.validate_transition(event.req, event.state, event.scope)
        self.validate_review_result(event)

        with self.connect() as conn:
            conn.execute("BEGIN")
            conn.execute(
                """
                INSERT INTO task_events
                (event_id, ts, req, parent_req, actor, source, scope, state, visible, terminal,
                 reason, stage, waiting, wait_class, owner_chat, message_key, dedupe_key, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.ts,
                    event.req,
                    event.parent_req,
                    event.actor,
                    event.source,
                    event.scope,
                    event.state,
                    int(event.visible),
                    int(event.terminal),
                    event.reason,
                    event.stage,
                    event.waiting,
                    event.wait_class,
                    event.owner_chat,
                    event.message_key,
                    event.dedupe_key,
                    json.dumps(event.payload, ensure_ascii=False, sort_keys=True),
                ),
            )

            if event.scope == "task" and event.req:
                conn.execute(
                    """
                    INSERT INTO task_state_snapshot
                    (req, parent_req, actor, source, current_state, terminal, final_state,
                     last_event_id, last_event_ts, last_visible_ts, last_reason, waiting,
                     wait_class, stage, owner_chat, payload_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(req) DO UPDATE SET
                      parent_req=excluded.parent_req,
                      actor=excluded.actor,
                      source=excluded.source,
                      current_state=excluded.current_state,
                      terminal=excluded.terminal,
                      final_state=excluded.final_state,
                      last_event_id=excluded.last_event_id,
                      last_event_ts=excluded.last_event_ts,
                      last_visible_ts=excluded.last_visible_ts,
                      last_reason=excluded.last_reason,
                      waiting=excluded.waiting,
                      wait_class=excluded.wait_class,
                      stage=excluded.stage,
                      owner_chat=excluded.owner_chat,
                      payload_json=excluded.payload_json,
                      updated_at=excluded.updated_at,
                      propagation_status='sent'
                    """,
                    (
                        event.req,
                        event.parent_req,
                        event.actor,
                        event.source,
                        event.state,
                        int(event.terminal),
                        event.state if event.terminal else None,
                        event.event_id,
                        event.ts,
                        event.ts if event.visible else None,
                        event.reason,
                        event.waiting,
                        event.wait_class,
                        event.stage,
                        event.owner_chat,
                        json.dumps(event.payload, ensure_ascii=False, sort_keys=True),
                        utc_now_iso(),
                    ),
                )

                # Phase C-1: emit state_changed event for coordinator
                if event.scope == "task" and event.req and event.state in (
                    "RECEIVED", "RUNNING", "RESULT", "FAILED", "CANCELLED"
                ):
                    try:
                        # Write to coordinator_events for event-driven awareness
                        conn.execute(
                            """
                            INSERT INTO coordinator_events
                            (task_id, event_type, from_agent, detail_json, created_at)
                            VALUES (?, 'state_changed', ?, ?, ?)
                            """,
                            (
                                event.parent_req or event.req,
                                event.actor,
                                json.dumps({
                                    "child_req": event.req,
                                    "new_state": event.state,
                                    "reason": event.reason,
                                    "stage": event.stage,
                                }, ensure_ascii=False),
                                utc_now_iso(),
                            ),
                        )
                    except Exception:
                        pass  # FK or table missing — fail silently

            # Enqueue dispatch actions (same transaction, before commit)
            # IntegrityError from UNIQUE constraint is caught inside _enqueue_dispatch
            _enqueue_dispatch(conn, event)

            conn.commit()

        return event

    def stale_tasks(
        self,
        *,
        waiting_after_seconds: int,
        running_after_seconds: int,
    ) -> list[sqlite3.Row]:
        now = datetime.now(timezone.utc)
        rows: list[sqlite3.Row] = []
        with self.connect() as conn:
            candidates = conn.execute(
                """
                SELECT *
                FROM task_state_snapshot
                WHERE terminal = 0
                  AND current_state IN ('WAITING', 'RUNNING')
                """
            ).fetchall()

        for row in candidates:
            ts = datetime.fromisoformat(row["last_event_ts"].replace("Z", "+00:00"))
            age = (now - ts).total_seconds()
            if row["current_state"] == "WAITING" and age >= waiting_after_seconds:
                rows.append(row)
            elif row["current_state"] == "RUNNING" and age >= running_after_seconds:
                rows.append(row)
        return rows


def build_user_message(event: StatusEvent) -> str:
    if event.state == "RESULT":
        summary = event.payload.get("summary", "done")
        return f"[RESULT] req={event.req} | summary={summary}"
    parts = [f"[STATE] {event.state}"]
    if event.req:
        parts.append(f"req={event.req}")
    if event.stage:
        parts.append(f"stage={event.stage}")
    if event.waiting:
        parts.append(f"waiting={event.waiting}")
    if event.reason:
        parts.append(f"reason={event.reason}")
    if event.scope != "task":
        parts.append(f"actor={event.actor}")
    return " | ".join(parts)


def emit_state(
    ledger: Ledger,
    event: StatusEvent,
    *,
    target: str | None = None,
    cooldown_seconds: int = 10,
    sender: Any | None = None,
) -> StatusEvent:
    """
    Recommended entrypoint:
      1) validate + write ledger
      2) dedupe/cooldown check
      3) send visible message
      4) log delivery outcome

    `sender` is any callable like: sender(target: str, text: str) -> None
    """
    written = ledger.write_event(event)

    if not written.visible or not target:
        return written

    if ledger.within_cooldown(written.dedupe_key or "", target, cooldown_seconds):
        ledger.log_delivery(
            dedupe_key=written.dedupe_key or "",
            message_key=written.message_key,
            target=target,
            status="skipped",
            event_id=written.event_id,
            req=written.req,
            reason="cooldown",
        )
        return written

    text = build_user_message(written)
    try:
        if sender:
            sender(target, text)
        else:
            print(f"[DRYRUN SEND -> {target}] {text}")
        ledger.log_delivery(
            dedupe_key=written.dedupe_key or "",
            message_key=written.message_key,
            target=target,
            status="sent",
            event_id=written.event_id,
            req=written.req,
            reason=None,
        )
    except Exception as exc:  # pragma: no cover - keep broad in integration boundary
        ledger.log_delivery(
            dedupe_key=written.dedupe_key or "",
            message_key=written.message_key,
            target=target,
            status="failed",
            event_id=written.event_id,
            req=written.req,
            reason=str(exc),
        )
        raise

    return written
