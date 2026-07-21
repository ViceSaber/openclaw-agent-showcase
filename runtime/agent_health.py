"""SQLite-backed health view used by the public coordinator gate."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any


class AgentHealth:
    """Read agent availability from the shared public ledger."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(Path(db_path).resolve())

    def check_all(self) -> list[dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT agent, status, detail_json, updated_at FROM agent_health ORDER BY agent"
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            try:
                detail = json.loads(row["detail_json"] or "{}")
            except json.JSONDecodeError:
                detail = {"parse_error": "invalid detail_json"}
            status = str(row["status"] or "unknown").upper()
            accept_new_work = detail.get(
                "accept_new_work",
                status not in {"DEGRADED", "OFFLINE"},
            )
            results.append(
                {
                    "agent": row["agent"],
                    "status": status,
                    "accept_new_work": bool(accept_new_work),
                    "degraded_reasons": detail.get("reasons", []),
                    "updated_at": row["updated_at"],
                }
            )
        return results
