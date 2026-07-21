# Task State Machine

The `task_events` table is the append-only event log every task transits. This document
explains the state machine, the four flag columns that ride alongside `state`, and the
invariants the schema enforces.

The full SQL lives in [`status_ledger.sql`](./status_ledger.sql). This file is the prose
companion — what each state *means* and why the flags exist.

## State diagram

```mermaid
stateDiagram-v2
    [*] --> DISPATCHED: enqueue
    DISPATCHED --> ACKED: agent claims
    ACKED --> RECEIVED: agent admits task
    RECEIVED --> RUNNING: work starts
    RUNNING --> WAITING: blocked on child/external
    WAITING --> RUNNING: dependency resolved
    RUNNING --> RESULT: success (terminal)
    RUNNING --> FAILED: error (terminal)
    RUNNING --> CANCELLED: aborted (terminal)
    RECEIVED --> FAILED: pre-run failure (terminal)
    ACKED --> OFFLINE: heartbeat lost
    OFFLINE --> RECOVERED: agent returns
    RECOVERED --> RECEIVED: re-admit
    NOTE --> [*]: bookkeeping annotation (not a transition)
```

Every row in `task_events` carries one `state`. The full enum is enforced by a
`CHECK` constraint:

```sql
CHECK (state IN (
  'DISPATCHED','ACKED','RECEIVED','RUNNING','WAITING','RESULT','FAILED',
  'CANCELLED','OFFLINE','RECOVERED','NOTE'
))
```

`NOTE` is deliberately in the same enum: it lets the ledger record human-readable
annotations (`reason`/`stage` populated, `state='NOTE'`) without inventing a second
event table.

## The four companion flags

`state` alone is not enough to answer operational questions. Four flag columns disambiguate.

### `terminal` — is this a final state?

```sql
terminal INTEGER NOT NULL DEFAULT 0 CHECK (terminal IN (0, 1))
```

`RESULT`, `FAILED`, `CANCELLED` are terminal. Everything else is not.

Why a separate column instead of deriving it from `state`? Because **a state can be
terminal in some cases and not others**. The production ledger recorded `state='FAILED'`
both as terminal (19 + 68 = 87 times) and non-terminal (19 times the failure was a
transient sub-step that did not end the parent task). `terminal` is the authoritative
marker; the snapshot table keys off it:

```sql
SELECT req, current_state FROM task_state_snapshot WHERE terminal = 0;  -- open work
```

### `visible` — should this event surface to the user?

```sql
visible INTEGER NOT NULL DEFAULT 0 CHECK (visible IN (0, 1))
```

Most events are internal bookkeeping (`DISPATCHED`, `ACKED`, a progress `NOTE`) and stay
invisible. A smaller subset (`RUNNING` start, `RESULT` summary) is promoted to visible so
the delivery layer only pushes meaningful transitions to the chat channel. This keeps the
user-facing feed quiet while the ledger stays complete.

### `wait_class` — is a `WAITING` task blocking or background?

```sql
wait_class TEXT CHECK (wait_class IN ('blocking', 'background') OR wait_class IS NULL)
```

A `RUNNING → WAITING` transition can mean two very different things:

- **blocking** — the task cannot make progress until a child agent or external dependency
  returns. The owner is owed a result.
- **background** — the task is waiting on a timer, retry backoff, or low-priority poll. The
  owner is not owed anything right now.

Splitting this into its own column lets the stale-run detector (see
[`docs/reliability-mechanisms.md`](../docs/reliability-mechanisms.md)) apply different
timeouts: blocking waits escalate fast, background waits tolerate long silences.

### `dedupe_key` — idempotency key

```sql
dedupe_key TEXT
```

Stable identifier constructed from the task identity plus the event kind, so that retries
or replays of the same logical event collapse into one ledger row. Indexed separately:

```sql
CREATE INDEX idx_task_events_dedupe_ts ON task_events(dedupe_key, ts);
```

## Scope

```sql
scope TEXT NOT NULL CHECK (scope IN ('task', 'agent', 'channel', 'system'))
```

Whether the event describes a task transition, an agent-level signal (lifecycle,
handoff), a channel-level signal (delivery, read), or a system-level signal (startup,
recovery). Same table, four scopes, one index per access pattern.

## Invariants the schema enforces (and what it deliberately leaves to the app)

Enforced by the database:

1. `state` is one of the 11 enum values. Impossible states are unrepresentable.
2. `terminal` and `visible` are 0 or 1, never NULL, never anything else.
3. `wait_class` is NULL, `blocking`, or `background`. Nothing else.
4. `scope` is one of four values.
5. `event_id` is unique — duplicate inserts fail, which is the foundation of the
   dedupe contract.

Deliberately **not** enforced (left to the application layer):

- That a `RESULT` row implies a prior `RUNNING` row for the same `req`. The ledger is
  append-only and events can arrive out of order under retries; strict ordering is checked
  by the consumer, not the writer.
- That a terminal `state` has `terminal=1`. They usually coincide, but as noted above,
  non-terminal `FAILED` is a legal pattern for sub-step failures inside a larger task.

## Related

- [`queue-and-retry.md`](./queue-and-retry.md) — how tasks enter `DISPATCHED` via the
  priority work queue.
- [`../docs/workflow-pipeline.md`](../docs/workflow-pipeline.md) — how multi-step
  pipelines compose many task lifecycles.
- [`../diagrams/task-state-machine.mmd`](../diagrams/task-state-machine.mmd) — the same
  diagram as a standalone Mermaid source file.
