"""
Workflow Engine — automated workflow progression for Coordinator.

Reads workflow definitions from YAML, tracks state in workflow_runs table,
and auto-advances steps when child tasks complete.
"""
import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

UTC = timezone.utc

WORKFLOWS_DIR = Path(__file__).parent.parent / "workflows"
UNIFIED_LEDGER = str(Path.cwd() / "data" / "status_ledger.db")


def connect(db_path: str = UNIFIED_LEDGER) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_workflow_tables(conn: sqlite3.Connection):
    """Create workflow tracking tables."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS workflow_runs (
            run_id TEXT PRIMARY KEY,
            workflow_name TEXT NOT NULL,
            current_step TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            context_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wf_runs_status ON workflow_runs(status);

        CREATE TABLE IF NOT EXISTS workflow_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            step_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            detail_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wf_events_run ON workflow_events(run_id);
    """)
    conn.commit()


class WorkflowEngine:
    """Manages workflow definitions and auto-progression."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        db_path: str | os.PathLike[str] | None = None,
        workflows_dir: str | os.PathLike[str] | None = None,
    ):
        self.conn = conn
        # Ensure row_factory is set (sqlite3.Row) so dict-style column access works
        conn.row_factory = sqlite3.Row
        database_row = conn.execute("PRAGMA database_list").fetchone()
        inferred_db_path = database_row[2] if database_row and database_row[2] else UNIFIED_LEDGER
        self.db_path = str(Path(db_path or inferred_db_path).resolve())
        self.workflows_dir = Path(workflows_dir or os.environ.get("OPENCLAW_WORKFLOWS_DIR", WORKFLOWS_DIR))
        self.workflows = self._load_definitions()
        init_workflow_tables(conn)

    def _load_definitions(self) -> dict:
        """Load all workflow YAML files.

        Stores each workflow by its 'name' key.
        Normalizes step fields: actor→agent, on_result→on_complete.
        """
        workflows = {}
        for yaml_file in self.workflows_dir.glob("*.yaml"):
            try:
                with open(yaml_file) as f:
                    data = yaml.safe_load(f)
                if not data:
                    continue
                wf_name = data.get("name", yaml_file.stem)
                # Normalize step keys to match engine expectations
                for step in data.get("steps", []):
                    if "actor" in step and "agent" not in step:
                        step["agent"] = step.pop("actor")
                    if "description" in step and "action" not in step:
                        step["action"] = step.pop("description")
                    if "on_result" in step and "on_complete" not in step:
                        step["on_complete"] = step.pop("on_result")
                    if "on_failed" in step and "on_fail" not in step:
                        step["on_fail"] = step.pop("on_failed")
                workflows[wf_name] = data
                log.info("Loaded workflow '%s' from %s (%d steps)",
                         wf_name, yaml_file.name, len(data.get("steps", [])))
            except Exception as e:
                log.error("Failed to load %s: %s", yaml_file, e)
        return workflows

    def start_workflow(self, workflow_name: str, context: dict = None) -> str | None:
        """Start a new workflow run. Returns run_id."""
        wf = self.workflows.get(workflow_name)
        if not wf:
            log.error("Unknown workflow: %s", workflow_name)
            return None

        run_id = f"wf_{uuid.uuid4().hex[:12]}"
        now = datetime.now(UTC).isoformat()
        first_step = wf["steps"][0]["id"]

        self.conn.execute(
            """INSERT INTO workflow_runs
               (run_id, workflow_name, current_step, status, context_json, created_at, updated_at)
               VALUES (?, ?, ?, 'active', ?, ?, ?)""",
            (run_id, workflow_name, first_step,
             json.dumps(context or {}, ensure_ascii=False), now, now),
        )
        self.conn.commit()

        self._log_event(run_id, first_step, "started", {"workflow": workflow_name})
        log.info("Workflow started: %s → %s (run_id=%s)", workflow_name, first_step, run_id)
        return run_id

    def on_child_result(self, child_req: str, result_state: str, summary: str = "",
                         context_updates: dict = None) -> dict | None:
        """Called when a child task completes. Advances workflow if matched.

        Args:
            child_req: the child task_id that completed
            result_state: RESULT or FAILED
            summary: result summary
            context_updates: optional key-value pairs to merge into workflow context
                            e.g. {"review_outcome": "CHANGES_REQUESTED"}

        Returns:
            dict with next step info if workflow advanced: {step_id, agent, action, run_id}
            None if no workflow matched or workflow completed
        """
        # Find active workflows where current step's expected child matches
        active = self.conn.execute(
            "SELECT * FROM workflow_runs WHERE status = 'active'"
        ).fetchall()

        for run in active:
            wf = self.workflows.get(run["workflow_name"])
            if not wf:
                continue

            context = json.loads(run["context_json"] or "{}")
            current_step_id = run["current_step"]

            # Check if this child matches
            expected_child = context.get("current_child_req")
            if expected_child != child_req:
                continue

            try:
                from runtime.coordinator_spawn import CoordinatorSpawn

                CoordinatorSpawn(self.db_path).complete_spawn(
                    run["run_id"],
                    child_req,
                    result={"state": result_state, "summary": summary},
                    success=result_state == "RESULT",
                )
            except Exception as exc:
                log.warning("Could not close coordinator spawn %s: %s", child_req, exc)

            log.info("Workflow %s: step %s completed (%s)",
                     run["workflow_name"], current_step_id, result_state)

            # Update context with result
            context["last_result"] = result_state
            context["last_summary"] = summary
            context["current_child_req"] = None  # consumed

            # Merge caller-provided context updates (e.g. review_outcome)
            if context_updates:
                context.update(context_updates)

            if result_state == "FAILED":
                # Check if current step has an on_fail transition
                current_step_def = None
                for s in wf["steps"]:
                    if s["id"] == current_step_id:
                        current_step_def = s
                        break
                if current_step_def and current_step_def.get("on_fail"):
                    # on_fail transition exists — don't fail the whole workflow,
                    # fall through to normal step advancement (with result_state=FAILED)
                    pass
                else:
                    self._fail_run(run["run_id"], f"Step {current_step_id} failed: {summary}")
                    return {"run_id": run["run_id"], "status": "failed", "step_id": current_step_id}

            # Find current step definition
            current_step = None
            for s in wf["steps"]:
                if s["id"] == current_step_id:
                    current_step = s
                    break

            # Find next step
            next_step = self._find_next_step(wf, current_step_id, context, result_state)

            if next_step:
                # Advance to next step
                self.conn.execute(
                    """UPDATE workflow_runs
                       SET current_step=?, context_json=?, updated_at=?
                       WHERE run_id=?""",
                    (next_step["id"], json.dumps(context, ensure_ascii=False),
                     datetime.now(UTC).isoformat(), run["run_id"]),
                )
                self.conn.commit()
                self._log_event(run["run_id"], next_step["id"], "advanced",
                                {"from": current_step_id, "agent": next_step.get("agent")})
                log.info("Workflow %s advanced: %s → %s (agent=%s)",
                         run["workflow_name"], current_step_id, next_step["id"], next_step.get("agent"))

                # ── Step transition notification (optional channel integration) ──
                # The production system pushes a step-transition notification to the owner
                # via a template notifier + delivery queue. That path depends on modules
                # not published in this showcase (channel credentials, message templates).
                # The hook is kept as a guarded, optional call so the flow stays readable.
                try:
                    from runtime.notify_queue import log_notification  # type: ignore
                    log_notification(
                        self.db_path, child_req,
                        f"{current_step_id}->{next_step['id']}",
                        "conditional_pass_next", True)
                except Exception as e:
                    log.warning(f"conditional_pass_next notify skipped: {e}")

                return {
                    "run_id": run["run_id"],
                    "workflow": run["workflow_name"],
                    "status": "advanced",
                    "step_id": next_step["id"],
                    "agent": next_step.get("agent"),
                    "action": next_step.get("action", ""),
                    "auto_complete": next_step.get("agent") == "none",
                }
            else:
                # Workflow complete
                self.conn.execute(
                    "UPDATE workflow_runs SET status='completed', updated_at=? WHERE run_id=?",
                    (datetime.now(UTC).isoformat(), run["run_id"]),
                )
                self.conn.commit()
                self._log_event(run["run_id"], current_step_id, "completed", {})
                log.info("Workflow %s completed", run["workflow_name"])

                # Notify if configured
                if current_step and current_step.get("notify_on_complete"):
                    self._notify_complete(run, context)

                return {"run_id": run["run_id"], "status": "completed", "step_id": current_step_id}

        return None

    def _find_next_step(self, wf: dict, current_id: str, context: dict, result_state: str = "RESULT") -> dict | None:
        """Find the next step after current_id, following on_complete/on_fail transitions.

        Uses step['on_complete'] for RESULT, step['on_fail'] for FAILED.
        Falls back to sequential ordering if no transition specified.
        """
        steps_by_id = {s["id"]: s for s in wf["steps"]}
        current = steps_by_id.get(current_id)
        if not current:
            return None

        # Try explicit transition from YAML
        if result_state == "RESULT":
            next_id = current.get("on_complete")
        else:
            next_id = current.get("on_fail")

        if next_id and next_id in steps_by_id:
            return steps_by_id[next_id]

        # Fallback: sequential next step in list
        steps = wf["steps"]
        found_current = False
        for step in steps:
            if found_current:
                return step
            if step["id"] == current_id:
                found_current = True

        return None

    def _eval_condition(self, condition: str, context: dict) -> bool:
        """Evaluate a simple condition string."""
        # Simple condition evaluation
        if "==" in condition:
            key, val = condition.split("==", 1)
            key = key.strip()
            val = val.strip().strip("'\"")
            return str(context.get(key, "")).upper() == val.upper()
        return True

    def _complete_run(self, run: dict, context: dict):
        """Mark workflow run as complete and notify."""
        self.conn.execute(
            "UPDATE workflow_runs SET status='completed', updated_at=? WHERE run_id=?",
            (datetime.now(UTC).isoformat(), run["run_id"]),
        )
        self.conn.commit()
        self._log_event(run["run_id"], run["current_step"], "completed", {})
        log.info("Workflow %s completed", run["workflow_name"])

        # Notify if configured
        wf = self.workflows.get(run["workflow_name"], {})
        for step in wf.get("steps", []):
            if step.get("notify_on_complete"):
                self._notify_complete(run, context)
                break

    def auto_advance(self, run_id: str) -> dict | None:
        """Auto-advance through steps that have agent=none (no child dispatched).

        Call this after on_child_result() returns auto_complete=true.
        Returns final status dict.
        """
        while True:
            row = self.conn.execute(
                "SELECT * FROM workflow_runs WHERE run_id = ? AND status = 'active'",
                (run_id,),
            ).fetchone()
            if not row:
                return {"status": "completed"}

            wf = self.workflows.get(row["workflow_name"])
            if not wf:
                return {"status": "error", "reason": "workflow not found"}

            context = json.loads(row["context_json"] or "{}")
            current_step_id = row["current_step"]

            # Find current step
            current_step = None
            for s in wf["steps"]:
                if s["id"] == current_step_id:
                    current_step = s
                    break

            # If current step needs a child task, dispatch it
            if current_step and current_step.get("agent") != "none":
                dispatched = self.dispatch_next_step(run_id)
                if dispatched:
                    log.info("Workflow %s: auto-dispatched step %s → %s",
                             row["workflow_name"], current_step_id, dispatched["agent"])
                    return {"status": "dispatched", "step_id": current_step_id,
                            "agent": current_step.get("agent"),
                            "child_task_id": dispatched["child_task_id"]}
                else:
                    log.error("Workflow %s: dispatch_next_step failed for step %s",
                             row["workflow_name"], current_step_id)
                    return {"status": "dispatch_error", "step_id": current_step_id,
                            "agent": current_step.get("agent")}

            # Auto-complete this step (agent=none), find next
            next_step = self._find_next_step(wf, current_step_id, context)
            if next_step:
                self.conn.execute(
                    """UPDATE workflow_runs
                       SET current_step=?, updated_at=?
                       WHERE run_id=?""",
                    (next_step["id"], datetime.now(UTC).isoformat(), run_id),
                )
                self.conn.commit()
                self._log_event(run_id, next_step["id"], "advanced",
                                {"from": current_step_id, "agent": next_step.get("agent")})
                log.info("Auto-advanced: %s → %s", current_step_id, next_step["id"])
            else:
                # No more steps
                self._complete_run(dict(row), context)
                return {"status": "completed", "step_id": current_step_id}

    def _fail_run(self, run_id: str, reason: str):
        """Mark workflow run as failed."""
        self.conn.execute(
            "UPDATE workflow_runs SET status='failed', updated_at=? WHERE run_id=?",
            (datetime.now(UTC).isoformat(), run_id),
        )
        self.conn.commit()
        self._log_event(run_id, "", "failed", {"reason": reason})

    def _notify_complete(self, run: dict, context: dict):
        """Send completion notification via the channel integration.

        The production system resolves channel credentials (token, chat id) from a
        dispatch module not published in this showcase and pushes a templated closeout
        message. Here we keep the hook so the orchestration flow stays readable; the
        actual send is a no-op when the channel module is absent.
        """
        try:
            from runtime.dispatch.base import load_bot_token, load_chat_id  # type: ignore
            token = os.environ.get("WORKFLOW_NOTIFY_TOKEN", "") or load_bot_token("account")
            chat_id = os.environ.get("WORKFLOW_NOTIFY_CHAT", "") or load_chat_id("account")
            if not token or not chat_id:
                log.debug("Channel not configured, skipping completion notification")
                return
            from runtime.template_notifier import TemplateNotifier  # type: ignore
            tn = TemplateNotifier(token, chat_id)
            tn.closeout(run["run_id"], f"{run['workflow_name']} done", success=True)
        except Exception as e:
            log.error("Notify failed: %s", e)

    def _log_event(self, run_id: str, step_id: str, event_type: str, detail: dict):
        """Write workflow event."""
        self.conn.execute(
            """INSERT INTO workflow_events
               (run_id, step_id, event_type, detail_json, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (run_id, step_id, event_type, json.dumps(detail, ensure_ascii=False),
             datetime.now(UTC).isoformat()),
        )
        self.conn.commit()

    def dispatch_next_step(self, run_id: str) -> dict | None:
        """After workflow advances, dispatch the next step as a child task.

        Uses CoordinatorSpawn to create the child task, then registers it
        with set_current_child.

        Returns:
            dict with {child_task_id, agent, session_key, action} or None
        """
        row = self.conn.execute(
            "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if not row or row["status"] != "active":
            return None

        wf = self.workflows.get(row["workflow_name"])
        if not wf:
            return None

        # Find current step
        current_step = None
        for s in wf["steps"]:
            if s["id"] == row["current_step"]:
                current_step = s
                break

        if not current_step:
            return None

        agent = current_step.get("agent")
        if not agent or agent == "none":
            return None

        # Use CoordinatorSpawn to create child task
        try:
            from runtime.coordinator_spawn import CoordinatorSpawn
            cs = CoordinatorSpawn(self.db_path)
            result = cs.spawn_full_lifecycle(
                parent_task_id=run_id,
                target_agent=agent,
                task_description=current_step.get("action", ""),
            )

            if result.get("error"):
                log.error("Dispatch failed: %s", result["error"])
                return None

            child_task_id = result["child_task_id"]

            # Register child in workflow context (critical: on_child_result matches on this)
            self.set_current_child(run_id, child_task_id)

            from runtime.ledger import Ledger, StatusEvent

            Ledger(self.db_path).write_event(
                StatusEvent(
                    state="DISPATCHED",
                    actor=agent,
                    source="workflow_engine",
                    req=child_task_id,
                    parent_req=run_id,
                    stage=current_step["id"],
                    payload={
                        "pipeline": row["workflow_name"],
                        "workflow_run_id": run_id,
                        "action": current_step.get("action", ""),
                    },
                )
            )

            log.info("Workflow %s: dispatched step %s → %s (child=%s)",
                     row["workflow_name"], row["current_step"], agent, child_task_id)

            return {
                "child_task_id": child_task_id,
                "agent": agent,
                "session_key": result.get("session_key"),
                "action": current_step.get("action", ""),
                "step_id": row["current_step"],
            }
        except Exception as e:
            log.error("Dispatch error: %s", e)
            return None

    def set_current_child(self, run_id: str, child_req: str):
        """Register the child task ID for the current workflow step.

        Call this after spawning a child task for a workflow step.
        The workflow engine will match on_child_result against this ID.
        """
        row = self.conn.execute(
            "SELECT context_json FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if not row:
            log.warning("Workflow run not found: %s", run_id)
            return

        context = json.loads(row["context_json"] or "{}")
        context["current_child_req"] = child_req
        self.conn.execute(
            "UPDATE workflow_runs SET context_json=?, updated_at=? WHERE run_id=?",
            (json.dumps(context, ensure_ascii=False), datetime.now(UTC).isoformat(), run_id),
        )
        self.conn.commit()
        log.info("Workflow %s: set current_child=%s", run_id, child_req)

    def get_active_runs(self) -> list[dict]:
        """Get all active workflow runs."""
        rows = self.conn.execute(
            "SELECT * FROM workflow_runs WHERE status = 'active' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def reconcile_active_runs(
        self,
        *,
        apply: bool = False,
        ack_timeout_seconds: int = 300,
        execution_timeout_seconds: int = 86400,
        recovery_window_seconds: int = 604800,
    ) -> list[dict]:
        """Repair active runs whose child state and workflow state diverged."""
        now = datetime.now(UTC)
        actions: list[dict] = []

        for run in self.get_active_runs():
            run_updated = datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00"))
            run_age = max(0, (now - run_updated).total_seconds())
            context = json.loads(run.get("context_json") or "{}")
            child_req = context.get("current_child_req")
            if not child_req:
                if run_age <= ack_timeout_seconds:
                    continue
                action = {"run_id": run["run_id"], "action": "orphaned_context"}
                actions.append(action)
                if apply:
                    self._fail_run(run["run_id"], "Active workflow has no current_child_req")
                continue

            snapshot = self.conn.execute(
                """SELECT current_state, terminal, final_state, actor, last_event_ts
                   FROM task_state_snapshot WHERE req=?""",
                (child_req,),
            ).fetchone()
            if not snapshot:
                action = {"run_id": run["run_id"], "child_req": child_req,
                          "action": "missing_child_state"}
                actions.append(action)
                if apply:
                    self._fail_run(run["run_id"], f"Missing child state: {child_req}")
                continue

            state = snapshot["current_state"]
            last_ts = datetime.fromisoformat(snapshot["last_event_ts"].replace("Z", "+00:00"))
            age = max(0, (now - last_ts).total_seconds())

            if snapshot["terminal"]:
                result_state = snapshot["final_state"] or state
                if run_age > recovery_window_seconds:
                    actions.append({"run_id": run["run_id"], "child_req": child_req,
                                    "action": "fail_stale_terminal", "state": result_state})
                    if apply:
                        self._fail_run(run["run_id"],
                                       f"Terminal child was not consumed within recovery window: {child_req}")
                    continue
                action = {"run_id": run["run_id"], "child_req": child_req,
                          "action": "advance_terminal", "state": result_state}
                actions.append(action)
                if apply:
                    result = self.on_child_result(child_req, result_state)
                    if result and result.get("status") == "advanced":
                        if result.get("auto_complete"):
                            self.auto_advance(result["run_id"])
                        else:
                            self.dispatch_next_step(result["run_id"])
                continue

            if state == "DISPATCHED" and age > ack_timeout_seconds:
                dispatch_rows = self.conn.execute(
                    """SELECT status FROM dispatch_queue
                       WHERE task_id=? AND action_type='task_dispatch'
                       ORDER BY id DESC""",
                    (child_req,),
                ).fetchall()
                dispatch_count = len(dispatch_rows)
                if dispatch_rows and dispatch_rows[0]["status"] in ("pending", "processing", "retry_pending"):
                    actions.append({"run_id": run["run_id"], "child_req": child_req,
                                    "action": "wait_active_dispatch",
                                    "queue_status": dispatch_rows[0]["status"]})
                    continue
                action_name = "retry_ack_timeout" if dispatch_count < 2 else "fail_ack_timeout"
                actions.append({"run_id": run["run_id"], "child_req": child_req,
                                "action": action_name, "age_seconds": int(age)})
                if apply and dispatch_count < 2:
                    self._enqueue_task_dispatch(
                        child_req,
                        snapshot["actor"],
                        {"reason": f"ACK timeout retry for workflow {run['run_id']}"},
                    )
                    self._log_event(
                        run["run_id"],
                        run["current_step"],
                        "ack_timeout_retry",
                        {"child_req": child_req},
                    )
                elif apply:
                    self._fail_run(run["run_id"], f"ACK timeout after retry: {child_req}")
                continue

            if state in ("ACKED", "RECEIVED", "RUNNING", "WAITING") and age > execution_timeout_seconds:
                actions.append({"run_id": run["run_id"], "child_req": child_req,
                                "action": "fail_execution_timeout", "age_seconds": int(age)})
                if apply:
                    self._fail_run(run["run_id"], f"Execution timeout: {child_req}")

        return actions

    def _enqueue_task_dispatch(
        self,
        task_id: str,
        target_agent: str,
        payload: dict[str, Any],
    ) -> None:
        """Insert a public-safe local dispatch row without private channel code."""
        event_id = f"retry_{uuid.uuid4().hex}"
        now = datetime.now(UTC).isoformat()
        self.conn.execute(
            """
            INSERT INTO dispatch_queue
            (queue_id, source_event_id, task_id, action_type, target_agent,
             payload_json, status, created_at, updated_at)
            VALUES (?, ?, ?, 'task_dispatch', ?, ?, 'pending', ?, ?)
            """,
            (
                f"disp_{event_id}_task_dispatch",
                event_id,
                task_id,
                target_agent,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                now,
                now,
            ),
        )
        self.conn.commit()

    def get_run_status(self, run_id: str) -> dict | None:
        """Get status of a specific workflow run."""
        row = self.conn.execute(
            "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if not row:
            return None

        result = dict(row)
        # Get events
        events = self.conn.execute(
            "SELECT * FROM workflow_events WHERE run_id = ? ORDER BY created_at",
            (run_id,),
        ).fetchall()
        result["events"] = [dict(e) for e in events]
        return result
