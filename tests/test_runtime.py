from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from runtime.ledger import (
    DuplicateTerminalError,
    Ledger,
    ReviewValidationError,
    StatusEvent,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = (ROOT / "schema" / "status_ledger.sql").read_text(encoding="utf-8")
PIPELINE_CONFIG = ROOT / "config" / "pipeline.example.json"
WORKFLOWS_DIR = ROOT / "workflows"


class RuntimeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tempdir.name) / "ledger.db")
        self.ledger = Ledger(self.db_path)
        self.ledger.init_schema(SCHEMA)
        self.previous_pipeline_config = os.environ.get("OPENCLAW_PIPELINE_CONFIG")
        os.environ["OPENCLAW_PIPELINE_CONFIG"] = str(PIPELINE_CONFIG)

    def tearDown(self) -> None:
        if self.previous_pipeline_config is None:
            os.environ.pop("OPENCLAW_PIPELINE_CONFIG", None)
        else:
            os.environ["OPENCLAW_PIPELINE_CONFIG"] = self.previous_pipeline_config
        self.tempdir.cleanup()

    def write(self, state: str, req: str = "task-1", **kwargs) -> StatusEvent:
        return self.ledger.write_event(
            StatusEvent(
                state=state,
                actor=kwargs.pop("actor", "researcher"),
                source="test",
                req=req,
                payload=kwargs.pop("payload", {"pipeline": "showcase-review"}),
                **kwargs,
            )
        )


class LedgerTests(RuntimeTestCase):
    def test_event_updates_snapshot_and_enqueues_dispatch(self) -> None:
        self.write("DISPATCHED")

        with sqlite3.connect(self.db_path) as conn:
            snapshot = conn.execute(
                "SELECT current_state, terminal FROM task_state_snapshot WHERE req='task-1'"
            ).fetchone()
            queued = conn.execute(
                "SELECT action_type, target_agent, status FROM dispatch_queue"
            ).fetchone()

        self.assertEqual(snapshot, ("DISPATCHED", 0))
        self.assertEqual(queued, ("task_dispatch", "researcher", "pending"))

    def test_duplicate_terminal_state_is_rejected(self) -> None:
        self.write("DISPATCHED")
        self.write("RUNNING")
        self.write("RESULT", payload={"pipeline": "showcase-review", "summary": "done"})

        with self.assertRaises(DuplicateTerminalError):
            self.write("RESULT", payload={"pipeline": "showcase-review", "summary": "again"})

    def test_review_result_requires_review_metadata(self) -> None:
        self.write("DISPATCHED")
        self.write("RUNNING")

        with self.assertRaises(ReviewValidationError):
            self.write("RESULT", stage="review", payload={"pipeline": "showcase-review"})


class DispatcherTests(RuntimeTestCase):
    def test_known_dispatch_action_is_processed(self) -> None:
        from runtime import dispatcher

        dispatcher.DB_PATH = self.db_path
        self.write("DISPATCHED")
        result = dispatcher.run_once()

        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT status, dispatch_result FROM dispatch_queue WHERE action_type='task_dispatch'"
            ).fetchone()

        self.assertEqual(result["ok"], 1)
        self.assertEqual(row[0], "done")
        self.assertIn("researcher", row[1])

    def test_unknown_dispatch_action_moves_to_dead_letter(self) -> None:
        from runtime import dispatcher

        dispatcher.DB_PATH = self.db_path
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO dispatch_queue
                (queue_id, source_event_id, task_id, action_type, target_agent, status)
                VALUES ('queue-unknown', 'event-unknown', 'task-unknown',
                        'not_published', 'researcher', 'pending')
                """
            )

        result = dispatcher.run_once()
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT status, last_error FROM dispatch_queue WHERE queue_id='queue-unknown'"
            ).fetchone()

        self.assertEqual(result["failed"], 1)
        self.assertEqual(row[0], "dead_letter")
        self.assertIn("unknown action type", row[1])

    def test_stale_processing_claim_is_recovered(self) -> None:
        from runtime import dispatcher

        dispatcher.DB_PATH = self.db_path
        self.write("DISPATCHED")
        stale = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE dispatch_queue
                SET status='processing', claimed_by='crashed-worker', claimed_at=?
                """,
                (stale,),
            )

        result = dispatcher.run_once()
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT status, claimed_by FROM dispatch_queue"
            ).fetchone()

        self.assertEqual(result["ok"], 1)
        self.assertEqual(row[0], "done")
        self.assertNotEqual(row[1], "crashed-worker")


