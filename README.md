# OpenClaw Orchestration Showcase

A runnable, public-safe portfolio repository for the **orchestration and reliability
layer** of a multi-agent system. The original system also handled voice and messaging;
those credential-bearing integrations are documented but intentionally not published.

This showcase highlights how I approach:

- **runnable multi-agent orchestration**
- **task lifecycle tracking and queue recovery**
- **delivery reliability and cost awareness**
- **documented voice pipeline boundaries (STT → LLM → TTS)**
- **documented model-routing and fallback design**

It is intentionally **sanitized for public release**: no production credentials, no private user data, no raw internal prompts, and no proprietary workflow logic.

## Run it locally

Requirements: Python 3.11+.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m unittest discover -v
openclaw-showcase --db /tmp/openclaw-showcase-demo.db
openclaw-ledger-stats /tmp/openclaw-showcase-demo.db
```

The demo runs a real local path without API keys:

```text
workflow start
  -> researcher child task
  -> SQLite dispatch queue
  -> RESULT event
  -> reviewer child task
  -> review validation
  -> local result notification
  -> completed workflow
```

External model calls, Telegram delivery, STT, and TTS are replaced by explicit
local-only adapters. A successful demo therefore proves the public orchestration path,
not access to private channels or production providers.

---

## What this repository is really about

This is not a chatbot UI or a drop-in hosted product.

It is a showcase of the system layer around AI applications: how requests are routed, how agents coordinate, how long-running work is tracked, how voice fits into the flow, and how reliability / cost tradeoffs are handled in practice.

---

## Engineering focus

### Multi-agent orchestration
- explicit role boundaries
- structured handoff patterns
- final-delivery ownership
- internal coordination without duplicate user-facing output

### Voice pipeline integration
- inbound voice handling
- speech-to-text normalization
- text generation
- text-to-speech output
- channel-aware delivery with text fallback

### Model routing
- task-based model selection
- premium / default / utility / fallback tiers
- balancing quality, latency, availability, and cost
- degraded paths under provider failure or rate-limit pressure

### Reliability and observability
- append-only task status events
- stale-task awareness
- delivery dedupe and cooldown handling
- long-running workflow visibility

---

## What this showcase now includes — a runnable public ledger

This repository began as architecture notes and small demo utilities. It now contains a
**sanitized schema, runnable core orchestration modules, and local verification path** for
a multi-agent status ledger, plus author-reported aggregate statistics from several weeks
of concentrated use. Task content, agent identities, chat identifiers, credentials, and
the source database behind those aggregate claims are not published.

If you are evaluating engineering depth, read these first:

- [`schema/status_ledger.sql`](schema/status_ledger.sql) — the full database schema. 15+
  tables, CHECK-constrained enums, composite indexes, one view. This single file is the
  strongest evidence of database and system design.
- [`schema/task-state-machine.md`](schema/task-state-machine.md) — the 11-state task
  lifecycle, the four companion flags (`terminal`, `visible`, `wait_class`, `dedupe_key`),
  and what the schema enforces vs. leaves to the app.
- [`docs/operational-stats.md`](docs/operational-stats.md) — reported aggregate counts and
  distributions from the real ledger, scoped to its active window: ~1,200 task events,
  ~320 dispatch rows, 75 sub-agent spawns, 20 workflow runs, ~20,000 watchdog entries.
  The source database is private, so treat these as sanitized operational evidence rather
  than independently reproducible public telemetry.

Then the **implementation**, not just the design:

- [`runtime/ledger.py`](runtime/ledger.py) — the spine. Validates transitions against an
  explicit state machine, writes event + snapshot + dispatch actions in a single atomic
  transaction, enforces terminal-state uniqueness and idempotent enqueue.
- [`runtime/dispatcher.py`](runtime/dispatcher.py) — claim-mode work queue consumer.
  Conditional `UPDATE` for crash-safe concurrent claiming, exponential backoff,
  dead-letter on exhaustion.
- [`runtime/coordinator_spawn.py`](runtime/coordinator_spawn.py) — parent→child agent
  delegation lifecycle with DEGRADED health gating and fallback agent selection.
- [`runtime/workflow_engine.py`](runtime/workflow_engine.py) — YAML-defined multi-step
  pipelines with auto-progression based on child task results.
- [`runtime/demo.py`](runtime/demo.py) — credential-free end-to-end demonstration using
  the same ledger, dispatcher, coordinator, and workflow engine.

Then the supporting design docs:

- [`schema/queue-and-retry.md`](schema/queue-and-retry.md) — priority queue with retry,
  claim, dead-letter, and idempotent-enqueue semantics.
- [`docs/workflow-pipeline.md`](docs/workflow-pipeline.md) — multi-step agent pipelines
  (`review → recheck → notify-owner → done`) with parent→child delegation.
- [`docs/reliability-mechanisms.md`](docs/reliability-mechanisms.md) — stale-run
  detection, watchdog, cross-agent health monitoring, dead-letter, and crash-safe
  dispatch.

A short reading order for reviewers is in [`READING_GUIDE.md`](READING_GUIDE.md).

## System overview

```text
User Message / Voice
  → Ingress Layer
    → Speech-to-Text (if voice)
      → Context Assembly
        → Router
          → Agent Workflow / Handoff
            → Model Invocation
              → Response Assembly
                → Text-to-Speech (optional)
                  → Delivery Layer
                    → Status Ledger / Monitoring
