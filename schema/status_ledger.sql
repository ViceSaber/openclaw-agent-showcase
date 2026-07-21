-- =============================================================================
-- status_ledger schema — multi-agent task coordination state machine
--
-- Public-safe schema dump from the OpenClaw status ledger. This file contains
-- table definitions, indexes, CHECK constraints, and one view only. It holds no
-- data: no task names, no agent identities, no chat IDs, no payloads.
--
-- Tables are grouped by responsibility. Atomic CREATE order is preserved at the
-- end of the file; the grouped layout below is for readability.
--
-- For a visual overview of how the tables relate, see
-- ../diagrams/entity-relationship.mmd (only one schema-enforced FOREIGN KEY;
-- other relationships are joined in application code by column-name convention).
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Group A · Task lifecycle (append-only event log + current-state snapshot)
-- ---------------------------------------------------------------------------
CREATE TABLE task_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          event_id TEXT NOT NULL UNIQUE,
          ts TEXT NOT NULL,
          req TEXT,
          parent_req TEXT,
          actor TEXT NOT NULL,
          source TEXT NOT NULL,
          scope TEXT NOT NULL CHECK (scope IN ('task', 'agent', 'channel', 'system')),
          state TEXT NOT NULL CHECK (state IN (
            'DISPATCHED','ACKED','RECEIVED','RUNNING','WAITING','RESULT','FAILED',
            'CANCELLED','OFFLINE','RECOVERED','NOTE'
          )),
          visible INTEGER NOT NULL DEFAULT 0 CHECK (visible IN (0, 1)),
          terminal INTEGER NOT NULL DEFAULT 0 CHECK (terminal IN (0, 1)),
          reason TEXT,
          stage TEXT,
          waiting TEXT,
          wait_class TEXT CHECK (wait_class IN ('blocking', 'background') OR wait_class IS NULL),
          owner_chat TEXT,
          message_key TEXT,
          dedupe_key TEXT,
          payload_json TEXT NOT NULL DEFAULT '{}',
          agent_id TEXT NOT NULL DEFAULT 'unknown',
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
CREATE INDEX idx_task_events_req_ts ON task_events(req, ts);
CREATE INDEX idx_task_events_scope_state_ts ON task_events(scope, state, ts);
CREATE INDEX idx_task_events_actor_ts ON task_events(actor, ts);
CREATE INDEX idx_task_events_dedupe_ts ON task_events(dedupe_key, ts);
CREATE INDEX idx_task_events_agent_ts ON task_events(agent_id, ts);

CREATE TABLE task_state_snapshot (
  req TEXT PRIMARY KEY,
  parent_req TEXT,
  actor TEXT NOT NULL,
  source TEXT NOT NULL,
  current_state TEXT NOT NULL,
  terminal INTEGER NOT NULL DEFAULT 0 CHECK (terminal IN (0, 1)),
  final_state TEXT,
  last_event_id TEXT NOT NULL,
  last_event_ts TEXT NOT NULL,
  last_visible_ts TEXT,
  last_reason TEXT,
  waiting TEXT,
  wait_class TEXT,
  stage TEXT,
  owner_chat TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  finalized_at TEXT,
  user_notified INTEGER NOT NULL DEFAULT 0,
  user_notified_at TEXT,
  closeout_status TEXT DEFAULT 'pending',
  ack_deadline TEXT,
  ack_at TEXT,
  propagation_status TEXT DEFAULT 'pending',
  agent_id TEXT NOT NULL DEFAULT 'unknown'
, state_chain_json TEXT DEFAULT '[]');
CREATE INDEX idx_task_snapshot_actor_state ON task_state_snapshot(actor, current_state, terminal);
CREATE INDEX idx_task_snapshot_last_event_ts ON task_state_snapshot(last_event_ts);
CREATE INDEX idx_task_snapshot_agent ON task_state_snapshot(agent_id);

-- ---------------------------------------------------------------------------
-- Group B · Workflow orchestration (multi-step pipelines + step events)
-- ---------------------------------------------------------------------------
CREATE TABLE workflow_runs (
            run_id TEXT PRIMARY KEY,
            workflow_name TEXT NOT NULL,
            current_step TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            context_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
CREATE INDEX idx_wf_runs_status ON workflow_runs(status);

CREATE TABLE workflow_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            step_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            detail_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL
        );
CREATE INDEX idx_wf_events_run ON workflow_events(run_id);

-- ---------------------------------------------------------------------------
-- Group C · Subagent coordination (parent→child spawns + inter-agent tasks)
-- ---------------------------------------------------------------------------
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
CREATE INDEX idx_ss_parent
                    ON subagent_spawns(parent_task_id);
CREATE INDEX idx_ss_child
                    ON subagent_spawns(child_task_id);

CREATE TABLE coordinator_tasks (
  task_id TEXT PRIMARY KEY,
  from_agent TEXT NOT NULL,
  to_agent TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'SENT',
  payload_json TEXT NOT NULL DEFAULT '{}',
  result_json TEXT NOT NULL DEFAULT '{}',
  error_json TEXT NOT NULL DEFAULT '{}',
  attempt INTEGER NOT NULL DEFAULT 1,
  dedupe_key TEXT,
  sent_at TEXT NOT NULL,
  acked_at TEXT,
  started_at TEXT,
  last_progress_at TEXT,
  finished_at TEXT,
  timeout_at TEXT,
  updated_at TEXT NOT NULL
);
CREATE INDEX idx_ct_status ON coordinator_tasks(status);
CREATE INDEX idx_ct_to_agent_status ON coordinator_tasks(to_agent, status);