class CoordinatorTests(RuntimeTestCase):
    def test_subagent_lifecycle_is_recorded(self) -> None:
        from runtime.coordinator_spawn import CoordinatorSpawn

        coordinator = CoordinatorSpawn(self.db_path)
        parent_id = coordinator.assign_task(
            to_agent="coordinator",
            kind="workflow",
            payload={"name": "showcase-review"},
        )
        spawned = coordinator.spawn_full_lifecycle(
            parent_task_id=parent_id,
            target_agent="researcher",
            task_description="collect evidence",
        )
        coordinator.complete_spawn(
            parent_id,
            spawned["child_task_id"],
            result={"summary": "done"},
        )

        chain = coordinator.get_subagent_chain(parent_id)
        self.assertEqual(len(chain), 1)
        self.assertEqual(chain[0].status, "COMPLETED")

    def test_degraded_agent_routes_to_healthy_fallback(self) -> None:
        from runtime.coordinator_spawn import CoordinatorSpawn

        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                """
                INSERT INTO agent_health
                (agent, status, detail_json, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                [
                    ("researcher", "DEGRADED", '{"reasons":["rate_limit"]}', "2026-07-22T00:00:00Z"),
                    ("reviewer", "HEALTHY", "{}", "2026-07-22T00:00:00Z"),
                ],
            )

        route = CoordinatorSpawn(self.db_path).choose_available_agent(
            "researcher",
            ["researcher", "reviewer"],
        )

        self.assertTrue(route["available"])
        self.assertTrue(route["fallback"])
        self.assertEqual(route["agent"], "reviewer")


class WorkflowTests(RuntimeTestCase):
    def test_showcase_workflow_runs_to_completion(self) -> None:
        from runtime import dispatcher
        from runtime.workflow_engine import WorkflowEngine

        dispatcher.DB_PATH = self.db_path
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        engine = WorkflowEngine(conn, db_path=self.db_path, workflows_dir=WORKFLOWS_DIR)

        run_id = engine.start_workflow("showcase-review", {"request": "demo"})
        first = engine.dispatch_next_step(run_id)
        self.assertEqual(first["agent"], "researcher")
        self.assertEqual(dispatcher.run_once()["ok"], 1)

        self.write("RUNNING", req=first["child_task_id"], actor="researcher")
        self.write(
            "RESULT",
            req=first["child_task_id"],
            actor="researcher",
            payload={"pipeline": "showcase-review", "summary": "evidence ready"},
        )
        advanced = engine.on_child_result(first["child_task_id"], "RESULT", "evidence ready")
        self.assertEqual(advanced["step_id"], "review")

        second = engine.dispatch_next_step(run_id)
        self.assertEqual(second["agent"], "reviewer")
        dispatcher.run_once()
        self.write("RUNNING", req=second["child_task_id"], actor="reviewer", stage="review")
        self.write(
            "RESULT",
            req=second["child_task_id"],
            actor="reviewer",
            stage="review",
            payload={
                "pipeline": "showcase-review",
                "summary": "review passed",
                "review_outcome": "PASS",
                "finalized_at": "2026-07-22T00:00:00Z",
            },
        )
        advanced = engine.on_child_result(
            second["child_task_id"],
            "RESULT",
            "review passed",
            {"review_outcome": "PASS"},
        )
        self.assertTrue(advanced["auto_complete"])
        final = engine.auto_advance(run_id)

        self.assertEqual(final["status"], "completed")
        self.assertEqual(engine.get_run_status(run_id)["status"], "completed")


class DemoTests(unittest.TestCase):
    def test_demo_returns_verifiable_summary(self) -> None:
        from runtime.demo import run_demo
        from scripts.ledger_stats import collect_stats

        with tempfile.TemporaryDirectory() as tempdir:
            db_path = Path(tempdir) / "demo.db"
            summary = run_demo(db_path)
            stats = collect_stats(db_path)

        self.assertEqual(summary["workflow_status"], "completed")
        self.assertGreaterEqual(summary["task_events"], 6)
        self.assertGreaterEqual(summary["dispatch_done"], 2)
        self.assertEqual(summary["subagent_completed"], 2)
        self.assertEqual(stats["table_counts"]["task_events"], summary["task_events"])
        self.assertEqual(stats["workflow_statuses"][0]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
