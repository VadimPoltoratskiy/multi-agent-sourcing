-- 002_valuation: sold_history (pgvector), stacker_versions (+ seeded v0-equal), valuations.
-- ADR-008, ADR-013, A9.1, A9.3. Never CREATE INDEX CONCURRENTLY: the runner wraps this file in a
-- transaction. Grants are for 002 tables only; roles are created idempotently (cluster-wide).

CREATE EXTENSION IF NOT EXISTS vector;

DO $$
DECLARE
  group_role text;
BEGIN
  FOREACH group_role IN ARRAY
    ARRAY['relay_valuation', 'relay_train', 'relay_app', 'relay_learn'] LOOP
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

CREATE TABLE sold_history (
  sold_id text PRIMARY KEY CHECK (sold_id ~ '^sh-[0-9]{7}$'),
  category text NOT NULL CHECK (category IN
    ('phones', 'laptops_computers', 'tablets_ereaders', 'tv_video', 'audio', 'cameras', 'gaming',
     'wearables', 'computer_parts_accessories', 'smart_home', 'home_appliances', 'kitchen',
     'home_furnishings', 'tools_outdoor')),
  brand text NOT NULL,
  model text NOT NULL,
  title text NOT NULL,
  condition text NOT NULL CHECK (condition IN
    ('new', 'open_box', 'refurbished', 'used', 'parts')),
  release_year int NULL,
  sold_price numeric(12, 2) NOT NULL CHECK (sold_price > 0),
  sold_at timestamptz NOT NULL,
  embedding vector(1536) NOT NULL,
  embed_model text NOT NULL,
  synth_seed int NULL
);
CREATE INDEX sold_history_embedding_idx ON sold_history
  USING hnsw (embedding vector_cosine_ops);
CREATE INDEX sold_history_category_sold_at_idx ON sold_history (category, sold_at);

CREATE TABLE stacker_versions (
  stacker_version text PRIMARY KEY CHECK (stacker_version ~ '^(stk-[0-9a-f]{12}|v0-equal)$'),
  status text NOT NULL CHECK (status IN ('fitted', 'active', 'rejected', 'superseded')),
  fitted_at timestamptz NULL,
  data_window jsonb NULL,
  rows jsonb NULL,
  min_n int NULL,
  fallback_categories jsonb NOT NULL DEFAULT '[]',
  weights jsonb NOT NULL,
  weights_hash text NULL,
  holdout_definition_hash text NULL,
  sold_history_hash text NULL,
  realised_sales_hash text NULL,
  classical_model_version text NULL,
  gate jsonb NULL,
  metrics jsonb NULL,
  activated_at timestamptz NULL,
  activated_by text NULL CHECK (char_length(activated_by) <= 64),
  activation_reason text NULL CHECK (char_length(activation_reason) <= 200),
  CHECK (stacker_version = 'v0-equal' OR (
    weights_hash IS NOT NULL AND holdout_definition_hash IS NOT NULL
    AND sold_history_hash IS NOT NULL))
);
-- Exactly one active version at any time.
CREATE UNIQUE INDEX stacker_versions_one_active ON stacker_versions ((true))
  WHERE status = 'active';

INSERT INTO stacker_versions (stacker_version, status, weights) VALUES
  ('v0-equal', 'active',
   '{"__global__": {"specialist": "0.333334", "rag": "0.333333", "classical": "0.333333"}}');

CREATE TABLE valuations (
  offer_id text PRIMARY KEY REFERENCES offers (offer_id),
  run_id text NOT NULL,
  specialist numeric(12, 2) NOT NULL CHECK (specialist > 0),
  rag numeric(12, 2) NOT NULL CHECK (rag > 0),
  classical numeric(12, 2) NOT NULL CHECK (classical > 0),
  blended numeric(12, 2) NOT NULL CHECK (blended > 0),
  spread numeric(12, 2) NOT NULL CHECK (spread >= 0),
  confidence numeric(5, 4) NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
  comparables jsonb NOT NULL CHECK (
    jsonb_typeof(comparables) = 'array'
    AND jsonb_array_length(comparables) BETWEEN 1 AND 10),
  rag_cited_ids jsonb NOT NULL CHECK (
    jsonb_typeof(rag_cited_ids) = 'array'
    AND jsonb_array_length(rag_cited_ids) BETWEEN 1 AND 10),
  stacker_version text NOT NULL REFERENCES stacker_versions (stacker_version),
  valued_at timestamptz NOT NULL,
  CHECK (blended BETWEEN least(specialist, rag, classical)
                     AND greatest(specialist, rag, classical)),
  CHECK (spread = greatest(specialist, rag, classical) - least(specialist, rag, classical))
);
CREATE INDEX valuations_run_idx ON valuations (run_id);

-- Grants (A9.3). No role gets TRUNCATE; only relay_train may DELETE (sold_history replace).
GRANT SELECT ON sold_history, stacker_versions TO relay_valuation;

GRANT SELECT, INSERT, DELETE ON sold_history TO relay_train;
GRANT SELECT, INSERT, UPDATE ON stacker_versions TO relay_train;

GRANT SELECT ON stacker_versions TO relay_app;
GRANT SELECT, INSERT, UPDATE ON valuations TO relay_app;

-- relay_learn reads everything and writes stacker activation only (refit, rollback).
GRANT SELECT ON sold_history, valuations, stacker_versions TO relay_learn;
GRANT INSERT, UPDATE ON stacker_versions TO relay_learn;
