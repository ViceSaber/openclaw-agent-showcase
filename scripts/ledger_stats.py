"""Compute reproducible aggregate statistics from a status-ledger database."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
from typing import Any


TABLES = (
    "watchdog_log",
    "task_events",
    "coordinator_events",
    "dispatch_queue",
    "task_state_snapshot",
    "health_checks",
    "workflow_events",
    "workflow_runs",
    "subagent_spawns",
    "delivery_log",
    "coordinator_tasks",
    "agent_health",
)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _grouped(conn: sqlite3.Connection, table: str, columns: str) -> list[dict[str, Any]]:
    if not _table_exists(conn, table):
        return []
    rows = conn.execute(
        f"SELECT {columns}, COUNT(*) AS count FROM {table} GROUP BY {columns} ORDER BY count DESC"
    ).fetchall()
    return [dict(row) for row in rows]


def collect_stats(db_path: str | Path) -> dict[str, Any]:
    path = Path(db_path).resolve()
    if not path.exists():
        raise FileNotFoundError(path)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    table_counts = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in TABLES
        if _table_exists(conn, table)
    }
    result = {
        "database": str(path),
        "table_counts": table_counts,
        "task_states": _grouped(conn, "task_events", "state, terminal"),
        "dispatch_statuses": _grouped(conn, "dispatch_queue", "status"),
        "workflow_statuses": _grouped(conn, "workflow_runs", "status"),
        "subagent_statuses": _grouped(conn, "subagent_spawns", "status"),
    }
    conn.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize an OpenClaw status ledger")
    parser.add_argument("database", type=Path, help="SQLite status-ledger database")
    args = parser.parse_args()
    print(json.dumps(collect_stats(args.database), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