CREATE TABLE coordinator_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  from_agent TEXT,
  detail_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  FOREIGN KEY (task_id) REFERENCES coordinator_tasks(task_id)
);
CREATE INDEX idx_ce_task_id ON coordinator_events(task_id);

-- ---------------------------------------------------------------------------
-- Group D · Dispatch queue (priority work queue with retry + claim semantics)
-- ---------------------------------------------------------------------------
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
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
, agent_id TEXT);
CREATE UNIQUE INDEX uq_dispatch_queue_source_action
  ON dispatch_queue(source_event_id, action_type);
CREATE INDEX idx_dispatch_queue_status_retry
  ON dispatch_queue(status, next_retry_at, priority, created_at);
CREATE INDEX idx_dispatch_queue_task_id
  ON dispatch_queue(task_id);

-- ---------------------------------------------------------------------------
-- Group E · Delivery + notifications (dedup-guarded channel delivery)
-- ---------------------------------------------------------------------------
CREATE TABLE delivery_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dedupe_key TEXT NOT NULL,
  message_key TEXT,
  target TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('sent', 'skipped', 'failed')),
  event_id TEXT,
  req TEXT,
  reason TEXT,
  agent_id TEXT NOT NULL DEFAULT 'unknown',
  sent_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_delivery_log_dedupe_target_ts ON delivery_log(dedupe_key, target, sent_at DESC);

CREATE TABLE notify_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'normal',
            metadata_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            retry_count INTEGER NOT NULL DEFAULT 0,
            max_retries INTEGER NOT NULL DEFAULT 3,
            status TEXT NOT NULL DEFAULT 'pending'
        );
CREATE INDEX idx_nq_status_priority
        ON notify_queue(status, priority, created_at)
    ;

CREATE TABLE notification_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            req_id TEXT NOT NULL,
            state_transition TEXT NOT NULL,
            notification_type TEXT NOT NULL,
            sent_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            success INTEGER NOT NULL DEFAULT 0,
            retry_count INTEGER NOT NULL DEFAULT 0,
            delivery_channel TEXT DEFAULT 'telegram'
        );
CREATE INDEX idx_notif_log_req
        ON notification_log(req_id, sent_at)
    ;
CREATE INDEX idx_notif_log_type
        ON notification_log(notification_type, sent_at)
    ;

-- ---------------------------------------------------------------------------
-- Group F · Chat-bound tasks (messages pinned to a chat surface)
-- ---------------------------------------------------------------------------
CREATE TABLE chat_tasks (
    req_id TEXT PRIMARY KEY,
    message_id TEXT,
    user_text_preview TEXT,
    state TEXT DEFAULT 'RECEIVED',
    owner_agent TEXT,
    state_reason TEXT,
    child_req_ids TEXT DEFAULT '[]',
    deliverable_ref TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE INDEX idx_ct_state ON chat_tasks(state);
CREATE INDEX idx_ct_updated ON chat_tasks(updated_at);

-- ---------------------------------------------------------------------------
-- Group G · Health + watchdog (heartbeats, probes, stale-run detection)
-- ---------------------------------------------------------------------------
CREATE TABLE agent_health (
                agent TEXT PRIMARY KEY,
                last_heartbeat TEXT,
                last_ledger_activity TEXT,
                active_tasks INTEGER DEFAULT 0,
                status TEXT DEFAULT 'unknown',
                detail_json TEXT DEFAULT '{}',
                updated_at TEXT NOT NULL
            );

CREATE TABLE dispatcher_heartbeat (
  dispatcher_name TEXT PRIMARY KEY,
  last_heartbeat TEXT NOT NULL,
  last_run_result TEXT,
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE health_checks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  actor TEXT NOT NULL,
  probe TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
  detail_json TEXT NOT NULL DEFAULT '{}',
  agent_id TEXT NOT NULL DEFAULT 'unknown'
);
CREATE INDEX idx_health_checks_actor_probe_ts ON health_checks(actor, probe, ts DESC);

CREATE TABLE watchdog_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT '',
    source_id TEXT NOT NULL DEFAULT '',
    detail_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
, closeout_status TEXT DEFAULT 'pending');
CREATE INDEX idx_watchdog_log_source_id ON watchdog_log(source, source_id);

-- ---------------------------------------------------------------------------
-- View · Currently open (non-terminal) tasks
-- ---------------------------------------------------------------------------
CREATE VIEW open_task_view AS
SELECT req, actor, source, current_state, terminal, final_state,
       waiting, wait_class, stage, owner_chat, last_event_ts, last_reason
FROM task_state_snapshot
WHERE terminal = 0
/* open_task_view(req,actor,source,current_state,terminal,final_state,waiting,wait_class,stage,owner_chat,last_event_ts,last_reason) */;
