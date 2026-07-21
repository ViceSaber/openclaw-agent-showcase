# Workflow Pipeline — Multi-Step Agent Orchestration

A single user request sometimes needs more than one agent turn. The workflow layer
composes those turns into a named, step-tracked pipeline: a parent run advances through
ordered steps, each step may spawn a child task on a sub-agent, and the run finishes when
its terminal step is reached.

This document covers the three tables that implement it (`workflow_runs`,
`workflow_events`, `subagent_spawns`) and the step lifecycle observed in production.

Full SQL: [`../schema/status_ledger.sql`](../schema/status_ledger.sql), Group B and Group C.

## The three tables

### `workflow_runs` — one row per pipeline execution

```sql
CREATE TABLE workflow_runs (
  run_id TEXT PRIMARY KEY,
  workflow_name TEXT NOT NULL,
  current_step TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  context_json TEXT DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

- `workflow_name` — which pipeline definition this run is an instance of (e.g.
  `code_review`, `engineering_task`). The set of names grew over time; the schema does
  not constrain them.
- `current_step` — the step the run is sitting at. Advance means updating this column and
  appending a `workflow_events` row.
- `status` — `active`, `completed`, or `failed`.
- `context_json` — carried-forward state between steps (the triggering reason, the current
  child task id, the last result summary).

### `workflow_events` — the append-only step log

```sql
CREATE TABLE workflow_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  step_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  detail_json TEXT DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX idx_wf_events_run ON workflow_events(run_id);
```

Every step transition is recorded here. `workflow_runs` is the mutable current-state
pointer; `workflow_events` is the immutable history. You can reconstruct any run by
reading its events in order.

### `subagent_spawns` — parent-to-child delegation

```sql
CREATE TABLE subagent_spawns (
  parent_task_id TEXT NOT NULL,
  child_task_id TEXT NOT NULL,
  target_agent TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'SPAWNED',
  spawned_at TEXT NOT NULL,
  completed_at TEXT,
  result_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (parent_task_id, child_task_id)
);
```

This is the link between the orchestrator and the workers. A workflow step that needs a
sub-agent records a spawn here; the row transitions `SPAWNED → COMPLETED` (or `FAILED`)
when the child reports back. The composite primary key prevents double-spawning the same
child for the same parent.

## Step lifecycle observed in production

The `current_step` values recorded across all runs resolve to this set:

| Step | Role |
|---|---|
| `review` | A sub-agent inspects prior output for correctness |
| `recheck` | Re-verify after a fix or external change |
| `verify` | Final correctness gate before completion |
| `notify-owner` | Deliver the result summary to the task owner |
| `done` | Terminal; no further steps |

Not every run visits every step. A short pipeline may go `review → notify-owner → done`; a
bug-fix loop may visit `review → recheck → review → notify-owner`. The schema imposes no
fixed step graph — the orchestrator decides the next step from the current one plus the
child result, which is why iterative fix-then-recheck patterns are representable without
schema changes.

```mermaid
flowchart LR
    start([run created]) --> review
    review -->|"child RESULT, pass"| notify[notify-owner]
    review -->|"child RESULT, needs fix"| recheck
    recheck -->|"fixed"| review
    recheck -->|"not fixable"| notify
    notify --> done([done / run completed])
    review -.->|"child FAILED"| failed([run failed])
    recheck -.->|"child FAILED"| failed
```

## End-to-end sequence

One full pipeline turn, from trigger to delivery:

```mermaid
sequenceDiagram
    participant O as Owner (chat)
    participant R as workflow_runs
    participant D as dispatch_queue
    participant W as Worker sub-agent
    participant S as subagent_spawns
    participant N as notify channel

    O->>R: trigger run (workflow_name, reason)
    R->>D: enqueue step 1 (e.g. review)
    D->>W: dispatch child task
    W-->>S: SPAWNED (parent, child, target)
    W->>W: do work
    W-->>S: COMPLETED + result_json
    W-->>R: child RESULT
    R->>R: advance current_step (review → notify-owner)
    R->>D: enqueue notify step
    D->>N: deliver summary
    N-->>O: result visible
    R->>R: current_step = done, status = completed
```

## Failure handling

A run is marked `failed` rather than silently abandoned when:

- A child task reaches `FAILED` at a step that has no recovery path.
- The maximum step retry count is exhausted (the same fix-and-recheck loop cannot run
  forever).
- A child task is auto-failed by the heartbeat health check for running too long (see
  [`reliability-mechanisms.md`](./reliability-mechanisms.md)).

When a run fails, its `current_step` records the step it failed at, so post-mortem
inspection can answer "which stage broke?" without replaying events.

## Why a step-pointer-plus-event-log instead of a state machine library

The workflow layer could have been built on a heavyweight state-machine framework. It
wasn't, for three reasons:

1. **The steps are agent-driven, not code-driven.** The next step depends on what the
   sub-agent returned, which is a model output. A declarative state machine adds rigidity
   without adding safety — the real correctness check is "did the child produce a usable
   result?", which is semantic, not structural.
2. **The ledger is the source of truth.** Steps that are just rows in a state-machine
   library live outside the transaction boundary of the task event log. Putting
   `workflow_runs` and `workflow_events` in the same SQLite database means a step advance
   and its triggering event commit atomically.
3. **Inspectability.** A stuck run is `SELECT * FROM workflow_runs WHERE status='active'`
   joined to its events. No framework introspection required.

The trade-off is that invalid step transitions are not prevented at the schema level —
the orchestrator is trusted to advance correctly. Given the orchestrator is also the code
that interprets child results, this is the same trust boundary either way.

## Related

- [`../schema/task-state-machine.md`](../schema/task-state-machine.md) — the lifecycle of
  the child tasks that workflow steps dispatch.
- [`../schema/queue-and-retry.md`](../schema/queue-and-retry.md) — how step dispatch
  survives crashes and retries.
- [`../diagrams/workflow-pipeline.mmd`](../diagrams/workflow-pipeline.mmd) — the diagrams
  above as standalone Mermaid source.
