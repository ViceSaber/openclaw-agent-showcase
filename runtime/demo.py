"""End-to-end local demonstration of the public orchestration runtime."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile

from runtime import dispatcher
from runtime.ledger import Ledger, StatusEvent
from runtime.workflow_engine import WorkflowEngine


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schema" / "status_ledger.sql"
WORKFLOWS_DIR = ROOT / "workflows"


def _write_child_result(
    ledger: Ledger,
    *,
    req: str,
    actor: str,
    stage: str,
    summary: str,
    review: bool = False,
) -> None:
    common = {
        "actor": actor,
        "source": "public_demo",
        "req": req,
        "stage": stage,
    }
    ledger.write_event(
        StatusEvent(
            state="RUNNING",
            payload={"pipeline": "showcase-review"},
            **common,
        )
    )
    payload = {"pipeline": "showcase-review", "summary": summary}
    if review:
        payload.update(
            {
                "review_outcome": "PASS",
                "finalized_at": datetime.now(timezone.utc).isoformat(),
            }
        )
    ledger.write_event(StatusEvent(state="RESULT", payload=payload, **common))


def run_demo(db_path: str | Path) -> dict[str, object]:
    path = Path(db_path).resolve()
    if path.exists():
        raise FileExistsError(f"refusing to overwrite existing demo database: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)

    ledger = Ledger(str(path))
    ledger.init_schema(SCHEMA_PATH.read_text(encoding="utf-8"))

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    engine = WorkflowEngine(conn, db_path=path, workflows_dir=WORKFLOWS_DIR)
    dispatcher.DB_PATH = str(path)

    run_id = engine.start_workflow(
        "showcase-review",
        {"request": "Demonstrate durable multi-agent orchestration."},
    )
    if not run_id:
        raise RuntimeError("showcase-review workflow was not loaded")

    research = engine.dispatch_next_step(run_id)
    if not research:
        raise RuntimeError("research step was not dispatched")
    dispatcher.run_once()
    _write_child_result(
        ledger,
        req=research["child_task_id"],
        actor="researcher",
        stage="research",
        summary="structured evidence ready",
    )
    first_transition = engine.on_child_result(
        research["child_task_id"],
        "RESULT",
        "structured evidence ready",
    )
    if not first_transition or first_transition.get("step_id") != "review":
        raise RuntimeError("workflow did not advance to review")

    review = engine.dispatch_next_step(run_id)
    if not review:
        raise RuntimeError("review step was not dispatched")
    dispatcher.run_once()
    _write_child_result(
        ledger,
        req=review["child_task_id"],
        actor="reviewer",
        stage="review",
        summary="review passed",
        review=True,
    )
    second_transition = engine.on_child_result(
        review["child_task_id"],
        "RESULT",
        "review passed",
        {"review_outcome": "PASS"},
    )
    if not second_transition or not second_transition.get("auto_complete"):
        raise RuntimeError("workflow did not advance to the local notification step")
    engine.auto_advance(run_id)
    dispatcher.run_once()

    workflow = engine.get_run_status(run_id)
    summary = {
        "database": str(path),
        "workflow_run_id": run_id,
        "workflow_status": workflow["status"],
        "task_events": conn.execute("SELECT COUNT(*) FROM task_events").fetchone()[0],
        "dispatch_done": conn.execute(
            "SELECT COUNT(*) FROM dispatch_queue WHERE status='done'"
        ).fetchone()[0],
        "dispatch_dead_letter": conn.execute(
            "SELECT COUNT(*) FROM dispatch_queue WHERE status='dead_letter'"
        ).fetchone()[0],
        "subagent_completed": conn.execute(
            "SELECT COUNT(*) FROM subagent_spawns WHERE status='COMPLETED'"
        ).fetchone()[0],
        "workflow_events": conn.execute(
            "SELECT COUNT(*) FROM workflow_events WHERE run_id=?", (run_id,)
        ).fetchone()[0],
    }
    conn.close()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the public-safe orchestration demo")
    parser.add_argument(
        "--db",
        type=Path,
        help="New SQLite file to create. Existing files are never overwritten.",
    )
    args = parser.parse_args()

    if args.db:
        db_path = args.db
    else:
        handle = tempfile.NamedTemporaryFile(prefix="openclaw-showcase-", suffix=".db", delete=False)
        handle.close()
        db_path = Path(handle.name)
        db_path.unlink()

    print(json.dumps(run_demo(db_path), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
