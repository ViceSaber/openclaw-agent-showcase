#!/usr/bin/env python3
"""
dispatcher.py — Claim-mode dispatcher for dispatch_queue.

Consumes dispatch_queue entries using conditional UPDATE (claim pattern).
Each invocation processes one batch (max 5 items).

Usage:
    python3 runtime/dispatcher.py          # one-shot
    python3 runtime/dispatcher.py --dry-run # claim only, no handlers
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ── Config ───────────────────────────────────────────────────────────────
DB_PATH = os.environ.get("STATUS_LEDGER_DB", str(Path.cwd() / "data" / "status_ledger.db"))
CLAIM_LIMIT = 20       # max candidates to claim per round
PROCESS_LIMIT = 5      # max items to actually process
CLAIM_TIMEOUT_SEC = 300  # stale claim threshold
DISPATCHER_NAME = f"dispatcher_{uuid.uuid4().hex[:8]}"

# Ensure workspace root is on sys.path so runtime.* imports work
_workspace_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _workspace_root not in sys.path:
    sys.path.insert(0, _workspace_root)

BACKOFF_SECONDS = [60, 300, 900]  # 1m → 5m → 15m

# ── Helpers ──────────────────────────────────────────────────────────────

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def get_backoff(attempt_count: int) -> int:
    idx = min(attempt_count - 1, len(BACKOFF_SECONDS) - 1)
    return BACKOFF_SECONDS[max(0, idx)]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def write_heartbeat(conn: sqlite3.Connection, result: str) -> None:
    conn.execute("""
        INSERT INTO dispatcher_heartbeat (dispatcher_name, last_heartbeat, last_run_result, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(dispatcher_name) DO UPDATE SET
          last_heartbeat = excluded.last_heartbeat,
          last_run_result = excluded.last_run_result,
          updated_at = excluded.updated_at
    """, (DISPATCHER_NAME, utc_now(), result, utc_now()))


# ── Claim ────────────────────────────────────────────────────────────────

def claim_batch(conn: sqlite3.Connection, now: str) -> list[sqlite3.Row]:
    """Claim up to PROCESS_LIMIT items using conditional UPDATE."""
    # Compute cutoff in Python to avoid SQLite datetime() format issues
    cutoff_dt = datetime.now(timezone.utc) - timedelta(seconds=CLAIM_TIMEOUT_SEC)
    cutoff = cutoff_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    candidates = conn.execute("""
        SELECT id, queue_id, task_id, action_type, target_agent, payload_json,
               attempt_count, max_attempts
        FROM dispatch_queue
        WHERE (status = 'pending'
               OR (status = 'retry_pending' AND (next_retry_at IS NULL OR next_retry_at <= ?))
               OR (status = 'processing' AND claimed_at IS NOT NULL AND claimed_at <= ?))
          AND action_type NOT IN ('progress', 'question', 'answer', 'cancel')
        ORDER BY priority ASC, created_at ASC
        LIMIT ?
    """, (now, cutoff, CLAIM_LIMIT)).fetchall()

    claimed = []
    for row in candidates:
        affected = conn.execute("""
            UPDATE dispatch_queue
            SET status = 'processing',
                claimed_by = ?,
                claimed_at = ?,
                attempt_count = attempt_count + 1,
                updated_at = ?
            WHERE id = ?
              AND (status = 'pending'
                   OR (status = 'retry_pending' AND (next_retry_at IS NULL OR next_retry_at <= ?))
                   OR (status = 'processing' AND claimed_at IS NOT NULL AND claimed_at <= ?))
        """, (DISPATCHER_NAME, now, now, row["id"], now, cutoff)).rowcount

        if affected == 1:
            conn.commit()  # commit each claim individually
            claimed.append(row)
            if len(claimed) >= PROCESS_LIMIT:
                break

    return claimed


# ── Process ──────────────────────────────────────────────────────────────

def process_item(conn: sqlite3.Connection, row: sqlite3.Row, dry_run: bool = False) -> bool:
    """Route to handler, update status."""
    action_type = row["action_type"]
    queue_id = row["queue_id"]
    attempt = row["attempt_count"] + 1  # already incremented during claim
    max_attempts = row["max_attempts"]
    now = utc_now()

    if dry_run:
        conn.execute("""
            UPDATE dispatch_queue SET status = 'done',
                dispatch_result = 'dry_run',
                updated_at = ? WHERE id = ?
        """, (now, row["id"]))
        conn.commit()
        print(f"  [DRY] {queue_id} → {action_type}")
        return True

    # Resolve handler
    try:
        from runtime.dispatch.registry import resolve
        handler = resolve(action_type)
    except Exception as e:
        _fail(conn, row["id"], f"handler_resolve_error:{e}", permanent=True)
        print(f"  [ERR] {queue_id} → no handler: {e}")
        return False

    # Execute handler
    try:
        result = handler(
            queue_id=queue_id,
            task_id=row["task_id"],
            payload_json=row["payload_json"],
            target_agent=row["target_agent"],
        )
        if not result.succeeded():
            raise RuntimeError(result.failure_detail())
        # Success
        conn.execute("""
            UPDATE dispatch_queue SET status = 'done',
                dispatch_result = ?, notify_result = ?, updated_at = ?
            WHERE id = ?
        """, (result.dispatch_result, result.notify_result, now, row["id"]))
        conn.commit()
        print(f"  [OK]  {queue_id} → {action_type}")
        return True

    except Exception as e:
        # Failure — retry or permanent
        if attempt >= max_attempts:
            _fail(conn, row["id"], str(e), permanent=True)
            print(f"  [FAIL] {queue_id} → {action_type}: {e} (max attempts)")
        else:
            backoff = get_backoff(attempt)
            next_retry = (datetime.now(timezone.utc) + timedelta(seconds=backoff)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            conn.execute("""
                UPDATE dispatch_queue SET status = 'retry_pending',
                    next_retry_at = ?, last_error = ?, updated_at = ?
                WHERE id = ?
            """, (next_retry, str(e)[:500], now, row["id"]))
            conn.commit()
            print(f"  [RETRY] {queue_id} → {action_type}: {e} (retry in {backoff}s)")
        return False


def _fail(conn: sqlite3.Connection, row_id: int, error: str, permanent: bool = False) -> None:
    now = utc_now()
    if permanent:
        conn.execute("""
            UPDATE dispatch_queue SET status = 'dead_letter',
                last_error = ?, updated_at = ?
            WHERE id = ?
        """, (error[:500], now, row_id))
    else:
        conn.execute("""
            UPDATE dispatch_queue SET status = 'failed',
                last_error = ?, updated_at = ?
            WHERE id = ?
        """, (error[:500], now, row_id))
    conn.commit()


# ── Main ─────────────────────────────────────────────────────────────────

def run_once(dry_run: bool = False) -> dict:
    """Run one dispatch cycle. Returns stats."""
    conn = connect()
    now = utc_now()

    # Claim
    claimed = claim_batch(conn, now)

    if not claimed:
        write_heartbeat(conn, "idle")
        conn.commit()
        conn.close()
        return {"claimed": 0, "processed": 0, "ok": 0, "failed": 0}

    print(f"[dispatcher] claimed {len(claimed)} items")

    ok_count = 0
    fail_count = 0
    for row in claimed:
        try:
            if process_item(conn, row, dry_run=dry_run):
                ok_count += 1
            else:
                fail_count += 1
        except Exception as e:
            fail_count += 1
            print(f"  [CRASH] {row['queue_id']}: {e}")

    stats = {
        "claimed": len(claimed),
        "processed": ok_count + fail_count,
        "ok": ok_count,
        "failed": fail_count,
    }

    write_heartbeat(conn, json.dumps(stats))
    conn.commit()
    conn.close()
    return stats


def main():
    parser = argparse.ArgumentParser(description="Dispatcher dispatcher")
    parser.add_argument("--dry-run", action="store_true", help="Claim only, no handler execution")
    parser.add_argument("--loop", action="store_true", help="Run continuously (60s interval)")
    args = parser.parse_args()

    if args.loop:
        print(f"[dispatcher] starting loop dispatcher={DISPATCHER_NAME}")
        while True:
            try:
                stats = run_once(dry_run=args.dry_run)
                if stats["claimed"] > 0:
                    print(f"[dispatcher] cycle done: {stats}")
            except Exception as e:
                print(f"[dispatcher] cycle error: {e}")
            time.sleep(60)
    else:
        stats = run_once(dry_run=args.dry_run)
        if stats["claimed"] > 0:
            print(f"[dispatcher] done: {stats}")


if __name__ == "__main__":
    main()
