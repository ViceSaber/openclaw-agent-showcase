# Reading Guide (for reviewers)

If you are evaluating this repository and have limited time, read in this order. Each item
says what it proves and how long it takes.

## The 5-minute path (3 files)

### 1. `schema/status_ledger.sql` — 2 minutes

The full SQLite schema of the production status ledger. 15+ tables, CHECK-constrained
enums, composite indexes, append-only event log plus current-state snapshot, one view.

**What it proves:** database design and system modeling depth. State machines enforced at
the schema level (not just in code), idempotency via unique indexes, retry/claim/dead-letter
fields on the dispatch queue, a view for open work.

**Look for:** the `CHECK (state IN (...))` constraint on `task_events`, the
`UNIQUE INDEX ... ON dispatch_queue(source_event_id, action_type)` that makes enqueue
idempotent, the `coordinator_*` / `subagent_spawns` / `workflow_*` cluster that implements
multi-agent coordination. For a visual map of how the tables relate,
[`diagrams/entity-relationship.mmd`](diagrams/entity-relationship.mmd) renders the full ER
diagram — note that only one relationship is a schema-enforced FOREIGN KEY; the rest are
joined in application code by column-name convention.

### 2. `docs/operational-stats.md` — 2 minutes

Aggregate counts and distributions from the real ledger: ~1,200 task events, ~320 dispatch
rows, 75 sub-agent spawns, 20 workflow runs, ~20,000 watchdog entries — all scoped to the
system's active window. Counts and enums are exact; task names, agent identities, and chat
identifiers are redacted.

**What it proves:** the system actually ran for weeks of concentrated use, not just
sketched on paper. The watchdog/heartbeat volume dwarfing the task volume is the signature
of a continuously monitored system. The mix of `completed` and `failed` workflow runs is
honest — a portfolio that reports 100% success is less credible.

### 3. `schema/task-state-machine.md` — 1 minute

The 11-state task lifecycle as a Mermaid diagram, plus the four companion flags
(`terminal`, `visible`, `wait_class`, `dedupe_key`) and what the schema enforces vs.
leaves to the app.

**What it proves:** the author understands *why* each column exists, not just that it does.
The `wait_class` distinction (blocking vs. background) modulating stale-run timeouts is the
kind of detail that only shows up after operating the system.

## The 10-minute path (the implementation, not just the design)

Open `runtime/ledger.py` and look at `Ledger.write_event`. In one SQLite transaction it
validates the transition against an explicit state machine, inserts the append-only event,
upserts the current-state snapshot, emits a coordinator event, and enqueues dispatch
actions (idempotent via the unique index). Then open `runtime/dispatcher.py` and look at
`claim_batch` — the conditional `UPDATE ... WHERE status='pending'` with a `rowcount`
check is the crash-safe concurrent-claim pattern. These two files are the strongest
implementation evidence in the repository: the design in `schema/` is actually executed
here, with the concurrency and failure handling a production system needs.

## The 15-minute path (add these)

### 4. `schema/queue-and-retry.md`

Why `dispatch_queue` is a SQLite table and not a message broker. Priority, retry with
backoff, claim semantics for crash recovery, dead-letter on exhaustion, and the unique
index that prevents duplicate dispatch.

**What it proves:** reasoned engineering trade-offs. "The database is the queue" is a
defensible choice for a single-host multi-agent system, and the doc explains when it would
stop being defensible.

### 5. `docs/workflow-pipeline.md`

How multi-step agent pipelines work: `workflow_runs` (mutable current-step pointer) +
`workflow_events` (immutable step log) + `subagent_spawns` (parent→child delegation). The
real step set observed in production (`review → recheck → notify-owner → done`).

**What it proves:** the author has built orchestration that handles iterative fix loops,
not just happy-path DAGs.

### 6. `docs/reliability-mechanisms.md`

Stale-running detection, the watchdog table, cross-agent health monitoring, dispatcher
heartbeats, dead-letter on retry exhaustion, claim recovery, deduped delivery.

**What it proves:** the author has operated agents unattended and hit the failure modes
that operation produces. Each mechanism is backed by a table that recorded it firing.

## The 30-minute path (full context)

Add the original architecture and routing docs:

- `docs/architecture.md` — the 10-component system shape (ingress → STT → router → agents →
  TTS → delivery → status ledger).
- `docs/model-routing.md` — 4-tier model selection (default / premium / utility / fallback)
  with task-based routing and degraded paths under provider failure.
- `docs/sanitization-boundary.md` — what is intentionally kept out of this public
  repository and why.

## What this repository is *not*

- Not a drop-in SDK. The orchestration code itself is private; this is the schema, the
  design docs, and the operational record.
- Not a benchmark. No latency or throughput claims. The evidence is structural (schema)
  and operational (counts), not comparative.
- Not a tutorial. The prose assumes comfort with distributed-systems vocabulary
  (idempotency, backoff, dead-letter, heartbeat, claim).

## The one-paragraph summary

> A multi-agent voice and messaging system, run in production for several weeks of
> concentrated use. This
> repository publishes its status-ledger schema (15+ tables, schema-enforced state
> machines, idempotent dispatch queue, workflow orchestration, watchdog and health
> monitoring), the design docs explaining each mechanism, and aggregate operational
> statistics from the real ledger — with all task content, agent identities, and chat
> identifiers redacted. The schema is the strongest single artifact; the stats prove it
> ran.

## Where to start

Open [`schema/status_ledger.sql`](schema/status_ledger.sql) first. If the schema holds your
attention, the rest of the repository rewards the time.