```

This repository focuses on the **middle engineering layers**: routing, orchestration,
reliability, and public-safe packaging. The status ledger under "Monitoring" is the part
whose schema and operational record are now published in [`schema/`](schema/) and
[`docs/operational-stats.md`](docs/operational-stats.md).

See also:
- [`docs/architecture.md`](docs/architecture.md)
- [`docs/model-routing.md`](docs/model-routing.md)
- [`docs/sanitization-boundary.md`](docs/sanitization-boundary.md)

---

## Repository layout

```text
openclaw-agent-showcase/
├── README.md
├── READING_GUIDE.md         ← start here if reviewing for hiring
├── LICENSE
├── .gitignore
├── .env.example
├── schema/                  ← production status ledger: SQL + state machine + queue design
├── runtime/                 ← core orchestration modules (ledger, dispatcher, coordinator, workflow)
├── workflows/               ← runnable public-safe YAML workflow
├── tests/                   ← state, dispatch, coordinator, workflow, and demo tests
├── docs/                    ← architecture, routing, pipeline, reliability, stats, sanitization
├── examples/                ← redacted interaction and task-flow examples
├── scripts/                 ← small public-safe demo utilities
├── config/                  ← example-only configuration files
└── diagrams/                ← Mermaid sources (system, handoff, voice, state machine, pipeline)
```

### Key folders
- `schema/` — the actual `status_ledger` schema and the prose companions to its state
  machine and dispatch queue.
- `runtime/` — the public core orchestration modules:
  `ledger.py` (event log + state machine + atomic dispatch writes), `dispatcher.py`
  (claim-mode work queue), `coordinator_spawn.py` (parent→child delegation), and
  `workflow_engine.py` (multi-step pipelines). **The strongest implementation evidence.**
- `docs/` — architecture and engineering notes, including the operational statistics and
  reliability mechanisms that show the ledger ran in production.
- `examples/` — redacted interaction and task-flow examples
- `scripts/` — small public-safe demo utilities
- `config/` — example-only configuration files
- `diagrams/` — Mermaid sources for every diagram in the repository

---

## Example public-safe artifacts

This repository may include:
- redacted agent handoff examples
- redacted voice-session examples
- example task lifecycle events
- demo routing and cost-estimation utilities
- sanitized config templates

This repository does **not** include:
- production API keys
- real user data
- raw private session history
- private prompt bodies
- proprietary strategy logic
- live deployment configs

See [`docs/sanitization-boundary.md`](docs/sanitization-boundary.md) for the publication boundary.

---

## Tech represented

- Python
- model-routing and agent-handoff contracts
- documented speech-to-text / text-to-speech integration boundaries
- local-only public dispatch and notification adapters
- SQLite task / status tracking — production-oriented: 15+ tables, CHECK-constrained state
  machines, composite indexes, append-only event log plus current-state snapshot, priority
  dispatch queue with retry/claim/dead-letter, workflow orchestration, watchdog and
  cross-agent health monitoring. Full schema in [`schema/status_ledger.sql`](schema/status_ledger.sql).
- workflow scripting and automation
- docs-first architecture communication

---

## Why this matters for AI application engineering

The hard part of AI products is usually not the first model call.

It is the system around that call:
- making multiple components cooperate
- deciding which model should handle what
- preserving context without wasting cost
- managing retries and degraded paths
- keeping delivery reliable
- making the system observable and maintainable

That system layer is what this showcase is meant to highlight.

---

## Notes

This is a **sanitized showcase repository**, not a full production dump. The schema and
core modules were extracted from the production system, while the public adapters and
demo workflow are credential-free replacements. Aggregate production statistics are
reported in [`docs/operational-stats.md`](docs/operational-stats.md); the source database,
task content, agent identities, and chat identifiers are not published.

If you are reviewing this repository from a hiring perspective, the main signals are:
- system design thinking — see [`schema/status_ledger.sql`](schema/status_ledger.sql)
- workflow reliability awareness — see [`docs/reliability-mechanisms.md`](docs/reliability-mechanisms.md)
- reported production operation, with a stated verification boundary — see
  [`docs/operational-stats.md`](docs/operational-stats.md)
- AI integration pragmatism
- architecture communication quality
- engineering judgment around safe public sharing — see [`docs/sanitization-boundary.md`](docs/sanitization-boundary.md)
