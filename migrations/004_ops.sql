-- 004_ops: breakers, kill switch (+ history), per-node run ledger, alerts (BLUEPRINT §2, §8).
-- References no 002, 003 or 005 table: it applies before or after them. No CONCURRENTLY, no views.

DO $$
DECLARE
  group_role text;
BEGIN
  FOREACH group_role IN ARRAY ARRAY['relay_app', 'relay_decider', 'relay_learn'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = group_role) THEN
      BEGIN
        EXECUTE format('CREATE ROLE %I NOLOGIN', group_role);
      EXCEPTION WHEN duplicate_object OR unique_violation THEN
        NULL;
      END;
    END IF;
  END LOOP;
END
$$;

CREATE TABLE IF NOT EXISTS source_breakers (
  source text PRIMARY KEY,
  state text NOT NULL CHECK (state IN ('closed', 'open', 'half_open')),
  consecutive_failures int NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
  opened_at timestamptz NULL,
  cooldown_until timestamptz NULL,
  last_run_id text NULL,
  version int NOT NULL DEFAULT 0
);

-- One row per run: counting a run's outcome once is idempotent (ON CONFLICT DO NOTHING).
CREATE TABLE IF NOT EXISTS breaker_outcomes (
  run_id text PRIMARY KEY,
  source text NOT NULL,
  outcome text NOT NULL CHECK (outcome IN ('failure', 'success', 'neutral')),
  at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS kill_switch (
  id bigserial PRIMARY KEY,
  scope text NOT NULL CHECK (scope IN ('global', 'source')),
  source text NULL,
  engaged boolean NOT NULL,
  reason text NULL CHECK (char_length(reason) <= 200),
  set_by text NOT NULL CHECK (char_length(set_by) <= 64),
  set_at timestamptz NOT NULL,
  CHECK ((scope = 'source') = (source IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS kill_switch_scope_source_idx
  ON kill_switch (scope, (coalesce(source, '')));

-- Append-only copy of every set_kill.
CREATE TABLE IF NOT EXISTS kill_switch_history (
  id bigserial PRIMARY KEY,
  scope text NOT NULL CHECK (scope IN ('global', 'source')),
  source text NULL,
  engaged boolean NOT NULL,
  reason text NULL CHECK (char_length(reason) <= 200),
  set_by text NOT NULL CHECK (char_length(set_by) <= 64),
  set_at timestamptz NOT NULL,
  CHECK ((scope = 'source') = (source IS NOT NULL))
);

-- One row per guarded node execution. No business key: parallel approval branches share
-- (run_id, node, step, attempt, started_at) under a fixed clock.
CREATE TABLE IF NOT EXISTS run_budgets (
  id bigserial PRIMARY KEY,
  run_id text NOT NULL,
  source text NOT NULL,
  node text NOT NULL CHECK (node IN
    ('trigger', 'scout', 'dedup', 'normalise', 'value', 'margin_risk', 'critic', 'rank',
     'approval', 'learn')),
  step int NOT NULL,
  attempt int NOT NULL,
  started_at timestamptz NOT NULL,
  latency_ms int NOT NULL,
  input_tokens int NOT NULL,
  output_tokens int NOT NULL,
  cost_usd numeric(14, 6) NOT NULL,
  model text NOT NULL,
  outcome text NOT NULL CHECK (outcome IN
    ('ok', 'skipped_stop', 'refused_budget', 'timeout', 'error'))
);
CREATE INDEX IF NOT EXISTS run_budgets_started_idx ON run_budgets (started_at);
CREATE INDEX IF NOT EXISTS run_budgets_run_idx ON run_budgets (run_id);

CREATE TABLE IF NOT EXISTS alerts (
  alert_key text PRIMARY KEY CHECK (char_length(alert_key) <= 200),
  kind text NOT NULL CHECK (kind IN ('budget', 'breaker', 'kill', 'failure')),
  run_id text NULL,
  source text NULL,
  detail jsonb NOT NULL DEFAULT '{}',
  raised_at timestamptz NOT NULL,
  delivered text[] NOT NULL DEFAULT '{}' CHECK (delivered <@ ARRAY['log', 'table', 'slack'])
);
CREATE INDEX IF NOT EXISTS alerts_kind_raised_idx ON alerts (kind, raised_at);

-- Grants. Append-only tables get SELECT and INSERT only (the audit trail never changes).
GRANT SELECT, INSERT, UPDATE ON source_breakers, kill_switch, alerts TO relay_app;
GRANT SELECT, INSERT ON kill_switch_history, breaker_outcomes, run_budgets TO relay_app;
GRANT USAGE, SELECT ON SEQUENCE kill_switch_id_seq, kill_switch_history_id_seq, run_budgets_id_seq
  TO relay_app;

REVOKE UPDATE, DELETE, TRUNCATE ON kill_switch_history, breaker_outcomes, run_budgets
  FROM PUBLIC, relay_app, relay_decider, relay_learn;

-- The decider-role processes (resume, expire) run the guard: they write the ledger and alerts.
GRANT SELECT ON source_breakers, breaker_outcomes, kill_switch, kill_switch_history,
  run_budgets, alerts TO relay_decider;
GRANT INSERT ON run_budgets, alerts TO relay_decider;
GRANT UPDATE (delivered) ON alerts TO relay_decider;
GRANT USAGE, SELECT ON SEQUENCE run_budgets_id_seq TO relay_decider;

GRANT SELECT ON source_breakers, breaker_outcomes, kill_switch, kill_switch_history,
  run_budgets, alerts TO relay_learn;
