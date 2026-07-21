# Runtime — Core Orchestration Modules

This directory contains the core orchestration modules extracted from the production
multi-agent system. They are published as evidence of **implementation depth** — the
schema in [`../schema/status_ledger.sql`](../schema/status_ledger.sql) shows the design;
the modules here show the design being executed.

These are **not** a drop-in SDK. The agent session loops, channel integration, and the
watchdog process are intentionally omitted. What remains is the layer that turns the
status ledger into a living system: a dispatcher that consumes the work queue, a ledger
that enforces the state machine, a coordinator that delegates to sub-agents, and a
workflow engine that drives multi-step pipelines.

## Modules

### `ledger.py` — Event log + state machine + atomic dispatch

The single source of truth for task state. Every state transition flows through
`Ledger.write_event`, which in one SQLite transaction:

1. validates the transition against `ALLOWED_TRANSITIONS` (illegal transitions raise),
2. inserts the append-only event row,
3. upserts the current-state snapshot,
4. emits a `state_changed` coordinator event,
5. enqueues dispatch actions (idempotent via the unique index).

Also enforces terminal-state uniqueness (`DuplicateTerminalError`), review-result field
requirements (`ReviewValidationError`), and delivery cooldown/dedupe.

**Read this first.** It is the spine of the system and the strongest single piece of
implementation evidence.

### `dispatcher.py` — Claim-mode work queue consumer

Consumes `dispatch_queue` using conditional `UPDATE` (the claim pattern): each candidate
is `SELECT`ed, then atomically `UPDATE ... SET status='processing' WHERE status='pending'`
with a `rowcount` check. Only rows whose claim succeeded are processed. This is
crash-safe — two dispatchers cannot both act on the same row, and a crashed dispatcher's
claim goes stale and can be reclaimed.

On failure: exponential backoff (`60s → 5m → 15m`), and after `max_attempts` the row
moves to `dead_letter` rather than being retried forever.

### `coordinator_spawn.py` — Parent→child agent delegation

Implements the sub-agent lifecycle: before spawn, the parent task enters `WAITING` and a
`subagent_spawns` row is recorded; on completion, the parent returns to `RUNNING` and the
spawn row transitions to `COMPLETED`/`FAILED`.

Includes a **DEGRADED health gate**: before spawning, the preferred agent's health is
checked; if it is degraded, a fallback agent is chosen. If all agents are degraded, the
spawn is blocked (queued) rather than dropped.

### `workflow_engine.py` — YAML-defined multi-step pipelines

Loads workflow definitions from YAML (`steps: [{id, agent, action, on_complete, on_fail}]`),
tracks execution in `workflow_runs` + `workflow_events`, and auto-advances the current
step when the child task reports a result. Supports conditional pass-next (advance on
review outcome) and fail paths.

## Design principles visible in the code

1. **The database is the bus.** Agents do not call each other directly; they write to
   the ledger and the dispatcher routes work. This keeps the trust boundary at the
   SQLite file and makes every transition inspectable.
2. **Write fast, validate on read AND write.** The schema enforces enum domains; the
   ledger enforces transition legality; both layers check independently.
3. **Failures are states, not exceptions.** A failed task is a `FAILED` row, not a
   raised exception. Retries, dead-letters, and stale-run auto-failures are all recorded
   as data, queryable after the fact.
4. **Claim, don't delete.** Work queue rows are claimed (status + claimed_by), not
   consumed, so a crashed worker's claim is recoverable and the audit trail persists.

## What is NOT here (and why)

- **Agent session loops.** The code that actually invokes models, handles tool calls,
  and manages conversation context is private. It is not where the engineering depth
  lives — the coordination layer is.
- **Channel integration.** `runtime.notify_queue` and `runtime.template_notifier` are
  referenced as optional imports. They carry channel credentials and message templates
  that cannot be published. Where they are referenced, the call is guarded so the
  orchestration flow stays readable without the channel layer present.
- **The watchdog process.** Its design is documented in
  [`../docs/reliability-mechanisms.md`](../docs/reliability-mechanisms.md); the code is
  a long, single-file supervisor that mixes system checks with domain checks and is not
  ready for public release without significant refactoring.

## Reading order

1. [`ledger.py`](ledger.py) — the spine
2. [`dispatcher.py`](dispatcher.py) — how work enters `DISPATCHED`
3. [`coordinator_spawn.py`](coordinator_spawn.py) — how parents delegate to children
4. [`workflow_engine.py`](workflow_engine.py) — how multi-step pipelines compose the above
