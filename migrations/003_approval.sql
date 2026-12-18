-- 003_approval: approval cards, decisions (first wins, immutable), draft POs, approval log
-- (SPEC-04 C5, BLUEPRINT A9.3, ADR-013). References only 001 tables; applies in any order
-- relative to 002, 004 and 005. No CONCURRENTLY: the runner wraps each file in a transaction.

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

CREATE TABLE approval_cards (
  offer_id text PRIMARY KEY REFERENCES opportunities (offer_id),
  run_id text NOT NULL,
  thread_id text NOT NULL,
  category text NOT NULL CHECK (category IN
    ('phones', 'laptops_computers', 'tablets_ereaders', 'tv_video', 'audio', 'cameras', 'gaming',
     'wearables', 'computer_parts_accessories', 'smart_home', 'home_appliances', 'kitchen',
     'home_furnishings', 'tools_outdoor', 'other')),
  channel text NOT NULL CHECK (char_length(channel) BETWEEN 1 AND 32),
  message_ts text NOT NULL CHECK (char_length(message_ts) BETWEEN 1 AND 32),
  posted_at timestamptz NOT NULL,
  effective_expires_at timestamptz NOT NULL,
  status text NOT NULL CHECK (status IN
    ('pending', 'decided', 'po_created', 'confirmed', 'po_refused', 'rejected', 'expired'))
);
CREATE INDEX approval_cards_status_idx ON approval_cards (status, effective_expires_at);
CREATE INDEX approval_cards_run_idx ON approval_cards (run_id);

CREATE TABLE decisions (
  offer_id text PRIMARY KEY REFERENCES approval_cards (offer_id),
  buyer_id text NOT NULL CHECK (buyer_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'),
  action text NOT NULL CHECK (action IN ('approve', 'reject', 'edit', 'expired')),
  quantity int NULL CHECK (quantity >= 1),
  reason text NULL CHECK (char_length(reason) <= 500),
  decided_at timestamptz NOT NULL,
  via text NOT NULL CHECK (via IN ('slack', 'console', 'system', 'demo')),
  UNIQUE (offer_id, action),
  -- The reserved-buyer rules and field rules of the `Decision` model (A4.7).
  CHECK (via <> 'system' OR (buyer_id = 'system:expiry' AND action = 'expired')),
  CHECK (via <> 'demo' OR buyer_id = 'system:demo'),
  CHECK (buyer_id <> 'system:expiry' OR via = 'system'),
  CHECK (buyer_id <> 'system:demo' OR via = 'demo'),
  CHECK (buyer_id NOT LIKE 'system:%' OR buyer_id IN ('system:expiry', 'system:demo')),
  CHECK ((action = 'edit') = (quantity IS NOT NULL)),
  CHECK (action NOT IN ('reject', 'expired') OR coalesce(char_length(reason), 0) >= 1),
  CHECK (action <> 'approve' OR reason IS NULL)
);

CREATE TABLE draft_po (
  offer_id text PRIMARY KEY,
  po_id text NOT NULL UNIQUE CHECK (po_id ~ '^DPO-[0-9a-f]{12}$'),
  buyer_id text NOT NULL,
  decision_action text NOT NULL CHECK (decision_action IN ('approve', 'edit')),
  quantity int NOT NULL CHECK (quantity >= 1),
  unit_price numeric(12, 2) NOT NULL CHECK (unit_price > 0),
  unit_shipping numeric(12, 2) NOT NULL CHECK (unit_shipping >= 0),
  po_value numeric(14, 2) NOT NULL CHECK (po_value >= 0),
  landed_cost numeric(14, 2) NOT NULL CHECK (landed_cost >= 0),
  category text NOT NULL CHECK (category IN
    ('phones', 'laptops_computers', 'tablets_ereaders', 'tv_video', 'audio', 'cameras', 'gaming',
     'wearables', 'computer_parts_accessories', 'smart_home', 'home_appliances', 'kitchen',
     'home_furnishings', 'tools_outdoor', 'other')),
  source text NOT NULL,
  url text NOT NULL,
  status text NOT NULL CHECK (status = 'draft'),
  created_at timestamptz NOT NULL,
  confirmation_claimed_at timestamptz NULL,
  -- A draft PO exists only for a stored approve or edit decision (S04-AC-21, INV-AC10).
  FOREIGN KEY (offer_id, decision_action) REFERENCES decisions (offer_id, action)
);
CREATE INDEX draft_po_category_created_idx ON draft_po (category, created_at);

-- Append-only; no payload column (never the raw Slack payload, trigger_id or response_url).
CREATE TABLE approval_log (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at timestamptz NOT NULL,
  offer_id text NOT NULL,
  event text NOT NULL CHECK (event IN
    ('card_posted', 'card_reused', 'card_updated', 'decision_recorded', 'decision_duplicate',
     'decision_refused', 'resumed', 'resume_noop', 'resume_anomaly', 'draft_po_created',
     'draft_po_refused', 'confirmation_posted')),
  actor text NOT NULL CHECK (char_length(actor) <= 80),
  via text NULL CHECK (via IN ('slack', 'console', 'system', 'demo')),
  code text NULL CHECK (char_length(code) <= 64),
  os_user text NULL CHECK (char_length(os_user) <= 64)
);
CREATE INDEX approval_log_offer_idx ON approval_log (offer_id, id);
CREATE UNIQUE INDEX approval_log_one_confirmation_idx
  ON approval_log (offer_id) WHERE event = 'confirmation_posted';

-- Grants (A9.3: this migration grants on its own four tables only).
GRANT SELECT ON approval_cards, decisions, draft_po, approval_log TO relay_decider;
GRANT INSERT ON decisions, approval_log TO relay_decider;
GRANT UPDATE (status) ON approval_cards TO relay_decider;

GRANT SELECT, INSERT ON approval_cards TO relay_ops;
GRANT UPDATE (status) ON approval_cards TO relay_ops;
GRANT SELECT, INSERT ON draft_po TO relay_ops;
GRANT UPDATE (confirmation_claimed_at) ON draft_po TO relay_ops;
GRANT SELECT ON decisions TO relay_ops;
GRANT SELECT, INSERT ON approval_log TO relay_ops;

GRANT SELECT ON approval_cards, decisions, draft_po, approval_log TO relay_app;
GRANT INSERT ON approval_log TO relay_app;

GRANT SELECT ON approval_cards, decisions, draft_po, approval_log TO relay_learn;

REVOKE UPDATE, DELETE, TRUNCATE ON decisions, approval_log
  FROM PUBLIC, relay_app, relay_decider, relay_ops, relay_learn;
