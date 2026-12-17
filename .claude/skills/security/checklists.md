# Security checklists (Relay)

Quick checklists per area. Rule definitions: `SKILL.md` and `docs/BLUEPRINT.md`.

## Scout node and feeds server (SEC-Q1, SEC-NET)
- [ ] Node constructor takes only the feeds port and the chat-model port
- [ ] Node code (not the model) calls `list_items`, `fetch_page`, `read_pricelist`; no tools on any chat call
- [ ] Untrusted text JSON-encoded inside `<untrusted_content>` delimiters; fixed system prompt
- [ ] Page and description caps applied before the model call; truncation logged
- [ ] Output validated as `Offer`; invalid and discount-only items dropped and logged (AC-3, AC-4)
- [ ] `fetch_page`: https, host allow-list, DNS checked for private ranges, manual redirects,
      size and time caps, per-source rate limit
- [ ] Feeds tools carry `readOnlyHint=True`; no tool writes anything

## Model nodes: normalise, value, critic (SEC-Q3)
- [ ] Inputs are validated `Offer` fields only, never raw pages
- [ ] Output parsed into a pydantic model with `extra="forbid"`, caps and ranges, then re-validated
- [ ] Numbers range-checked before becoming `Decimal`
- [ ] No tools bound to these models
- [ ] Critic output can only add flags with evidence

## Approval and act (SEC-Q2, SEC-SL, INV-AC10)
- [ ] Only these two nodes import or receive the ops port
- [ ] Card posting before `interrupt()` is idempotent by `offer_id`
- [ ] Resume carries a `Decision` built from the verified Slack user id
- [ ] Buyer and category permission checked on click and on modal submit
- [ ] Decision insert `ON CONFLICT (offer_id) DO NOTHING`; repeats are no-ops
- [ ] `create_draft_po` checks the approval record and upserts by `offer_id`
- [ ] Feed text escaped for mrkdwn in the card
- [ ] INV-AC10 test over the approval log exists and passes

## Persistence (SEC-SQL)
- [ ] Parameterised SQL everywhere; no string-built SQL
- [ ] Unique keys on `offer_id` for offers, cards, decisions, draft POs

## Config and secrets (SEC-SECRET, SEC-DEP)
- [ ] Keys are `SecretStr`, loaded in `bootstrap` only, absent from logs and traces
- [ ] conftest removes every key; unit tests open no sockets
- [ ] `.env` ignored; `.env.example` names only
- [ ] No new dependency outside P00; `litellm` pinned to a safe version, SDK only, telemetry off
