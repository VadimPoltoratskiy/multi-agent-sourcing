-- 001_core: runs, offers, opportunities, dropped_offers, model_usage (BLUEPRINT A9.2, A9.3).
-- Never CREATE INDEX CONCURRENTLY here: the runner wraps each file in a transaction.

CREATE EXTENSION IF NOT EXISTS vector;

DO $$
DECLARE
  group_role text;
BEGIN
  FOREACH group_role IN ARRAY ARRAY['relay_app', 'relay_decider', 'relay_ops', 'relay_learn'] LOOP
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

CREATE TABLE runs (
  run_id text PRIMARY KEY,
  source text NOT NULL,
  status text NOT NULL CHECK (status IN
    ('running', 'awaiting_approval', 'completed', 'stopped', 'failed', 'skipped')),
  stop_reason text NULL CHECK (stop_reason IN
    ('killed_global', 'killed_source', 'budget_tokens', 'budget_cost', 'budget_steps',
     'budget_deadline', 'source_unavailable')),
  skip_reason text NULL CHECK (skip_reason IN
    ('breaker_open', 'killed_global', 'killed_source', 'overlap')),
  failure_reason text NULL CHECK (failure_reason IN
    ('resume_attempts_exhausted', 'source_unknown')),
  trial boolean NOT NULL DEFAULT false,
  resume_attempts int NOT NULL DEFAULT 0,
  started_at timestamptz NOT NULL,
  ended_at timestamptz NULL,
  totals jsonb NOT NULL DEFAULT '{}',
  updated_at timestamptz NOT NULL
);
CREATE INDEX runs_status_idx ON runs (status);
CREATE INDEX runs_source_started_idx ON runs (source, started_at);

CREATE TABLE offers (
  offer_id text PRIMARY KEY CHECK (offer_id ~ '^[0-9a-f]{64}$'),
  source text NOT NULL,
  first_run_id text NOT NULL,
  url text NOT NULL,
  title text NOT NULL,
  price numeric(12, 2) NOT NULL CHECK (price > 0),
  quantity int NOT NULL CHECK (quantity >= 1),
  condition text NOT NULL CHECK (condition IN
    ('new', 'open_box', 'refurbished', 'used', 'parts')),
  shipping numeric(12, 2) NULL,
  expires_at timestamptz NULL,
  first_seen_at timestamptz NOT NULL
);
CREATE INDEX offers_source_seen_idx ON offers (source, first_seen_at);

CREATE TABLE opportunities (
  offer_id text PRIMARY KEY REFERENCES offers (offer_id),
  run_id text NOT NULL,
  source text NOT NULL,
  category text NOT NULL CHECK (category IN
    ('phones', 'laptops_computers', 'tablets_ereaders', 'tv_video', 'audio', 'cameras', 'gaming',
     'wearables', 'computer_parts_accessories', 'smart_home', 'home_appliances', 'kitchen',
     'home_furnishings', 'tools_outdoor', 'other')),
  rank_position int NOT NULL,
  rank_score numeric(14, 2) NOT NULL,
  opportunity jsonb NOT NULL,
  recorded_at timestamptz NOT NULL
);
CREATE INDEX opportunities_run_idx ON opportunities (run_id);
CREATE INDEX opportunities_category_idx ON opportunities (category);

CREATE TABLE dropped_offers (
  id bigserial PRIMARY KEY,
  run_id text NOT NULL,
  source text NOT NULL,
  stage text NOT NULL CHECK (stage IN ('scout', 'normalise', 'value', 'margin_risk', 'rank')),
  offer_id text NULL,
  item_ref text NULL,
  reason text NOT NULL,
  detail text NOT NULL CHECK (char_length(detail) <= 200),
  failed jsonb NULL,
  category text NULL,
  blended numeric(12, 2) NULL,
  expected_margin numeric(12, 2) NULL,
  expected_margin_total numeric(14, 2) NULL,
  confidence numeric(5, 4) NULL,
  rank_score numeric(14, 2) NULL,
  dropped_at timestamptz NOT NULL,
  dedup_key text GENERATED ALWAYS AS (coalesce(offer_id, item_ref)) STORED,
  CHECK (offer_id IS NOT NULL OR item_ref IS NOT NULL),
  UNIQUE (run_id, stage, dedup_key)
);
CREATE INDEX dropped_offers_dropped_at_idx ON dropped_offers (dropped_at);
CREATE INDEX dropped_offers_stage_reason_idx ON dropped_offers (stage, reason);

CREATE TABLE model_usage (
  call_id text PRIMARY KEY,
  run_id text NOT NULL,
  source text NOT NULL,
  node text NOT NULL,
  attempt int NOT NULL,
  model text NOT NULL,
  input_tokens int NOT NULL,
  output_tokens int NOT NULL,
  cost_usd numeric(14, 6) NOT NULL,
  refused text NULL CHECK (refused IN ('tokens', 'cost')),
  at timestamptz NOT NULL
);
CREATE INDEX model_usage_run_idx ON model_usage (run_id);

-- Grants (A9.3). No role gets DELETE or TRUNCATE on these tables.
GRANT SELECT, INSERT, UPDATE ON runs, offers, opportunities, dropped_offers, model_usage
  TO relay_app;
GRANT USAGE, SELECT ON SEQUENCE dropped_offers_id_seq TO relay_app;

GRANT SELECT ON offers, opportunities, dropped_offers TO relay_decider;
GRANT SELECT, INSERT, UPDATE ON runs TO relay_decider;
GRANT SELECT, INSERT ON model_usage TO relay_decider;

GRANT SELECT ON offers, opportunities TO relay_ops;

GRANT SELECT ON runs, offers, opportunities, dropped_offers, model_usage TO relay_learn;
