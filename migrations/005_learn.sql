-- 005_learn: learn rows, run outcomes, realised sales, stacker activations, eval runs
-- (SPEC-06 Contracts, BLUEPRINT A9). References only 001 tables, so it applies in any order
-- relative to 002-004. No CONCURRENTLY: the runner wraps each file in a transaction.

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

CREATE TABLE learn_rows (
  offer_id text PRIMARY KEY REFERENCES offers (offer_id),
  run_id text NOT NULL,
  source text NOT NULL,
  category text NOT NULL CHECK (category IN
    ('phones', 'laptops_computers', 'tablets_ereaders', 'tv_video', 'audio', 'cameras', 'gaming',
     'wearables', 'computer_parts_accessories', 'smart_home', 'home_appliances', 'kitchen',
     'home_furnishings', 'tools_outdoor', 'other')),
  rank int NOT NULL,
  offer_price numeric(12, 2) NOT NULL,
  offer_quantity int NOT NULL,
  first_seen_at timestamptz NOT NULL,
  card_posted_at timestamptz NULL,
  action text NOT NULL CHECK (action IN ('approve', 'reject', 'edit', 'expired')),
  via text NOT NULL CHECK (via IN ('slack', 'console', 'system', 'demo')),
  reason text NULL CHECK (char_length(reason) <= 500),
  decided_at timestamptz NOT NULL,
  decided_quantity int NULL,
  draft_po boolean NOT NULL,
  blended numeric(12, 2) NOT NULL,
  specialist numeric(12, 2) NOT NULL,
  rag numeric(12, 2) NOT NULL,
  classical numeric(12, 2) NOT NULL,
  spread numeric(12, 2) NOT NULL,
  stacker_version text NOT NULL,
  expected_margin_per_unit numeric(12, 2) NOT NULL,
  critic_status text NOT NULL CHECK (critic_status IN ('ok', 'unavailable')),
  critic_flags jsonb NOT NULL DEFAULT '[]',
  recorded_at timestamptz NOT NULL
);
CREATE INDEX learn_rows_decided_at_idx ON learn_rows (decided_at);
CREATE INDEX learn_rows_run_idx ON learn_rows (run_id);

CREATE TABLE run_outcomes (
  run_id text PRIMARY KEY,
  source text NOT NULL,
  route text NOT NULL CHECK (route IN
    ('approvals', 'no_new_offers', 'none_passed', 'empty_shortlist')),
  offers_seen int NOT NULL,
  new_offers int NOT NULL,
  dropped_by_rule jsonb NOT NULL DEFAULT '{}',
  surfaced int NOT NULL,
  approved int NOT NULL,
  edited int NOT NULL,
  rejected int NOT NULL,
  expired int NOT NULL,
  draft_pos int NOT NULL,
  tokens bigint NOT NULL,
  cost_usd numeric(14, 6) NOT NULL,
  steps int NOT NULL,
  completed_at timestamptz NOT NULL
);

CREATE TABLE realised_sales (
  offer_id text PRIMARY KEY REFERENCES offers (offer_id),
  sold_at timestamptz NOT NULL,
  units_sold int NOT NULL CHECK (units_sold >= 0),
  units_returned int NOT NULL CHECK (units_returned >= 0),
  unit_sale_price numeric(12, 2) NOT NULL CHECK (unit_sale_price > 0),
  origin text NOT NULL CHECK (origin IN ('synthetic', 'import')),
  batch_id text NOT NULL,
  imported_at timestamptz NOT NULL
);
CREATE INDEX realised_sales_sold_at_idx ON realised_sales (sold_at);

-- Append-only: activation records of the stacker (refit, rollback, forced, reconciled).
CREATE TABLE stacker_activations (
  id bigserial PRIMARY KEY,
  activated_at timestamptz NOT NULL,
  from_version text NULL,
  to_version text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('refit', 'rollback', 'forced', 'reconciled')),
  actor text NOT NULL CHECK (char_length(actor) <= 64),
  reason text NOT NULL CHECK (char_length(reason) <= 200)
);
CREATE INDEX stacker_activations_at_idx ON stacker_activations (activated_at, id);

-- Append-only: one row per `relay eval` run. `eval_id` is not unique (two runs on the same
-- injected clock share it).
CREATE TABLE eval_runs (
  id bigserial PRIMARY KEY,
  eval_id text NOT NULL,
  started_at timestamptz NOT NULL,
  provider text NOT NULL,
  models jsonb NOT NULL,
  specialist_provider text NOT NULL,
  stacker_version text NOT NULL,
  set_hashes jsonb NOT NULL,
  window_start timestamptz NOT NULL,
  window_end timestamptz NOT NULL,
  metrics jsonb NOT NULL,
  gates jsonb NOT NULL,
  exit_code int NOT NULL,
  cost_usd numeric(14, 6) NOT NULL,
  complete boolean NOT NULL
);

-- Grants (A9.3: this migration grants on its own five tables only).
GRANT SELECT, INSERT ON learn_rows, run_outcomes TO relay_app, relay_decider;

GRANT SELECT ON learn_rows, run_outcomes, realised_sales, stacker_activations, eval_runs
  TO relay_learn;
GRANT INSERT ON realised_sales, stacker_activations, eval_runs TO relay_learn;
GRANT UPDATE ON realised_sales TO relay_learn;
GRANT USAGE, SELECT ON SEQUENCE stacker_activations_id_seq, eval_runs_id_seq TO relay_learn;

REVOKE UPDATE, DELETE, TRUNCATE ON stacker_activations, eval_runs
  FROM PUBLIC, relay_app, relay_decider, relay_learn;
REVOKE DELETE, TRUNCATE ON learn_rows, run_outcomes, realised_sales
  FROM PUBLIC, relay_app, relay_decider, relay_learn;
