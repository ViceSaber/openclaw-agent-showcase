"""OpenClaw multi-agent runtime — sanitized public subset.

This package contains the core orchestration modules extracted from the production
multi-agent system. They are published here as evidence of implementation depth; they
are not a drop-in SDK.

Modules
-------
- ``ledger`` — append-only event log, schema-enforced state machine, atomic
  event+snapshot+dispatch writes in a single transaction, idempotent dispatch enqueue.
- ``dispatcher`` — claim-mode work queue consumer. Conditional ``UPDATE`` for
  crash-safe concurrent claiming, exponential backoff, dead-letter on exhaustion.
- ``coordinator_spawn`` — parent→child agent delegation lifecycle: spawn tracking,
  remote-ledger polling, DEGRADED health gating with fallback agent selection.
- ``workflow_engine`` — YAML-defined multi-step pipelines with auto-progression based
  on child task results.

What is intentionally NOT here
------------------------------
- The agent session loops (model invocation, tool wrappers).
- Channel integration (message delivery, templates) — referenced as optional imports.
- The watchdog process (see ``docs/reliability-mechanisms.md`` for its design).
- Any task content, agent identities, or credentials.

See ``../schema/status_ledger.sql`` for the database these modules read and write,
and ``../READING_GUIDE.md`` for the suggested reading order.
"""
