# Operational Statistics

The numbers below are author-reported aggregate counts and distributions from the source
status ledger. They have been sanitized: task names, agent identifiers, chat identifiers,
and pipeline names have been replaced with generic labels. The public repository does not
contain the source rows needed to independently verify the counts or time spans.

## Verification boundary

The production database is not published because aggregate rows can still leak private
task timing and relationship patterns. These production counts are therefore not
independently reproducible from this repository alone. They are supporting operational
evidence, not a public benchmark.

The query path itself is public and executable. Generate a fresh local ledger and inspect
the same table and distribution families with:

```bash
openclaw-showcase --db /tmp/openclaw-showcase-demo.db
openclaw-ledger-stats /tmp/openclaw-showcase-demo.db
```

## Run window

The ledger's main activity window:

- **First event:** 2026-03-21
- **Last event in this window:** 2026-04-10

So the system was actively used for roughly **three weeks** of concentrated real task work.
(Dispatcher and health infrastructure continued to run afterward; the statistics below are
scoped to the active window so counts and time span stay consistent.)

## Table volumes

Counts below are scoped to the active window (events with `ts`/`created_at`/`spawned_at`
on or before 2026-04-11). Tables with no time column show their full row count.

| Table | Rows (window) | Role |
|---|---:|---|
| `watchdog_log` | 20,470 | Watchdog heartbeat + flag entries |
| `task_events` | 1,197 | Append-only task lifecycle events |
| `coordinator_events` | 767 | Inter-agent coordination events |
| `dispatch_queue` | 319 | Dispatch work rows (terminal states retained) |
| `task_state_snapshot` | 552 | Current state per task (no time column; full count) |
| `health_checks` | 474 | Agent probe results |
| `workflow_events` | 63 | Workflow step transitions |
| `workflow_runs` | 20 | Workflow executions |
| `subagent_spawns` | 75 | Parent → child agent delegations |
| `delivery_log` | 4 | Channel deliveries |
| `coordinator_tasks` | 1 | Inter-agent task (low volume by design) |
| `agent_health` | 3 | One row per live agent |

The shape itself is signal: the watchdog table alone carries **~20,000 entries** in three
weeks — a continuously-monitored long-running system. A demo would have the inverse: a
handful of tasks and no monitoring volume.

## Task lifecycle distribution

`task_events` by state and terminality (window-scoped):

| state | terminal | count |
|---|:---:|---:|
| `RECEIVED` | 0 | 412 |
| `RESULT` | 1 | 384 |
| `RUNNING` | 0 | 310 |
| `FAILED` | 1 | 58 |
| `FAILED` | 0 | 19 |
| `CANCELLED` | 1 | 6 |
| `WAITING` | 0 | 6 |
| `RECOVERED` | 0 | 1 |
| `RESULT` | 0 | 1 |

Read this as: about **1,197 lifecycle events** in three weeks. The terminal `RESULT`
count (384) is the number of tasks that completed successfully; terminal `FAILED` (58) is
the number that failed terminally. The non-terminal `FAILED` rows (19) are sub-step
failures inside larger tasks that did not end the parent — exactly the pattern documented
in [`../schema/task-state-machine.md`](../schema/task-state-machine.md).

`wait_class` usage: 13 `blocking`, 4 `background`, the rest NULL (tasks that never
entered `WAITING`). So the wait-class distinction is exercised but not the common case —
most tasks run straight through.

## Workflow run outcomes

`workflow_runs` by status (window-scoped, `created_at <= 2026-04-11`):

| status | count |
|---|---:|
| `completed` | 8 |
| `failed` | 12 |

Aggregate: **8 completed, 12 failed** across 20 runs. The failure rate is honest — this
is a system being iterated on, with failed runs used to debug the orchestrator and the
agents it drives. A portfolio that reports "20/20 succeeded" would be less credible, not
more.

## Subagent spawn outcomes

`subagent_spawns` by status (all 75 spawns fell inside the active window):

| status | count |
|---|---:|
| `COMPLETED` | 67 |
| `FAILED` | 6 |
| `SPAWNED` | 2 |

67 of 75 child delegations completed; 6 failed; 2 were still nominally spawned at the
snapshot. Roughly **90% child completion rate** — the orchestrator's delegation model
works at scale, with a tail of failures that the reliability mechanisms in
[`reliability-mechanisms.md`](./reliability-mechanisms.md) are designed to catch.

## Dispatch queue outcomes

`dispatch_queue` by status (window-scoped):

| status | count |
|---|---:|
| `done` | 310 |
| `dead_letter` | 9 |

- **310 successful dispatches in three weeks.** A real throughput number, not a token count.
- **`dead_letter` is small but nonzero (9).** The retry-exhaustion path from
  [`reliability-mechanisms.md`](./reliability-mechanisms.md) is exercised, not theoretical.
  Those rows are retained, not silently deleted.

## Task snapshot closeout

`task_state_snapshot` has no time column, so this is the full-table distribution (the
snapshot reflects every task the ledger has ever tracked):

| closeout_status | count |
|---|---:|
| `sent` | 315 |
| `cleaned` | 130 |
| `pending` | 107 |

Most terminal tasks were notified (`sent`) and then cleaned up (`cleaned`); 107 still
await closeout. The closeout lifecycle is real and partial, not a pass/fail column.

## Sanitization note

The above counts and the state/action enums are exact. Everything that could identify a
specific task, agent, chat, or business domain has been replaced:

- Task names → `(task)` / `(other pipelines)`
- Agent identifiers → `bot-A`, `bot-B`, `primary agent`
- Pipeline names → `(other pipelines)` / `(control actions)`
- Chat identifiers → omitted entirely
- Raw payloads → not included; only their presence is reflected in the row counts

The schema itself (in [`../schema/status_ledger.sql`](../schema/status_ledger.sql))
contains no data and needed no redaction.

## What this supports

If the author-reported counts are accurate, they support three conclusions:

1. **The source system ran for weeks of concentrated use.** The watchdog table
   alone carries ~20,000 entries in the active window — not a one-shot demo.
2. **The reported reliability paths were exercised.** Stale-runs were auto-failed, retries were
   exhausted into dead-letter, children failed and were counted, workflows both completed
   and failed. A portfolio that only shows the happy path is suspect; this one shows
   both.
3. **The reported load was handled by the design.** ~1,200 task events, 75 sub-agent delegations,
   ~320 dispatch rows, with a clean separation between `done` and `dead_letter` and no
   rows rotting in `pending`. The queue-and-retry and state-machine designs in this
   repository match the structures described as carrying that traffic. The public demo
   verifies behavior on a fresh local ledger, not the private production history.
