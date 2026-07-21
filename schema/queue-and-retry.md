# Dispatch Queue — Priority, Retry, and Claim Semantics

`dispatch_queue` is the work queue that sits between "something happened" (a task event)
and "an agent should act on it". This document explains the design choices that make it
survive crashes, retries, and concurrent dispatchers without dropping or duplicating work.

Full SQL: [`status_ledger.sql`](./status_ledger.sql), Group D.

## The row contract

```sql
CREATE TABLE dispatch_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  queue_id TEXT NOT NULL UNIQUE,
  source_event_id TEXT NOT NULL,
  task_id TEXT NOT NULL,
  action_type TEXT NOT NULL,
  target_agent TEXT,
  pipeline TEXT,
  chain_index INTEGER,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending',
  priority INTEGER NOT NULL DEFAULT 100,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3,
  claimed_by TEXT,
  claimed_at TEXT,
  next_retry_at TEXT,
  dispatch_result TEXT,
  notify_result TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL DEFAULT (...),
  updated_at TEXT NOT NULL DEFAULT (...),
  agent_id TEXT
);
```

## Idempotent enqueue — the unique index that prevents duplicate work

```sql
CREATE UNIQUE INDEX uq_dispatch_queue_source_action
  ON dispatch_queue(source_event_id, action_type);
```

This is the single most important line in the table. An event (`source_event_id`) can
produce at most one row of any given `action_type`. If the producer retries, or the event
is replayed, or two dispatchers race to enqueue — the second insert fails silently instead
of double-dispatching the agent.

This is what lets the system be aggressive about retrying event delivery without risking
"the agent ran the same task twice."

## Priority

```sql
priority INTEGER NOT NULL DEFAULT 100,
CREATE INDEX idx_dispatch_queue_status_retry
  ON dispatch_queue(status, next_retry_at, priority, created_at);
```

Lower number = higher priority. The ready-to-run query scans by `status`, then `next_retry_at`
(due now?), then `priority` (most important first), then `created_at` (FIFO tiebreak) — all
from a single index. Default 100; lower values (e.g. 50) mark higher-urgency actions like
failure notifications.

## Retry with capped attempts and backoff

```sql
attempt_count INTEGER NOT NULL DEFAULT 0,
max_attempts INTEGER NOT NULL DEFAULT 3,
next_retry_at TEXT,
```

- `attempt_count` increments each dispatch attempt.
- `max_attempts` is the ceiling — after it, the row moves to `dead_letter` instead of being
  retried again. The production ledger recorded a clean separation between `done` (succeeded)
  and `dead_letter` (exhausted retries), with no zombie rows stuck in `pending` forever.
- `next_retry_at` gates visibility: a row is not eligible for claiming until now ≥
  `next_retry_at`. Backoff is implemented by setting this timestamp into the future on
  failure, not by sleeping.

## Claim semantics (concurrent dispatchers)

```sql
claimed_by TEXT,
claimed_at TEXT,
```

A dispatcher does not *delete* a row when it picks it up. It atomically sets `claimed_by`
(to a dispatcher identifier) and `claimed_at` (to now). This means:

- Two dispatchers cannot both act on the same row — the claim is the lock.
- If a dispatcher crashes mid-work, the claim goes stale (identifiable by an old
  `claimed_at`), and another dispatcher can reclaim. No work is lost to a crash.
- The audit trail (who ran what, when) is preserved in the row itself.

## Pipelines and chain_index

```sql
pipeline TEXT,
chain_index INTEGER,
```

Some tasks are not one-shot — they are steps in a longer pipeline (see
[`../docs/workflow-pipeline.md`](../docs/workflow-pipeline.md)). `pipeline` names the
chain a row belongs to; `chain_index` orders it within the chain. This lets the dispatcher
answer "what is the next step of pipeline X after step N?" without a join against the
workflow tables.

## Action types observed in production

`action_type` is a free-form string, not a CHECK enum — the set grows as new capabilities
are added. The production ledger exercised these categories:

| Category | Example `action_type` | Meaning |
|---|---|---|
| Dispatch | `task_dispatch` | Send a task to an agent to run |
| Notify (success) | `notify_user_result_ready` | Tell the owner a result is available |
| Notify (failure) | `notify_failure` | Tell the owner a task failed |
| Progress | `progress` | In-flight progress signal |
| Workflow control | `dispatch_review_done`, `factor_research_phase2`, `bridge_fix_v2` | Named step transitions inside a pipeline |
| Lifecycle | `cancel`, `answer`, `question` | Auxiliary task control |

The categories are stable; the specific names evolve. Keeping the column free-form avoids
a schema migration every time a new workflow stage is added.

## Why this design over a message broker

The status ledger is SQLite, not RabbitMQ or Kafka. That choice is deliberate for a
single-host multi-agent system:

- **Atomic with the event log.** Enqueue and event-write can be in the same transaction,
  so "the event was recorded" and "the agent was asked to act" cannot diverge.
- **Crash-safe by construction.** The database is the queue. A crash loses nothing that
  was committed; uncommitted work rolls back cleanly.
- **Inspectable.** Any stuck task is a `SELECT` away. No separate tooling to peer into a
  broker's internals.
- **Trivially backup-able.** One file.

The trade-off — no horizontal fan-out beyond one host — is acceptable because the agent
fleet is local and the bottleneck is model latency, not message throughput.

## Related

- [`task-state-machine.md`](./task-state-machine.md) — what happens after a row is
  dispatched (the task enters `DISPATCHED → ACKED → …`).
- [`../docs/reliability-mechanisms.md`](../docs/reliability-mechanisms.md) — how
  `dead_letter`, stale claims, and heartbeat loss are detected and handled.
