"""
coordinator_spawn.py

Phase 2: Subagent coordination protocol for the Coordinator.

Extends coordinator_bridge with sessions_spawn integration:
- before spawn: WAITING(subagent:<task_id>)
- on completion: RUNNING(stage=review)
- parent_req / child_req relationship tracking

Usage:
    from runtime.coordinator_spawn import CoordinatorSpawn

    cs = CoordinatorSpawn()
    parent_id = cs.assign_task(to_agent="agent_b", kind="analysis", payload={...})
    child_id = cs.spawn_and_wait(parent_id, agent="agent_b", task="analysis report")
    result = cs.get_child_result(child_id)
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from runtime.coordinator_bridge import (
    CoordinatorBridge, CoordinatorTask, TaskStatus, AGENT_REGISTRY,
    iso_now
)

UTC = timezone.utc


@dataclass
class SubagentSpawn:
    """Record of a subagent spawn."""
    parent_task_id: str
    child_task_id: str
    target_agent: str
    status: str  # SPAWNED, RUNNING, COMPLETED, FAILED
    spawned_at: str
    completed_at: str | None = None


class CoordinatorSpawn(CoordinatorBridge):
    """
    Extends CoordinatorBridge with subagent lifecycle tracking.

    Adds:
    - spawn_and_track(): creates WAITING event before spawn
    - complete_spawn(): creates RUNNING event after completion
    - get_subagent_chain(): get all child tasks for a parent
    """

    def _init_db(self) -> None:
        super()._init_db()
        with self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS subagent_spawns (
                    parent_task_id TEXT NOT NULL,
                    child_task_id TEXT NOT NULL,
                    target_agent TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'SPAWNED',
                    spawned_at TEXT NOT NULL,
                    completed_at TEXT,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (parent_task_id, child_task_id)
                );

                CREATE INDEX IF NOT EXISTS idx_ss_parent
                    ON subagent_spawns(parent_task_id);
                CREATE INDEX IF NOT EXISTS idx_ss_child
                    ON subagent_spawns(child_task_id);
            """)

    def spawn_and_track(
        self,
        parent_task_id: str,
        child_task_id: str,
        target_agent: str,
        task_description: str,
    ) -> None:
        """
        Record a subagent spawn. Call this BEFORE sessions_spawn.

        This writes:
        1. WAITING(subagent:<child_task_id>) to parent task
        2. Spawn record to subagent_spawns table
        """
        now = iso_now()

        self._ensure_task(parent_task_id, to_agent="coordinator", kind="workflow")
        self._ensure_task(
            child_task_id,
            from_agent="coordinator",
            to_agent=target_agent,
            kind="subagent",
            payload={"task_description": task_description},
        )

        # Update parent to WAITING
        self._update_task(parent_task_id,
                          status=TaskStatus.WAITING,
                          last_progress_at=now)
        self._append_event(parent_task_id, "WAITING", "coordinator", {
            "waiting": f"subagent:{child_task_id}",
            "target_agent": target_agent,
            "task_description": task_description,
        })

        # Record spawn
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO subagent_spawns "
                "(parent_task_id, child_task_id, target_agent, status, spawned_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (parent_task_id, child_task_id, target_agent, "SPAWNED", now)
            )
            from datetime import timedelta
            ack_deadline = (datetime.now(UTC) + timedelta(seconds=300)).isoformat()
            # Record assignee for watchdog child_monitor (agent identity fix)
            conn.execute(
                "INSERT INTO coordinator_events "
                "(task_id, event_type, from_agent, detail_json, created_at) "
                "VALUES (?, 'task_assigned', ?, ?, ?)",
                (child_task_id, target_agent,
                 json.dumps({"child_req": child_task_id, "assignee": target_agent, "ack_deadline": ack_deadline}),
                 now)
            )

        # ── Dispatched notification (optional channel integration) ──
        # The production system pushes a "dispatched" notification to the owner via a
        # template notifier + delivery queue. That path depends on modules not published
        # in this showcase (channel credentials, message templates). The hook is kept as
        # a guarded, optional call so the orchestration flow stays readable.
        try:
            from runtime.notify_queue import log_notification  # type: ignore
            log_notification(self.db_path, child_task_id,
                           "CREATED→DISPATCHED", "dispatched", True)
        except Exception as e:
            print(f"Dispatched notify skipped: {e}")

    def complete_spawn(
        self,
        parent_task_id: str,
        child_task_id: str,
        result: dict | None = None,
        success: bool = True,
    ) -> None:
        """
        Mark a subagent as completed. Call this AFTER subagent finishes.

        This writes:
        1. RUNNING(stage=review) to parent task
        2. Completion record to subagent_spawns table
        """
        now = iso_now()

        # Update parent back to RUNNING
        self._update_task(parent_task_id,
                          status=TaskStatus.RUNNING,
                          started_at=now)
        self._append_event(parent_task_id, "RUNNING", "coordinator", {
            "stage": "review",
            "completed_subagent": child_task_id,
            "success": success,
        })

        # Update spawn record
        status = "COMPLETED" if success else "FAILED"
        child_status = TaskStatus.RESULT if success else TaskStatus.FAILED
        self._update_task(
            child_task_id,
            status=child_status,
            finished_at=now,
            result_json=json.dumps(result or {}, ensure_ascii=False, sort_keys=True),
        )
        with self._connect() as conn:
            conn.execute(
                "UPDATE subagent_spawns SET status=?, completed_at=?, result_json=? "
                "WHERE parent_task_id=? AND child_task_id=?",
                (status, now,
                 json.dumps(result or {}, ensure_ascii=False, sort_keys=True),
                 parent_task_id, child_task_id)
            )

    def get_subagent_chain(self, parent_task_id: str) -> list[SubagentSpawn]:
        """Get all subagent spawns for a parent task."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM subagent_spawns WHERE parent_task_id = ? "
                "ORDER BY spawned_at",
                (parent_task_id,)
            ).fetchall()
        return [
            SubagentSpawn(
                parent_task_id=r["parent_task_id"],
                child_task_id=r["child_task_id"],
                target_agent=r["target_agent"],
                status=r["status"],
                spawned_at=r["spawned_at"],
                completed_at=r["completed_at"],
            ) for r in rows
        ]

    def get_pending_spawns(self, *, timeout_sec: int = 600) -> list[SubagentSpawn]:
        """
        Get all spawned but not yet completed subagents.
        Returns list sorted by age (oldest first).
        """
        now = datetime.now(UTC)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM subagent_spawns WHERE status = 'SPAWNED' "
                "ORDER BY spawned_at"
            ).fetchall()

        results = []
        for r in rows:
            spawn = SubagentSpawn(
                parent_task_id=r["parent_task_id"],
                child_task_id=r["child_task_id"],
                target_agent=r["target_agent"],
                status=r["status"],
                spawned_at=r["spawned_at"],
                completed_at=r["completed_at"],
            )
            # Compute age for timeout detection
            try:
                spawned_dt = datetime.fromisoformat(spawn.spawned_at.replace("Z", "+00:00"))
                age_sec = (now - spawned_dt).total_seconds()
                spawn._age_sec = age_sec  # type: ignore[attr-defined]
                spawn._timed_out = age_sec > timeout_sec  # type: ignore[attr-defined]
            except Exception:
                spawn._age_sec = 0  # type: ignore[attr-defined]
                spawn._timed_out = False  # type: ignore[attr-defined]
            results.append(spawn)
        return results

    def get_timed_out_spawns(self, timeout_sec: int = 600) -> list[dict[str, Any]]:
        """
        Get all spawns that exceeded timeout. Returns formatted dicts for alerts.
        """
        pending = self.get_pending_spawns(timeout_sec=timeout_sec)
        timed_out = []
        for spawn in pending:
            if getattr(spawn, '_timed_out', False):
                timed_out.append({
                    "child_task_id": spawn.child_task_id,
                    "parent_task_id": spawn.parent_task_id,
                    "target_agent": spawn.target_agent,
                    "age_sec": int(getattr(spawn, '_age_sec', 0)),
                    "spawned_at": spawn.spawned_at,
                })
        return timed_out

    def check_remote_subagent(
        self,
        child_task_id: str,
        target_agent: str,
    ) -> str | None:
        """
        Check the target agent's ledger for the subagent's status.
        Returns the status or None if not found.
        """
        return self.check_remote_ledger(child_task_id, target_agent)

    def auto_resume_parents(self) -> list[str]:
        """
        Scan all pending spawns and check if children have completed.
        Auto-resume parents whose children are done.

        Returns list of parent_task_ids that were resumed.
        """
        resumed: list[str] = []
        pending = self.get_pending_spawns()

        for spawn in pending:
            child_status = self.check_remote_subagent(
                spawn.child_task_id, spawn.target_agent
            )
            if child_status and child_status in ("RESULT", "FAILED", "CANCELLED"):
                success = child_status == "RESULT"
                self.complete_spawn(
                    spawn.parent_task_id,
                    spawn.child_task_id,
                    result={"remote_status": child_status},
                    success=success,
                )
                resumed.append(spawn.parent_task_id)

        return resumed

    # ── DEGRADED health gate ─────────────────────────────────────────

    def check_agent_available(self, target_agent: str) -> dict[str, Any]:
        """
        Check if an agent is accepting new work.
        Returns {"available": bool, "status": str, "reasons": list}
        """
        try:
            from runtime.agent_health import AgentHealth
            ah = AgentHealth(self.db_path)
            results = ah.check_all()
            for r in results:
                if r["agent"] == target_agent:
                    return {
                        "available": r.get("accept_new_work", True),
                        "status": r["status"],
                        "reasons": r.get("degraded_reasons", []),
                        "agent": target_agent,
                    }
        except Exception as e:
            # If health check fails, assume available (fail-open)
            return {"available": True, "status": "unknown", "reasons": [],
                    "agent": target_agent, "error": str(e)}
        return {"available": True, "status": "unknown", "reasons": [],
                "agent": target_agent}

    def choose_available_agent(
        self,
        preferred: str,
        all_agents: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Try preferred agent first. If DEGRADED, try others.
        If all DEGRADED, return failure with reasons.

        Returns:
          {"agent": str, "available": bool, "fallback": bool, "reasons": list}
        """
        if all_agents is None:
            all_agents = list(AGENT_REGISTRY.keys())

        # Try preferred first
        check = self.check_agent_available(preferred)
        if check["available"]:
            return {"agent": preferred, "available": True,
                    "fallback": False, "reasons": []}

        # Fallback: try other agents
        for agent in all_agents:
            if agent == preferred:
                continue
            check = self.check_agent_available(agent)
            if check["available"]:
                return {"agent": agent, "available": True,
                        "fallback": True, "reasons": [],
                        "original_preferred": preferred}

        # All agents DEGRADED
        all_reasons = {}
        for agent in all_agents:
            check = self.check_agent_available(agent)
            all_reasons[agent] = {
                "status": check["status"],
                "reasons": check["reasons"],
            }
        return {
            "agent": preferred,
            "available": False,
            "fallback": False,
            "reasons": all_reasons,
            "error": "all_agents_degraded",
        }

    # ── Convenience: full lifecycle ────────────────────────────────

    def spawn_full_lifecycle(
        self,
        parent_task_id: str,
        target_agent: str,
        task_description: str,
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        """
        Complete subagent lifecycle with DEGRADED gate:
        1. Check agent health (DEGRADED → try fallback)
        2. Generate child task ID
        3. Record spawn (WAITING)
        4. Returns info for caller to do sessions_spawn

        If agent is DEGRADED, tries fallback agents.
        If all DEGRADED, returns {"error": "all_agents_degraded"}.
        """
        # DEGRADED gate — try preferred, fallback if needed
        route = self.choose_available_agent(target_agent)
        if not route["available"]:
            return {
                "error": "all_agents_degraded",
                "target_agent": target_agent,
                "reasons": route.get("reasons", {}),
                "status": "BLOCKED",
            }
        actual_agent = route["agent"]
        child_task_id = f"child_{datetime.now(UTC).strftime('%Y%m%d-%H%M')}_" + \
                        __import__("uuid").uuid4().hex[:6]

        self.spawn_and_track(
            parent_task_id=parent_task_id,
            child_task_id=child_task_id,
            target_agent=actual_agent,
            task_description=task_description,
        )

        result = {
            "child_task_id": child_task_id,
            "target_agent": actual_agent,
            "session_key": AGENT_REGISTRY[actual_agent]["session_key"],
            "status": "WAITING",
        }
        if route.get("fallback"):
            result["fallback"] = True
            result["original_preferred"] = route.get("original_preferred")
        return result

    def wait_for_child(
        self,
        parent_task_id: str,
        child_task_id: str,
        target_agent: str,
        timeout_sec: int = 120,
        poll_interval: int = 10,
    ) -> bool:
        """
        Blocking wait for child completion by polling remote ledger.
        Returns True if child completed, False if timed out.
        """
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            child_status = self.check_remote_subagent(child_task_id, target_agent)
            if child_status and child_status in ("RESULT", "FAILED", "CANCELLED"):
                success = child_status == "RESULT"
                self.complete_spawn(
                    parent_task_id, child_task_id,
                    result={"remote_status": child_status},
                    success=success,
                )
                return True
            time.sleep(poll_interval)

        # Timeout
        self.complete_spawn(
            parent_task_id, child_task_id,
            result={"remote_status": "TIMEOUT"},
            success=False,
        )
        return False
