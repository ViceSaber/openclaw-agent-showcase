"""Local-only notification audit adapter for the public showcase."""

from __future__ import annotations

import sqlite3


def log_notification(
    db_path: str,
    task_id: str,
    transition: str,
    message_key: str,
    succeeded: bool,
) -> None:
    """Record a notification outcome without contacting an external channel."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO delivery_log
            (dedupe_key, message_key, target, status, req, reason)
            VALUES (?, ?, 'public-demo-local', ?, ?, ?)
            """,
            (
                f"public-demo:{task_id}:{transition}:{message_key}",
                message_key,
                "sent" if succeeded else "failed",
                task_id,
                transition,
            ),
        )
