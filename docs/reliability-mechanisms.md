# Reliability Mechanisms

A system that runs agents unattended has to fail well. This document describes the
mechanisms in the OpenClaw status ledger that detect and recover from the failure modes
that actually showed up in production: tasks stuck in `RUNNING` forever, agents that go
silent, dispatch rows that exhaust their retries, and runs that never reach their
terminal step.

These are not theoretical — each one below is backed by a table that recorded it
happening. See [`operational-stats.md`](./operational-stats.md) for the volumes.

## 1. Stale-running detection

A task that enters `RUNNING` but never reaches `RESULT` or `FAILED` is the most common
silent failure in agent systems. The model call hung, the agent process was killed, the
network ate the response — whatever the cause, the ledger row just sits there.

The heartbeat health check scans for these:

> `stale_running: RUNNING since <ts> UTC (>6h), auto-failed by heartbeat health check`

When a task has been in `RUNNING` longer than the configured threshold, the health check
writes a synthetic `FAILED` event with that reason and pushes a `notify_failure` action
onto the dispatch queue. The owner is told; the task stops counting as open work.

`wait_class` (see [`../schema/task-state-machine.md`](../schema/task-state-machine.md))
modulates the threshold: a `blocking` wait escalates fast; a `background` wait is allowed
to sit longer. One mechanism, two policies, keyed off a column the task already carries.

## 2. The watchdog table

```sql
CREATE TABLE watchdog_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL DEFAULT '',
  source_id TEXT NOT NULL DEFAULT '',
  detail_json TEXT DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (...),
  closeout_status TEXT DEFAULT 'pending'
);
```

`watchdog_log` is the long-running heartbeat sink. A watchdog process appends rows on a
schedule; the presence of fresh rows for a `source` is proof the watchdog is alive.
`closeout_status` lets each watchdog entry be marked `cleaned` once whatever it flagged
has been resolved, so the table doubles as a low-fi issue tracker.

The production ledger holds tens of thousands of watchdog rows over the active window —
the volume itself is the signal that the mechanism ran continuously rather than as a
one-off demo.

## 3. Cross-agent health monitoring

```sql
CREATE TABLE agent_health (
  agent TEXT PRIMARY KEY,
  last_heartbeat TEXT,
  last_ledger_activity TEXT,
  active_tasks INTEGER DEFAULT 0,
  status TEXT DEFAULT 'unknown',
  detail_json TEXT DEFAULT '{}',
  updated_at TEXT NOT NULL
);
```

Each agent reports its last heartbeat, last ledger activity, and current active-task
count. A monitor reads this table and raises when something like this happens:

> "Found anomaly: bot-A, bot-B, and the primary agent all have no recent runs; dedupe
> rules did not fire; configuration needs review."

That is a real dispatch payload shape from the production ledger (agent identifiers
redacted here). The point is that health is monitored **across the fleet**, not per-agent
in isolation — a single agent going quiet might be fine; all of them going quiet at once
is a system problem and is escalated as such.

## 4. Dispatcher heartbeats

```sql
CREATE TABLE dispatcher_heartbeat (
  dispatcher_name TEXT PRIMARY KEY,
  last_heartbeat TEXT NOT NULL,
  last_run_result TEXT,
  updated_at TEXT NOT NULL DEFAULT (...)
);
```

Separate from agent health: the *dispatcher* itself (the loop that claims and runs
dispatch-queue rows) writes a heartbeat on every cycle. If `last_heartbeat` goes stale,
the dispatcher is hung, not just the agents it feeds. This distinguishes "no work to do"
from "the thing that does work is dead."

## 5. Dead-letter on retry exhaustion

```sql
-- in dispatch_queue:
attempt_count INTEGER NOT NULL DEFAULT 0,
max_attempts INTEGER NOT NULL DEFAULT 3,
status TEXT NOT NULL DEFAULT 'pending',  -- → 'done' | 'dead_letter' | ...
```

When `attempt_count` reaches `max_attempts`, the row moves to `dead_letter` instead of
being retried again. Dead-letter rows are not deleted — they stay queryable, carrying
`last_error`, so a human (or a later run) can decide whether to re-enqueue, fix, or
ignore.

The production ledger shows a clean split: rows that succeeded ended `done`; rows that
gave up ended `dead_letter`. No rows rot in `pending` indefinitely, because the retry
loop always resolves them one way or the other.

## 6. Claim recovery

```sql
-- in dispatch_queue:
claimed_by TEXT,
claimed_at TEXT,
```

A dispatcher that picks up a row sets `claimed_by` and `claimed_at` rather than deleting
it. If that dispatcher crashes before completing the work, the claim goes stale
(identifiable by `claimed_at` being old relative to now), and another dispatcher can
reclaim. This is the same row, not a re-enqueue — so the unique-index idempotency is
preserved and the work is not duplicated.

## 7. Atomic writes and crash safety

The status ledger is a single SQLite file. Two properties follow:

- **Enqueue and event-log share a transaction.** "The event happened" and "the agent was
  asked to act" commit together. A crash between them is impossible.
- **The file is the backup target.** One file to copy, one file to restore. No broker
  state to reconcile, no WAL segments to replay by hand.

SQLite's own crash safety (rollback journal or WAL) handles the storage layer; the
application layer relies on the "commit means durable" contract.

## 8. Deduped delivery

```sql
CREATE TABLE delivery_log (
  ...
  dedupe_key TEXT NOT NULL,
  message_key TEXT,
  status TEXT NOT NULL CHECK (status IN ('sent', 'skipped', 'failed')),
  ...
);
CREATE INDEX idx_delivery_log_dedupe_target_ts ON delivery_log(dedupe_key, target, sent_at DESC);
```

The delivery layer records every send attempt keyed by `dedupe_key` + `target`. Before
delivering, it checks this log; if a matching delivery was already sent within the
window, the new attempt is recorded as `skipped` instead of `sent`. The user never gets
the same result twice because the agent retried.

## What is deliberately not here

- **No automatic agent restart.** The ledger detects that an agent is offline; restarting
  it is the host's job (launchd, systemd, a supervisor script). Keeping the ledger out of
  the process-management business means it stays crash-safe as a single file.
- **No distributed consensus.** This is a single-host system. The "claim" semantics
  protect against dispatcher crashes, not against multi-writer races across hosts — which
  is fine, because there is one host.
- **No schema-level workflow validity.** The orchestrator decides step transitions (see
  [`workflow-pipeline.md`](./workflow-pipeline.md)); the ledger records them faithfully
  but does not prevent illegal ones. The trust boundary is the orchestrator process.

## Related

- [`../schema/queue-and-retry.md`](../schema/queue-and-retry.md) — the queue whose retries
  and claims these mechanisms protect.
- [`../schema/task-state-machine.md`](../schema/task-state-machine.md) — the states these
  mechanisms observe and synthesize transitions for.
- [`operational-stats.md`](./operational-stats.md) — how often each of these actually
  fired.
