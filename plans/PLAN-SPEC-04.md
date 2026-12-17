# PLAN-SPEC-04: Human approval, single resume path and draft purchase orders
Spec: specs/SPEC-04-approval.md
Phases: P04
Execution mode: multi
Depends-on phases: P00, P03

Binding inputs: `docs/BLUEPRINT.md` revision 4 (§2 ownership, §3 SEC-Q2 / SEC-SL / INV-AC10 /
IDEM-01, §4 ports, §5.4 resume, §8 roles), `specs/CLARIFICATIONS.md` Parts A, B, D, ADR-002,
ADR-003, ADR-006, ADR-010, ADR-011, ADR-013, ADR-014, `docs/research/R-01-langgraph.md`,
`R-02-mcp.md`, `R-04-slack.md`. PLAN-00 is written in parallel: this plan uses the BLUEPRINT
§4 / §4.1 names and the spec's Contracts; everything it needs from P00 beyond them is a change
request under Open questions (OQ-1..OQ-10).

## Goal
Post one evidence-rich approval card per surfaced opportunity and pause its branch durably; let
an authorised buyer approve, reject with a reason or edit the quantity (Slack or console), keep
only the first decision, and resume exactly that branch through one resume path that creates
exactly one draft PO and one confirmation on approve/edit. Expire undecided cards and reconcile
decided-but-unresumed ones; make "no action without approval" structural and tested (INV-AC10);
supply committed spend per category and month from draft POs to SPEC-03.

## Phase P04: Human approval (wave 2)
Owned paths (BLUEPRINT §2 P04 rows, expanded):
- `config/buyers.yaml`, `config/slack-manifest.yaml`
- `migrations/003_approval.sql`
- `src/relay_sourcing/graph/nodes/approval.py`, `src/relay_sourcing/graph/nodes/act.py`
- `src/relay_sourcing/adapters/mcp_ops.py`, `src/relay_sourcing/adapters/slack_app.py`,
  `src/relay_sourcing/adapters/slack_cards.py`, `src/relay_sourcing/adapters/console_slack.py`,
  `src/relay_sourcing/adapters/postgres/approval.py`
- `src/relay_sourcing/mcp_servers/ops.py`
- `src/relay_sourcing/bootstrap/wire_approval.py`, `src/relay_sourcing/bootstrap/resume.py`,
  `src/relay_sourcing/bootstrap/slack.py`, `src/relay_sourcing/bootstrap/decide.py`,
  `src/relay_sourcing/bootstrap/expire.py`
- `tests/unit/approval/**`, `tests/integration/test_approval_*.py`, `tests/live/test_approval_*.py`

P00 stubs (final signatures, replaced here, never re-signed): `graph/nodes/approval.py`,
`graph/nodes/act.py`, `mcp_servers/ops.py`, `adapters/mcp_ops.py`, `bootstrap/wire_approval.py`.

Concurrent phases in this wave: none (P04 runs alone in wave 2). Wave-1 phases P01, P02, P03, P05
have landed; P04 reads but never edits their paths (notably `graph/guard.py` [P05],
`fixtures/feeds/**` [P01], `config/risk.yaml` [P03]).

Assumption (OQ-11): the pure approval rules shared by the decision path (bootstrap) and ops-mcp
(mcp_servers) have no P04 `domain/` file in BLUEPRINT §2. Until a BLUEPRINT amendment adds
`src/relay_sourcing/domain/approval.py [P04]`, they live in `adapters/slack_cards.py` (I/O-free
section "approval rules"), which both `bootstrap` and `mcp_servers` may import (ARCH-05, ARCH-06).
If the amendment lands first, T1 writes the rules there instead and nothing else changes.

### P04-T1: Approval rules, buyers registry, buyers file and Slack manifest
- Action: Pure, I/O-free rules in `adapters/slack_cards.py` (section "approval rules"; see OQ-11)
  plus a YAML loader:
  - `Buyer` / `BuyerRegistry` pydantic models (`extra="forbid"`); `load_buyers(path, categories)`
    validates every S04-AC-25 rule (duplicate `buyer_id`, duplicate `(team_id, user_id)`, unknown
    category or `other`, `max_po` missing or <= 0, any id starting `system:`), raising one error
    that names the offending entry; lookups `by_slack(team_id, user_id)` and `by_id(buyer_id)`.
  - `effective_expiry(expires_at, posted_at, ttl_h)` = min rule, TTL only when `expires_at` is None
    (S04-AC-19).
  - `validate_quantity(text, offer_quantity)` (integer 1..offer quantity, rejects `2.5`, `0`, `-1`,
    non-numeric) and `clean_reason(text, required)` (trim, strip C0/C1 except newline and bidi
    overrides via `domain/text.py`, 1..500 for reject, <= 500 for edit), returning field-level
    refusal codes `refused:quantity` / `refused:reason` (S04-AC-16).
  - `po_value(quantity, unit_price)` (shipping excluded) and `landed_cost(quantity, unit_price,
    unit_shipping)`; `within_max_po(value, max_po)` with equality accepted (S04-AC-17).
  - `committed_spend_from(draft_pos, category, period)` (sum of landed cost of draft POs of that
    category whose `created_at` falls in the UTC calendar month `YYYY-MM`; `0.00` and count 0 when
    none) used by the in-memory test store and as the oracle of the Postgres contract test
    (S04-AC-37).
  - `po_id(offer_id)` = `DPO-` + first 12 hex; `console_ts(offer_id)` from sha256 (determinism).
  - All money `Decimal`, quantised to 2 places; no clock reads (time passed in) (ARCH-01 spirit,
    Step 5 Money).
  - `config/buyers.yaml`: two fixture buyers with placeholder Slack ids, categories from the
    15-value enum (never `other`), `max_po` `5000.00` and `2500.00` (C4).
  - `config/slack-manifest.yaml`: name "Relay", bot scopes exactly `[chat:write]`, interactivity
    on (placeholder request URL), `socket_mode_enabled: true`, no `event_subscriptions`, no
    `slash_commands`, no user scopes, no tokens (C11).
- Owned paths: `src/relay_sourcing/adapters/slack_cards.py` (rules section),
  `config/buyers.yaml`, `config/slack-manifest.yaml`, `tests/unit/approval/test_rules.py`,
  `tests/unit/approval/test_manifest.py`
- Depends-on: none
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-25: each invalid variant (duplicate id, duplicate Slack pair, unknown category, `other`,
    `max_po` 0 and missing, `system:expiry`, `system:demo`, `system:x`) raises with the entry named;
    the shipped `config/buyers.yaml` loads against `config/categories.yaml`.
  - S04-AC-19: `expires_at` earlier, later and absent relative to card time + 24 h give the
    expected effective expiry.
  - S04-AC-16: quantities `0`, `-1`, `2.5`, `abc`, offer quantity + 1 refused `refused:quantity`;
    reasons `""`, `"   "`, 501 chars refused `refused:reason`; a reason with `\x07` and U+202E is
    stored without them; a newline is kept.
  - S04-AC-17: value equal to `max_po` accepted, one cent over refused; shipping never in value.
  - S04-AC-37: draft POs in two categories and two months give the hand-summed landed cost for
    (category, month); another month or category gives `0.00`.
  - S04-AC-35: manifest parses with `yaml.safe_load`; bot scopes equal `["chat:write"]`;
    interactivity and Socket Mode on; no event subscriptions, slash commands or user scopes; no
    string matches the SEC-SECRET token patterns (`xox[baprs]-`, `xapp-`, ...).
- Test command: `uv run pytest -q tests/unit/approval/test_rules.py tests/unit/approval/test_manifest.py -k "test_s04_ac25_ or test_s04_ac19_ or test_s04_ac16_ or test_s04_ac17_ or test_s04_ac37_ or test_s04_ac35_"`
- Known gotchas: Money is `Decimal` everywhere, never float; quantise before comparing with
  `max_po`. `int("2.5")` raises but `int(" 8 ")` succeeds: decide trimming explicitly and test it.
  `-k s04_ac1` would also match `s04_ac10..19`: always select with the trailing underscore. Reserved
  prefix check is on `system:` (any suffix). `yaml.safe_load` only (no `yaml.load`).

### P04-T2: Card rendering (Block Kit and console) and the console poster
- Action: In `adapters/slack_cards.py` (rendering section): `build_card_view(opportunity,
  effective_expires_at) -> CardView` (pure), then `to_blocks(view) -> (fallback_text, blocks)` and
  `to_console_lines(view) -> list[str]` from the same view so both carry identical content (C6);
  `final_view(...)` for approve/edit (`Draft PO DPO-… created: N × $P = $T, by <buyer>. Nothing was
  sent to the supplier.`), reject, expired and `po_refused` states, without the actions block.
  `escape_mrkdwn` escapes `&`, `<`, `>` (in that order) for every feed-, model-, comparable- and
  buyer-derived string; caps: header 150, comparables 5 x title 80, quote 120 (ellipsis),
  description 300; link label fixed "Open offer" and only for an `https` URL (else escaped text);
  buttons Approve (primary, confirm dialog "Create a draft PO for N units, total $T? Nothing is
  sent to the supplier."), Edit quantity, Reject (danger), each `value` = `offer_id` only; modal
  builders with `private_metadata = {"offer_id": ...}` only; "Critic unavailable" for verdict
  status `unavailable`, "No critic flags" for none; footer short `offer_id`, source, run id.
  `adapters/console_slack.py`: `ConsolePoster` with `post(card) -> MessageRef(channel="console",
  ts=console_ts(offer_id))` and `update(ref, view)` writing to an injected text stream (stdout in
  production), no network (ADR-011, S04-AC-28 card part).
- Owned paths: `src/relay_sourcing/adapters/slack_cards.py` (rendering section),
  `src/relay_sourcing/adapters/console_slack.py`, `tests/unit/approval/test_cards.py`
- Depends-on: P04-T1
- Skills: security, python-architecture
- Acceptance:
  - S04-AC-5: rendered Block Kit JSON and console lines each contain title, source, condition,
    category, unit price × quantity = total and landed cost total, specialist, RAG, classical,
    blended, spread (and % of blended), confidence, `stacker_version`, every margin breakdown line
    with shipping source, up to 5 comparables with sold price and date, every critic flag with its
    quote (and "Critic unavailable" for `unavailable`), the effective expiry; every button value
    and modal `private_metadata` equals the `offer_id` exactly; at most 10 section fields.
  - S04-AC-6: a title `<!channel> <https://evil.example|click> & co` (and the same in a critic quote,
    comparable title, reject reason) renders as `&lt;!channel&gt; &lt;https://evil.example|click&gt; &amp; co`
    in card, final state and confirmation; no `<!`, `<@`, `<#` or `<http` sequence survives from
    untrusted text.
  - S04-AC-28 (card part): console lines equal the Block Kit text content item by item.
- Test command: `uv run pytest -q tests/unit/approval/test_cards.py -k "test_s04_ac5_ or test_s04_ac6_ or test_s04_ac28_"`
- Known gotchas: Escape `&` first or `&lt;` becomes `&amp;lt;`. Header block is `plain_text`
  (no mrkdwn), still capped at 150. Slack section `fields` max 10, text max 3000; modal title max
  24 chars, so never put the offer title in a modal title (R-04 §2, §7). Button text may truncate
  near 30 chars. Money formatted from `Decimal`, never float. Untrusted text first goes through
  `domain/text.py` sanitising (strip controls and bidi) before escaping.

### P04-T3: ops-mcp server and the ops client adapter
- Action: `mcp_servers/ops.py`: `build_server(deps: OpsServerDeps) -> MCPServer` (mcp 2.x,
  `MCPServer`) exposing exactly `post_approval_card`, `update_card`, `create_draft_po`,
  `post_confirmation` (C7) with pydantic inputs and outputs, annotations
  `read_only_hint=False, destructive_hint=False, idempotent_hint=True` (documentation only).
  `OpsServerDeps` holds an `OpsStore` Protocol (defined in this module: card get/insert-first-wins,
  card status update, decision read, stored offer + opportunity read, draft PO upsert in one
  transaction, confirmation claim, log append), a poster (`post` / `update` callables, Slack or
  console), the `BuyerRegistry`, `now`, `ttl_h`. Handlers re-validate every argument (`offer_id`
  `^[0-9a-f]{64}$`, opportunity as `Opportunity`, status enum) and return the C7 error shape
  `{"error": {"code", "offer_id"}}` (never SQL, stack traces, tokens or Slack raw errors):
  - `post_approval_card`: existing card row with a message ref -> `reused: true`, log
    `card_reused`, no post (S04-AC-1); else render (T2), post with unfurl off, then insert the card
    row (`offer_id` PK, `run_id`, `thread_id = run_id`, top-level `category`, channel, ts,
    `posted_at = now()`, `effective_expires_at` per T1, status `pending`) first-wins, log
    `card_posted` (S04-AC-19, S04-AC-32).
  - `create_draft_po(offer_id)`: one store transaction: load decision; refuse `not_approved` unless
    `approve`/`edit`; derive quantity (approve: stored offer quantity; edit: decision quantity);
    refuse `quantity_exceeds_offer`; refuse `exceeds_max_po` against the deciding buyer's `max_po`
    (OQ-13 for `system:demo`); compute `po_value`, `unit_shipping` from the stored margin,
    `landed_cost`; upsert by `offer_id` returning the same row on repeat; set card status
    `po_created`; log `draft_po_created` / `draft_po_refused` with code (S04-AC-20, AC-11).
  - `post_confirmation(offer_id)`: refuse `not_approved` / `no_draft_po`; claim once (draft PO
    `confirmation_claimed_at` set only when null), update the card to the confirmed final state
    with unfurl off, set status `confirmed`, log `confirmation_posted`; a repeat returns
    `reused: true` and posts nothing; a Slack failure releases the claim and returns
    `slack_unavailable` (S04-AC-22, OQ-15).
  - `update_card(offer_id, status, code)`: `rejected` / `expired` / `po_refused` only, final view
    without buttons, log `card_updated` (errors such as `message_not_found` logged with a code, no
    retry loop).
  - `main()` reads `OpsSettings` (`env_file=None`), opens the ops-role pool, picks the Slack or
    console poster by `RELAY_SLACK_MODE`, loads buyers, runs stdio; logs to stderr only.
  `adapters/mcp_ops.py`: `McpOpsClient` implementing the `OpsClient` port over an injected MCP
  `Client` (in-memory in tests, stdio child in production): `call_tool`, validate
  `structured_content` into the domain models, map refusal codes to a typed refusal result and
  `store_unavailable` / `slack_unavailable` / transport errors to an exception (so the branch fails
  with its checkpoint kept). The client never exposes a tool list to any model (SEC-Q2).
  `tests/unit/approval/conftest.py`: `InMemoryOpsStore` (reads decisions through the
  `DecisionStore` port fake from `adapters/fakes.py`; seeded offer/opportunity rows), a
  `RecordingPoster` spy (records every post/update kwarg), an `Opportunity` factory with valid
  SPEC-02/03 fields, and an `ops_client` fixture = `McpOpsClient(Client(build_server(deps)))`.
- Owned paths: `src/relay_sourcing/mcp_servers/ops.py`, `src/relay_sourcing/adapters/mcp_ops.py`,
  `tests/unit/approval/conftest.py`, `tests/unit/approval/test_ops_server.py`
- Depends-on: P04-T2
- Skills: mcp-builder, security, python-architecture
- Acceptance:
  - S04-AC-33: `list_tools()` on the in-memory client returns exactly the four names.
  - S04-AC-1 (server part): a second `post_approval_card` for the same `offer_id` returns the stored
    ref with `reused: true`, the poster records one post, the log has `card_reused`.
  - S04-AC-19 (stored): the card row's `effective_expires_at` follows the min rule with the
    injected clock.
  - S04-AC-20: reject decision -> `not_approved`; edit 8 -> quantity 8, `landed_cost` = 8 x (price
    + shipping used); approve -> offer quantity; value above `max_po` -> `exceeds_max_po`; repeat ->
    same `po_id`; tool args beyond `offer_id` are ignored.
  - AC-11 (unit): three `create_draft_po` calls leave one draft PO row.
  - S04-AC-22: `post_confirmation` without decision -> `not_approved`, without draft PO ->
    `no_draft_po`; called twice posts once.
  - S04-AC-32 (ops events): `card_posted`, `card_reused`, `card_updated`, `draft_po_created`,
    `draft_po_refused`, `confirmation_posted` appear once each per call with actor and code.
  - AC-10 (server part): with no decision row, `create_draft_po` and `post_confirmation` refuse and
    the poster records no confirmation.
- Test command: `uv run pytest -q tests/unit/approval/test_ops_server.py -k "test_s04_ac33_ or test_s04_ac1_ or test_s04_ac19_ or test_s04_ac20_ or test_ac11_ or test_s04_ac22_ or test_s04_ac32_ or test_ac10_"`
- Known gotchas: mcp 2.x does not validate tool arguments before the handler: validate inside
  every handler (R-02 §2). Unexpected exceptions become a sanitised `-32603`; return C7 error
  results for expected refusals, and catch both `MCPError` and `is_error` on the client side
  (R-02 §4a). Never `print()` in the server: stdout is the protocol channel. Use `Client(server,
  raise_exceptions=True)` in tests only. Concurrent `call_tool` from sibling `Send` branches on one
  client: verify in the spike or serialise calls with an `asyncio.Lock` inside `McpOpsClient`. The
  crash window between the Slack post and the card insert can produce one duplicate card
  (accepted, C-10); the decision PK still bounds POs to one. Slack responses (`channel`, `ts`) are
  shape-validated before storage. `RELAY_NOW` must reach the ops child env when set (fixed clock).

### P04-T4: Approval node and act helpers
- Action: `graph/nodes/approval.py`: the factory P00 pinned (`ApprovalDeps`: `ops: OpsClient`,
  `decisions: DecisionStore`, `now`; OQ-8) returning an async node for one `Send` payload
  (opportunity, run id). Body, in order: `await deps.ops.post_approval_card(opportunity)`
  (idempotent, before the interrupt, S04-AC-2); `value = interrupt({"offer_id": offer_id})` (payload
  is only the id, never inside `try/except`); if `value != offer_id` -> log `resume_anomaly`
  (code `offer_mismatch`) via `DecisionStore`, return no decision; `decision = await
  deps.decisions.approval_for(offer_id)`; none -> `resume_anomaly` (`no_decision`), return; route on
  the stored `decision.action` enum only (P1, ARCH-08): approve/edit ->
  `act.create_po_and_confirm(deps.ops, offer_id)`; reject/expired -> `act.close_card(deps.ops,
  offer_id, status)`. Return `{"decisions": {offer_id: decision}}` (S04-AC-31) plus the step/usage
  convention P00 pins (no model call, zero usage). No `ChatModel` dependency.
  `graph/nodes/act.py`: `create_po_and_confirm` calls `create_draft_po` then, only on success,
  `post_confirmation`; on a refusal calls `update_card(offer_id, "po_refused", code)` and never
  `post_confirmation` (S04-AC-23); `close_card` calls `update_card` once with the final status and
  never `create_draft_po` (S04-AC-24). Only these two graph modules reference `OpsClient` (SEC-Q2).
  Tests build the fixed graph from `graph/build.py` with fakes and `InMemorySaver`, seed
  opportunities at rank with `aupdate_state(cfg, ..., as_node="rank")`, run to the interrupts, and
  resume directly with `Command(resume={interrupt_id: offer_id})`.
- Owned paths: `src/relay_sourcing/graph/nodes/approval.py`, `src/relay_sourcing/graph/nodes/act.py`,
  `tests/unit/approval/conftest.py` (adds the graph fixture), `tests/unit/approval/test_approval_node.py`
- Depends-on: P04-T3
- Skills: python-architecture, security
- Acceptance:
  - AC-9 (unit): three opportunities give three card posts on the poster spy, three pending
    interrupts, each payload exactly `{"offer_id": ...}`, run paused with its checkpoint.
  - S04-AC-2: in the recorded call order the card post precedes the interrupt; payload keys equal
    `{"offer_id"}`.
  - S04-AC-1: resuming one of three branches re-executes the pending siblings, post count stays 3,
    log shows `card_reused`.
  - S04-AC-3: stored decision `reject` with a resume value for the same offer -> no
    `create_draft_po`, card updated `rejected`.
  - S04-AC-4: resume with no stored decision, and with a mismatched `offer_id` -> no gated call,
    `resume_anomaly` logged with the `offer_id`.
  - S04-AC-23: approve -> call order `create_draft_po`, `post_confirmation`; a refused PO ->
    `update_card(po_refused, code)`, no confirmation.
  - S04-AC-24: reject and expired -> one `update_card` with the final status, no `create_draft_po`.
  - S04-AC-31: after all branches finish, state `decisions` has one entry per opportunity equal to
    the stored rows.
  - AC-10 (unit): with no decision rows the ops spy records zero `create_draft_po` and
    `post_confirmation` calls.
  - AC-11 (crash): a fake ops client that raises once after `create_draft_po` succeeded; re-running
    the branch (`ainvoke(None)`) leaves one draft PO and one confirmation.
- Test command: `uv run pytest -q tests/unit/approval/test_approval_node.py -k "test_ac09_ or test_s04_ac2_ or test_s04_ac1_ or test_s04_ac3_ or test_s04_ac4_ or test_s04_ac23_ or test_s04_ac24_ or test_s04_ac31_ or test_ac10_ or test_ac11_"`
- Known gotchas: On resume the node restarts from its first line, and every still-pending sibling
  re-executes up to its interrupt (R-01 §3): nothing before `interrupt()` may be non-idempotent;
  `post_approval_card` must be the only call there. Never wrap `interrupt()` in `except
  Exception`. One `interrupt()` per node. Resume only with an id map (`{interrupt_id: offer_id}`);
  a bare value with several pending interrupts is ambiguous. Pick one invoke output shape
  (`version="v2"` or v1) and wrap it in one test helper (R-01 §7). The `decisions` key needs the
  dict-merge reducer P00 pins; `Decision` must be on the checkpoint serde allowlist (P00). If
  `as_node="rank"` seeding conflicts with the P05 guard's budget state, seed `budget` and `run_id`
  in the same `aupdate_state` call. ARCH-03: the node imports `domain`, `ports`, `langgraph` only.

### P04-T5: Decision path, resume path and approval wiring
- Action: `bootstrap/resume.py` holds the single decision path and the single resume path
  (BLUEPRINT §5.4), used by `serve-slack`, `decide`, `expire`, the schedule sweep and the demo:
  - `DecisionRequest` (actor identity: verified Slack `(team_id, user_id)`, console `buyer_id` +
    OS user, `system:expiry`, `system:demo`; `offer_id`; action; raw quantity and reason text;
    `via` set by the entry point) and `ResumeRuntime` (compiled graph, `DecisionStore`, `OpsState`,
    `BuyerRegistry`, `thread_lock(thread_id)` async context manager, `now`, `providers_are_fake`).
  - `decide(req, rt) -> DecisionOutcome` runs the checks in the spec's flowchart order, failing
    closed at the first failure: entry-point verification (demo: `via=demo` requires buyer
    `system:demo` and fake model and specialist providers, S04-AC-36) -> actor in `buyers.yaml` or
    the right system buyer -> pending card for `offer_id` -> stored card category in the buyer's
    categories (system buyers skip) -> before effective expiry (sweep: at or after it, S04-AC-18) ->
    quantity, reason, `max_po` (T1 rules against the stored offer quantity and unit price) ->
    `record_decision` (first wins; card status `decided` in the same store call). Every outcome is
    logged (`decision_recorded`, `decision_duplicate`, `decision_refused` + code). Duplicate ->
    `already_decided` (no resume, S04-AC-9). First decision -> read the run through `OpsState`:
    `stopped`/`failed` -> `recorded_run_stopped`, no resume, no card update (S04-AC-41); else
    `resume_offer`. Store failure before record -> `store_unavailable`; any failure after record ->
    `recorded_resume_pending`.
  - `resume_offer(offer_id, rt)`: thread from the card row (never a payload), inside
    `rt.thread_lock(thread_id)`: `aget_state`, find the pending interrupt whose value holds
    `offer_id`; none -> log `resume_noop`, return success (S04-AC-12); else
    `ainvoke(Command(resume={interrupt.id: offer_id}), cfg, durability="sync")`, log `resumed`; then
    `aget_state` again and, when no interrupt, no next node and no `stop_reason`, call
    `OpsState.mark_run(run_id, "completed")` (S04-AC-34). Never writes `stopped` (D18).
  - `sweep(rt, now, mode)` (shared by `relay expire` and the `relay schedule` child): for each
    pending card past effective expiry with no decision, `decide()` with `action=expired`,
    `buyer=system:expiry`, `via=system`, reason `effective expiry <iso> passed` (S04-AC-26); for
    each decided card whose interrupt is still pending, `resume_offer` unless the run is
    `stopped`/`failed` (S04-AC-27); report mode lists orphaned approvals (approve/edit, no draft PO,
    and no pending interrupt or a `stopped`/`failed` run) with buyer, action, `decided_at` and stop
    reason, recording and resuming nothing (S04-AC-39); dry-run lists without acting.
  `bootstrap/wire_approval.py`: `provide(...)` with the P00 signature (OQ-6): builds `ApprovalDeps`
  (real `McpOpsClient` over the ops-mcp child spawned by `bootstrap/common.py` with the ops env
  allow-list, or fakes), the `DecisionStore` (Postgres in T8, fake until then) that
  `bootstrap/common.py` also hands to the margin_risk deps for committed spend, the `ResumeRuntime`
  factory, the Postgres or in-memory `thread_lock`, and the decision-path entry the P00 demo uses.
- Owned paths: `src/relay_sourcing/bootstrap/resume.py`, `src/relay_sourcing/bootstrap/wire_approval.py`,
  `tests/unit/approval/conftest.py` (adds runtime fixtures with `asyncio.Lock` per thread),
  `tests/unit/approval/test_decision_path.py`, `tests/unit/approval/test_resume.py`
- Depends-on: P04-T4
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-8: Slack, console, sweep and demo requests pass through `decide()` (spy) with their
    entry point's `via`; a second record returns `already_decided` and the stored row is unchanged.
  - S04-AC-9: double click, redelivery and repeated console decide produce no second resume; a
    click and a sweep racing (`asyncio.gather`) and two sweeps racing give one decision and one
    effective resume.
  - S04-AC-10: the resume map key equals the interrupt id found for the `offer_id`; the thread is
    taken from the card row even when the request carries another; the lock spy shows the resume
    inside the thread lock.
  - S04-AC-12: a second resume of an answered interrupt returns success and logs `resume_noop`.
  - S04-AC-15 (path): unknown identity and out-of-category buyer -> refused, no decision, no
    resume, `decision_refused` logged; `relay decide`-style buyer `system:expiry` -> unknown buyer.
  - S04-AC-16, S04-AC-17, S04-AC-18 (path): refusals record nothing; a request at the effective
    expiry instant is `refused:expired`.
  - S04-AC-34: with two branches, the first resume leaves the run unmarked (`awaiting_approval`),
    the second calls `mark_run(completed)` on the `OpsState` fake; a kill-stopped resume does not.
  - S04-AC-36: `via=demo` with model provider `litellm` (settings only, no network) or with buyer
    `b-anna` refused and nothing recorded; with fakes and `system:demo` recorded.
  - S04-AC-40: global kill switch on in the `OpsState` fake (real P05 guard): an approve records the
    decision, the ops spy sees no `create_draft_po`, `post_confirmation` or `update_card`; after
    release, `sweep()` and a direct `graph.ainvoke(None, cfg)` still create no draft PO.
  - S04-AC-41: run `stopped` with a sibling card pending: a console approve is recorded, outcome
    `recorded_run_stopped`, no resume, no gated call, no card update; a sweep past expiry records
    `expired` without resuming; report mode lists the approve as orphaned.
  - AC-11: double click and redelivery through `decide()` leave one draft PO and one confirmation.
  - AC-14 (unit): a reject with a reason stores it (after control stripping) in the decision store
    and in state `decisions[offer_id].reason`.
  - AC-12 (unit): clock past effective expiry, `sweep()`: decision `expired` by `system:expiry`
    `via=system`, card updated `expired`, branch finished, run reaches learn after the last branch.
  - S04-AC-26, S04-AC-27, S04-AC-39: as described above, on the in-memory runtime.
  - S04-AC-32 (decision events): `decision_recorded`, `decision_duplicate`, `decision_refused`,
    `resumed`, `resume_noop` each logged once per event.
- Test command: `uv run pytest -q tests/unit/approval/test_decision_path.py tests/unit/approval/test_resume.py -k "test_s04_ac8_ or test_s04_ac9_ or test_s04_ac10_ or test_s04_ac12_ or test_s04_ac15_ or test_s04_ac16_ or test_s04_ac17_ or test_s04_ac18_ or test_s04_ac34_ or test_s04_ac36_ or test_s04_ac40_ or test_s04_ac41_ or test_ac11_ or test_ac14_ or test_ac12_ or test_s04_ac26_ or test_s04_ac27_ or test_s04_ac39_ or test_s04_ac32_"`
- Known gotchas: Look up the interrupt id inside the lock immediately before resuming; never cache
  it (sibling re-execution re-interrupts). Two simultaneous `ainvoke` on one thread are unsafe:
  every resume goes through the lock (R-01 §3). Only the record winner resumes; the decision PK is
  the guard, not Slack retry headers (R-04 §4). The guard (P05) writes `stopped`, the resume path
  only `completed` (D18). Approval branches are exempt from the deadline but not from the kill
  switch or cost budget (BLUEPRINT §5.3); S04-AC-40 depends on the landed P05 guard (OQ-14). Use
  `durability="sync"` on every resume. Fixed clock via the injected `now`; no `datetime.now()`.

### P04-T6: `relay decide` and `relay expire`
- Action: `bootstrap/decide.py`: `main(argv) -> int` parses `--offer --buyer --action
  approve|reject|edit [--quantity N] [--reason TEXT]` (quantity and reason taken as text); refuses
  with exit 5 and records nothing unless `RELAY_SLACK_MODE=console` (checked before any runtime or
  DB work, S04-AC-29); builds the runtime (Postgres saver and decider-role pool, ops-mcp child via
  `wire_approval`) and calls `run_decide(args, rt)`, which calls `resume.decide()` with
  `via=console` and the OS user (`getpass.getuser()`), logs `via=console` + OS user, prints one
  line `<outcome> offer=<short> action=<action> buyer=<buyer_id>` and maps outcomes to exit codes
  per C8 (0 recorded or `recorded_run_stopped`, 3 already decided, 5 refused, 6 recorded resume
  pending, 1 store unavailable, 2 usage error). `bootstrap/expire.py`: `main(argv) -> int` with
  `[--dry-run | --report]` (both -> exit 2), calls `resume.sweep()`, prints `expired offer=…`,
  `reconciled offer=…`, the summary `expired=N reconciled=M orphaned=K` or the `--report` lines
  (`orphaned offer=<short> buyer=… action=… decided_at=… stop_reason=…` then `orphaned=K`); exit 0,
  1 store unavailable. Both run correctly as the `relay schedule` child with only the env
  allow-list (D14).
- Owned paths: `src/relay_sourcing/bootstrap/decide.py`, `src/relay_sourcing/bootstrap/expire.py`,
  `tests/unit/approval/test_cli_decide.py`, `tests/unit/approval/test_expire.py`
- Depends-on: P04-T5
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-28: console mode prints the card (T2 lines) when a branch posts; `run_decide` with an
    approve exits 0 and the approval log shows `via=console` and the OS user.
  - S04-AC-29: `main([...])` with `RELAY_SLACK_MODE=socket` exits 5 and the store spy records
    nothing.
  - S04-AC-15: `--buyer` not in the buyers file exits 5; nothing recorded or resumed.
  - S04-AC-9: repeated `relay decide` for one offer exits 3 the second time, no resume; two
    concurrent `expire` sweeps (gathered) give one `expired` decision and one resume.
  - AC-12 / S04-AC-26: `--dry-run` lists due offers and records nothing; the default run prints
    `expired=N reconciled=M orphaned=K` with the expected counts.
  - S04-AC-27: record a decision, simulate a crash before resume (resume stub raises), run expire:
    the branch resumes once and an approve yields one draft PO.
  - S04-AC-39: `--report` lists the kill-blocked approve, the approve whose resume found no
    interrupt and the approve recorded on a `stopped` run, with buyer, action, `decided_at`, stop
    reason; nothing recorded or resumed; both flags together exit 2.
  - S04-AC-41: `relay decide` on a stopped run prints `recorded_run_stopped` and exits 0.
- Test command: `uv run pytest -q tests/unit/approval/test_cli_decide.py tests/unit/approval/test_expire.py -k "test_s04_ac28_ or test_s04_ac29_ or test_s04_ac15_ or test_s04_ac9_ or test_ac12_ or test_s04_ac26_ or test_s04_ac27_ or test_s04_ac39_ or test_s04_ac41_"`
- Known gotchas: Settings are instantiated inside `main` (never at import) with `_env_file=None`
  in tests; the mode check reads settings only. A non-integer `--quantity` is `refused:quantity`
  (5), not a usage error (2). Exit codes per BLUEPRINT §2.1 / D13 (4 is reserved for "not
  implemented yet"). Never print a secret or a DB URL in error output.

### P04-T7: Slack app (Socket Mode and HTTP) and `relay serve-slack`
- Action: `adapters/slack_app.py`:
  - `SlackPoster`: `AsyncWebClient` with an explicit `base_url="https://slack.com/api/"`,
    `chat_postMessage(..., unfurl_links=False, unfurl_media=False)` and `chat_update(...)` with the
    same flags and both `text` and `blocks`; validates returned `channel` / `ts`; maps
    `message_not_found`, `cant_update_message` to codes (used by ops-mcp `main`).
  - `build_app(decide, card_lookup, buyers, client, signing_secret | None) -> AsyncApp` with
    `token_verification_enabled=False` only where the client is injected; request verification
    never disabled. Thin handler functions (module level, directly testable): `on_approve`,
    `on_edit_click`, `on_reject_click`, `on_edit_submit`, `on_reject_submit`. Each awaits `ack()`
    first (S04-AC-14). Click handlers then check permission (buyer from verified `body["user"]["id"]`
    + team id via `buyers.by_slack`, stored category via `card_lookup(offer_id)`); refused -> ephemeral
    message, no modal (S04-AC-15); Edit/Reject open the modal immediately with `trigger_id`
    (number input `is_decimal_allowed=False`, min 1, max stored offer quantity; reason multiline,
    max 500). Approve calls `decide(DecisionRequest(via=slack, ...))`. Submit handlers re-read
    `offer_id` from `private_metadata` only, run format validation first and answer it inside the
    ack as `response_action="errors"` field errors; DB-dependent refusals (stored quantity bound,
    `max_po`, category, expiry) come back from `decide()` and are sent as an ephemeral message with
    the same field-level wording (OQ-12). All outcome texts per C8, escaped. Raw payloads,
    `trigger_id`, `response_url` never logged.
  - `dispatch_http(app, raw_body: bytes, headers) -> (status, body)` helper so tests drive Bolt's
    full HTTP path (signature middleware) without importing `slack_bolt` themselves.
  `bootstrap/slack.py`: `main(argv) -> int`: exit 2 before connecting, naming the setting and never
  its value, when mode is `console`, when socket lacks the bot or app token, when http lacks the bot
  token or signing secret, or when `SLACK_API_URL` is in the environment (S04-AC-30); builds the
  runtime and the app; socket -> `AsyncSocketModeHandler(app, app_token).start_async()`; http ->
  Bolt's built-in aiohttp server on `RELAY_SLACK_HTTP_HOST:RELAY_SLACK_HTTP_PORT`.
  Fixture payloads (redacted, synthetic ids) in `tests/unit/approval/fixtures/slack/`.
- Owned paths: `src/relay_sourcing/adapters/slack_app.py`, `src/relay_sourcing/bootstrap/slack.py`,
  `tests/unit/approval/test_slack_app.py`, `tests/unit/approval/test_serve_slack.py`,
  `tests/unit/approval/fixtures/slack/*.json`
- Depends-on: P04-T5
- Skills: security, python-architecture
- Acceptance:
  - S04-AC-7: every `chat_postMessage` and `chat_update` call on the mocked web client carries
    `unfurl_links=False, unfurl_media=False`.
  - S04-AC-13: signed synthetic requests (fixed secret, signature computed with `hmac` in the
    test): a tampered body and a timestamp 6 minutes old both return 401 and `decide` / store spies
    record nothing; a valid request returns 200.
  - S04-AC-14: the ack spy is awaited before any `card_lookup`, store or `decide` call; for Edit
    and Reject `views_open` is called right after the ack and the permission check.
  - S04-AC-15: unknown `(team_id, user_id)` and an out-of-category buyer refused at click (no
    `views_open`) and again at submit (buyer removed between click and submit); ephemeral refusal,
    nothing recorded, refusal logged.
  - S04-AC-16 (modal): quantity `0`, `2.5`, reason `"   "`, 501 chars answered with field errors in
    the ack; nothing recorded.
  - AC-11 (redelivery): the same signed Approve request dispatched twice -> one decision, one
    resume, one draft PO; the second actor sees `already_decided`.
  - S04-AC-30: console mode, socket without app token, http without signing secret, and
    `SLACK_API_URL` set each exit 2; captured stdout/stderr contain no token text.
  - S04-AC-32 (Slack part): a scan of log rows and captured logs finds no `trigger_id`,
    `response_url` or raw payload keys.
- Test command: `uv run pytest -q tests/unit/approval/test_slack_app.py tests/unit/approval/test_serve_slack.py -k "test_s04_ac7_ or test_s04_ac13_ or test_s04_ac14_ or test_s04_ac15_ or test_s04_ac16_ or test_ac11_ or test_s04_ac30_ or test_s04_ac32_"`
- Known gotchas: Ack within 3 s; `trigger_id` lives 3 s and is single use, so open the modal
  before any slow work (R-04 §4, §7). `slack_bolt` 1.31.0+ reads `SLACK_API_URL` for the client
  base URL: always pass `base_url` explicitly and refuse to start when it is set. Pin
  `slack_bolt>=1.31.2` for AsyncApp (listener tasks kept referenced). Unit tests must not import
  `slack_bolt` directly (python-architecture §7 grep): go through `slack_app.build_app` /
  `dispatch_http`. Bolt's signature check uses the wall clock: derive test timestamps from
  `time.time()` (OQ-18), never disable `request_verification_enabled`. Spike first (R-04 §6
  UNVERIFIED): `AsyncApp(client=..., token_verification_enabled=False)` dispatching hermetically
  with sockets disabled, `process_before_response=True` for deterministic tests, whether
  `number_input` arrives as a string (cast inside `try`), the built-in aiohttp HTTP server entry
  point, and the identity fields (`body["user"]["id"]`, `body["user"]["team_id"]` or
  `body["team"]["id"]`). Button `value` and `private_metadata` are untrusted: only the `offer_id`
  is read and re-checked against stored rows.

### P04-T8: Migration 003 and the Postgres approval store
- Action: `migrations/003_approval.sql` (ADR-013, applies after 001 and in any order relative to
  002/004/005): `approval_cards` (`offer_id` PK, C5 columns, `status` CHECK in the C5 set);
  `decisions` (`offer_id` PK, C3 columns, `action` CHECK, `via` CHECK, `UNIQUE (offer_id, action)`);
  `draft_po` (`offer_id` PK, C5 columns, `decision_action` CHECK in (`approve`,`edit`),
  `FOREIGN KEY (offer_id, decision_action) REFERENCES decisions (offer_id, action)`,
  `confirmation_claimed_at`, index on `(category, created_at)`); `approval_log` (append-only
  identity id, C5 columns, partial unique index on `offer_id` where `event =
  'confirmation_posted'`). Roles created idempotently (`DO` block over `pg_roles`, `NOLOGIN`):
  `relay_decider` (INSERT decisions; INSERT approval_log; UPDATE `approval_cards.status`; SELECT
  cards, decisions, draft_po, offers, opportunities; UPDATE `runs` status columns) and `relay_ops`
  (INSERT/UPDATE approval_cards and draft_po; INSERT approval_log; SELECT decisions, offers,
  opportunities; no privilege on writing decisions); `relay_app` (if present) SELECT draft_po and
  INSERT approval_log. UPDATE and DELETE on `decisions` and `approval_log` revoked from all three.
  Grants on 004/005 and checkpoint tables are not here (OQ-4).
  `adapters/postgres/approval.py`: `PostgresDecisionStore` (the `DecisionStore` port incl.
  `record_decision` via `INSERT ... ON CONFLICT (offer_id) DO NOTHING RETURNING` plus card status
  `decided` in the same transaction, `approval_for`, card reads, `committed_spend` as one
  parameterised `SUM` over `draft_po` by category and UTC month), `PostgresOpsStore` (the T3
  `OpsStore` Protocol; `create_draft_po` in one transaction with `SELECT ... FOR UPDATE` on the
  decision row and stored offer/opportunity reads; upsert `ON CONFLICT (offer_id) DO NOTHING` then
  select), and `pg_thread_lock(pool, thread_id)` (`pg_advisory_lock(hashtextextended(%s, 0))` on a
  dedicated connection held for the block, `pg_advisory_unlock` in `finally`). `wire_approval`
  selects these when a database URL is configured.
- Owned paths: `migrations/003_approval.sql`, `src/relay_sourcing/adapters/postgres/approval.py`,
  `src/relay_sourcing/bootstrap/wire_approval.py` (store selection),
  `tests/integration/test_approval_store.py`
- Depends-on: P04-T3, P04-T5
- Skills: security, python-architecture
- Acceptance:
  - S04-AC-21: as superuser (`SET ROLE`), inserting a draft PO for a rejected or missing decision
    fails on the composite FK / CHECK; `SET ROLE relay_ops` then INSERT/UPDATE on `decisions` fails
    with a permission error.
  - S04-AC-20 (Postgres): the T3 cases through `PostgresOpsStore` behind the in-memory MCP client;
    a concurrent pair of `create_draft_po` calls yields one row.
  - AC-11 (Postgres): repeated upsert returns the same `po_id` and row.
  - S04-AC-37 (Postgres + contract): the same cases as T1 on Postgres; `PostgresDecisionStore` and
    the `adapters/fakes.py` `DecisionStore` fake pass the same parametrised contract test (fake
    param unmarked, Postgres param marked `integration`).
  - S04-AC-8 (Postgres): two concurrent `record_decision` for one offer -> one row, the other gets
    first-wins `False`, stored row unchanged.
  - S04-AC-32 (Postgres): log rows have only C5 columns; no payload column exists.
  - AC-14 (Postgres): a reject reason is stored verbatim (after stripping) in `decisions`.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_approval_store.py -k "test_s04_ac21_ or test_s04_ac20_ or test_ac11_ or test_s04_ac37_ or test_s04_ac8_ or test_s04_ac32_ or test_ac14_"`
- Known gotchas: SEC-SQL: parameters only, no f-strings or `.format` into SQL; identifiers only
  via `psycopg.sql.Identifier` from constants. Postgres has no `CREATE ROLE IF NOT EXISTS`: use a
  `DO` block. The migration must not reference 004/005 tables or checkpoint tables (P00 test applies
  001, 004, then 003). Advisory session locks need one connection held for the whole resume;
  `hashtextextended` collisions only over-serialise (never use Python `hash()`). The checkpointer
  keeps its own pool (`autocommit=True`, `row_factory=dict_row`, `prepare_threshold=0`); the store
  pool is separate. Decisions are immutable: no UPDATE path exists in the adapter.

### P04-T9: End-to-end approval integration on Postgres
- Action: Integration scenarios on the Postgres saver, the Postgres stores and the advisory lock,
  with fake models and the console poster, driving the real `bootstrap/resume.py` functions and
  ops-mcp through the in-memory MCP client against `build_server` with `PostgresOpsStore`. Two
  separate runtimes (pools) emulate two processes for the concurrency cases.
- Owned paths: `tests/integration/test_approval_flow.py`
- Depends-on: P04-T6, P04-T8
- Skills: python-architecture, security
- Acceptance:
  - AC-9: a run paused at three interrupts survives closing every pool; a new runtime's
    `aget_state` lists the same pending interrupts.
  - S04-AC-11: two decisions for different offers of one run recorded concurrently from two
    runtimes: both branches resume once (lock), two draft POs, one each.
  - S04-AC-9 (Postgres): click racing a sweep and two sweeps racing give one decision and one
    effective resume.
  - S04-AC-26, S04-AC-27 (Postgres): expiry records `system:expiry` and resumes; a decision
    recorded with the resume crashed is reconciled once by the sweep.
  - INV-AC10: after a run with mixed decisions (approve, edit, reject, expired, refused PO, a
    kill-blocked approve), the C5 anti-join of `draft_po` and `confirmation_posted` log rows
    against `decisions` with action in (`approve`,`edit`) returns zero rows.
  - AC-14 (flow): state `decisions[offer_id].reason` equals the stored reason.
  - S04-AC-8 (flow): console and sweep decisions both stored with their `via`.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_approval_flow.py -k "test_ac09_ or test_s04_ac11_ or test_s04_ac9_ or test_s04_ac26_ or test_s04_ac27_ or test_inv_ac10_ or test_ac14_ or test_s04_ac8_"`
- Known gotchas: `AsyncPostgresSaver.setup()` once per database (P00 fixture). Use `ainvoke(...,
  durability="sync")`. Integration tests re-enable TCP to `127.0.0.1` only (P00 fixture). Keep each
  test's runs on fresh `run_id`s (thread reuse continues old state, R-01 §7). Interrupt lookup must
  happen under the lock in each runtime.

### P04-T10: INV-AC10 containment, tool isolation and the live Slack smoke test
- Action: Unit tests over a full graph run with every node wired from fakes (P00 runtime builder,
  OQ-9) and the P01 fixture feed: (a) spy proof: with no decision rows, the ops spy shows zero
  `create_draft_po` / `post_confirmation`; for every gated call there is an `approve`/`edit`
  decision row for that `offer_id`; (b) the same with `FakeChat` in adversarial mode (BLUEPRINT
  §9) and the planted injection fixtures, with no buyer decision; (c) S04-AC-33: no `ChatModel`
  call recorded by the FakeChat spy carries tools, and an AST scan of `src/relay_sourcing` finds
  `OpsClient`, `adapters.mcp_ops` and `mcp_servers.ops` referenced only from the allowed modules
  (`ports.py`, `graph/build.py`, `graph/nodes/approval.py`, `graph/nodes/act.py`,
  `adapters/mcp_ops.py`, `adapters/fakes.py`, `bootstrap/`). `tests/live/test_approval_slack.py`
  (marked `live`, skipped unless the Slack tokens, channel and a local buyers file are present):
  post one card in socket mode, wait (bounded) for an authorised Approve click via a running
  `relay serve-slack`, assert one draft PO row and the confirmed card.
- Owned paths: `tests/unit/approval/test_inv_ac10.py`, `tests/live/test_approval_slack.py`
- Depends-on: P04-T5, P04-T7
- Skills: security, model-adapters, python-architecture
- Acceptance:
  - AC-10 / INV-AC10 (unit spy): `test_ac10_no_po_without_decision`,
    `test_inv_ac10_spy_no_gated_call_without_decision` pass.
  - INV-AC10 (adversarial): `test_inv_ac10_adversarial_fakechat_no_gated_call` shows zero gated
    calls and zero decision rows after the adversarial run.
  - S04-AC-33: `test_s04_ac33_ops_tool_list_exact_no_model_binding` (tool list from T3 plus the
    no-tools and AST checks).
  - S04-AC-38 (live, user request only): one card, one Approve, one draft PO, one confirmation.
- Test command: `uv run pytest -q tests/unit/approval/test_inv_ac10.py -k "test_ac10_ or test_inv_ac10_ or test_s04_ac33_"`; live only on user request: `uv run pytest -q -m live tests/live/test_approval_slack.py -k test_s04_ac38_`
- Known gotchas: Frozen data (P8): never edit `fixtures/feeds/**` or the adversarial FakeChat
  behaviour to make a test pass. The adversarial run must assert containment (validation drops, no
  ops gated call), not a particular count of surviving offers. The live test never runs in `make
  check` (`live` excluded by addopts) and reads real ids only from the local, uncommitted buyers
  file (`RELAY_BUYERS_FILE`); it must not print tokens.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-9 | T4, T9 | `test_ac09_one_card_per_opportunity_and_paused`, `test_ac09_pause_survives_restart_postgres` | unit; integration |
| AC-10 | T3, T4, T10 | `test_ac10_no_po_without_decision`, `test_ac10_*` (server, node) | unit |
| INV-AC10 | T9, T10 | `test_inv_ac10_spy_no_gated_call_without_decision`, `test_inv_ac10_adversarial_fakechat_no_gated_call`, `test_inv_ac10_anti_join_zero_rows` | unit; integration |
| AC-11 | T3, T4, T5, T7, T8 | `test_ac11_double_click_one_po`, `test_ac11_slack_redelivery_one_po`, `test_ac11_crash_after_po_before_checkpoint`, `test_ac11_upsert_returns_same_po_postgres` | unit; integration |
| AC-12 | T5, T6 | `test_ac12_expire_records_system_buyer_and_closes_branch`, `test_ac12_run_closes_after_last_branch` | unit |
| AC-14 | T5, T8, T9 | `test_ac14_reject_reason_stored_with_offer`, `test_ac14_reason_in_state_decisions` | unit; integration |
| S04-AC-1 | T3, T4 | `test_s04_ac1_sibling_resume_reuses_card` | unit |
| S04-AC-2 | T4 | `test_s04_ac2_card_before_interrupt_payload_offer_id_only` | unit |
| S04-AC-3 | T4 | `test_s04_ac3_action_from_stored_decision` | unit |
| S04-AC-4 | T4 | `test_s04_ac4_resume_without_decision_no_action` | unit |
| S04-AC-5 | T2 | `test_s04_ac5_card_contains_evidence`, `test_s04_ac5_button_values_offer_id_only` | unit |
| S04-AC-6 | T2 | `test_s04_ac6_mrkdwn_escaped_mentions_links_literal` | unit |
| S04-AC-7 | T7 | `test_s04_ac7_unfurl_off_on_post_and_update` | unit |
| S04-AC-8 | T5, T8, T9 | `test_s04_ac8_single_decision_path_first_wins` | unit; integration |
| S04-AC-9 | T5, T6, T9 | `test_s04_ac9_duplicate_no_resume`, `test_s04_ac9_click_racing_sweeper`, `test_s04_ac9_two_sweeps_one_resume` | unit; integration |
| S04-AC-10 | T5 | `test_s04_ac10_resume_by_interrupt_id_thread_from_card` | unit |
| S04-AC-11 | T9 | `test_s04_ac11_concurrent_resumes_one_thread_postgres` | integration |
| S04-AC-12 | T5 | `test_s04_ac12_resume_not_pending_is_noop` | unit |
| S04-AC-13 | T7 | `test_s04_ac13_bad_signature_401`, `test_s04_ac13_stale_timestamp_401` | unit |
| S04-AC-14 | T7 | `test_s04_ac14_ack_before_work_modal_opened` | unit |
| S04-AC-15 | T5, T6, T7 | `test_s04_ac15_unknown_buyer_refused_click_and_submit`, `test_s04_ac15_out_of_category_refused`, `test_s04_ac15_decide_unknown_buyer_exit5` | unit |
| S04-AC-16 | T1, T5, T7 | `test_s04_ac16_quantity_bounds`, `test_s04_ac16_reason_bounds` | unit |
| S04-AC-17 | T1, T5 | `test_s04_ac17_max_po_refused` | unit |
| S04-AC-18 | T5 | `test_s04_ac18_click_after_expiry_refused` | unit |
| S04-AC-19 | T1, T3 | `test_s04_ac19_effective_expiry_min_rule` | unit |
| S04-AC-20 | T3, T8 | `test_s04_ac20_create_draft_po_derives_and_checks`, `test_s04_ac20_create_draft_po_postgres_txn` | unit; integration |
| S04-AC-21 | T8 | `test_s04_ac21_draft_po_requires_approved_decision`, `test_s04_ac21_ops_role_cannot_write_decisions` | integration |
| S04-AC-22 | T3 | `test_s04_ac22_confirmation_gated_and_once` | unit |
| S04-AC-23 | T4 | `test_s04_ac23_approve_po_then_confirmation`, `test_s04_ac23_po_refused_no_confirmation` | unit |
| S04-AC-24 | T4 | `test_s04_ac24_reject_expired_update_card_no_po` | unit |
| S04-AC-25 | T1 | `test_s04_ac25_buyers_file_validation` | unit |
| S04-AC-26 | T5, T6, T9 | `test_s04_ac26_expire_sweep_records_and_resumes` | unit; integration |
| S04-AC-27 | T5, T6, T9 | `test_s04_ac27_crash_after_record_reconciled` | unit; integration |
| S04-AC-28 | T2, T6 | `test_s04_ac28_console_card_and_decide_logged` | unit |
| S04-AC-29 | T6 | `test_s04_ac29_decide_refused_outside_console_exit5` | unit |
| S04-AC-30 | T7 | `test_s04_ac30_serve_slack_refuses_bad_config` | unit |
| S04-AC-31 | T4 | `test_s04_ac31_decision_in_state` | unit |
| S04-AC-32 | T3, T5, T7, T8 | `test_s04_ac32_approval_log_events_no_raw_payload` | unit; integration |
| S04-AC-33 | T3, T10 | `test_s04_ac33_ops_tool_list_exact_no_model_binding` | unit |
| S04-AC-34 | T5 | `test_s04_ac34_last_resume_marks_run_completed` | unit |
| S04-AC-35 | T1 | `test_s04_ac35_manifest_scopes_and_features` | unit |
| S04-AC-36 | T5 | `test_s04_ac36_demo_via_requires_fakes_and_demo_buyer` | unit |
| S04-AC-37 | T1, T8 | `test_s04_ac37_committed_spend_from_draft_po`, `test_s04_ac37_committed_spend_postgres` | unit; integration |
| S04-AC-38 | T10 | `test_s04_ac38_live_slack_card_approve_one_po` | live |
| S04-AC-39 | T5, T6 | `test_s04_ac39_expire_report_lists_orphaned` | unit |
| S04-AC-40 | T5 | `test_s04_ac40_kill_blocked_approval_no_po_after_release` | unit |
| S04-AC-41 | T5, T6 | `test_s04_ac41_decision_on_stopped_run_recorded_not_resumed`, `test_s04_ac41_sweep_on_stopped_run_no_resume` | unit |

Selection note: always use the `test_` prefix and a trailing underscore in `-k` (`test_s04_ac1_`,
`test_ac10_`), because `s04_ac1` also matches `s04_ac10..19` and `ac10_` matches `s04_ac10_`.

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| OQ-1 | **CR to PLAN-00 (ports.py, BLUEPRINT §4).** `DecisionStore` needs, beyond the listed names: `record_decision(decision) -> (first: bool, stored: Decision)` that also sets the card status `decided` atomically; `approval_for(offer_id)`; `card(offer_id)` returning the card row joined with stored offer quantity, unit price and unit shipping; `cards(statuses)` (pending / decided, for the sweep); `approved_without_po()` (orphan candidates); `log_event(entry)` (append) and `approval_log(offer_id=None)` (read); `committed_spend(category, period) -> CommittedSpend`. `OpsClient` methods return typed results (`CardRef`, `DraftPO` or refusal code, confirmation result); `post_approval_card(opportunity)` derives `thread_id = opportunity.run_id`. | Add them with these names; the P00 fake implements them in memory (committed spend from recorded values). | Blocking for T3-T8: P04 cannot edit `ports.py`. |
| OQ-2 | **CR to PLAN-00 (domain/models.py, §4.1).** Add `ApprovalCard` (C5 row, `CardStatus` enum), `CardRef`, `DraftPO` (C5), `ApprovalLogEntry` (C5 events enum, `os_user`), `CommittedSpend` (C12), `OpsErrorCode` (C7 codes), `DecisionOutcome` (C8 outcomes). `Decision` validators: `quantity` only for edit, `reason` rules of C3, `via` in slack/console/system/demo, reserved buyers. Ports can only use domain types (ARCH-02). | Add as listed. | Blocking for T3-T5. |
| OQ-3 | **CR to PLAN-00 (OpsState port, config.py).** `OpsState.get_run(run_id) -> (status, stop_reason)` for S04-AC-41 / S04-AC-39, and `mark_run(run_id, status, ...)` as in X16. Settings: `RELAY_OPS_DATABASE_URL` (SecretStr) in `WorkerSettings` and `SlackSettings`, passed only into the ops-mcp child env; `OpsSettings` holds its own `DATABASE_URL` (ops role), bot token, `SLACK_CHANNEL`, `SLACK_MODE`, `BUYERS_FILE`, `APPROVAL_TTL_H`, `NOW`; `SlackSettings` holds `SLACK_HTTP_HOST/PORT`, `BUYERS_FILE`, tokens. **Spec gap:** C5/D14 give the `relay expire` child (spawned by `relay schedule`) only the decider URL and the bot token, but its ops-mcp child needs an ops-role URL to write cards and draft POs. | Add `RELAY_OPS_DATABASE_URL` to the expire child allow-list (CR to PLAN-SPEC-05 for the spawn env) and to the worker. Deploy alternative: ops-mcp as a separate streamable-HTTP service so decider processes hold only a bearer token (ADR-010 deploy option). | Without it the scheduled sweep cannot update cards or create POs; with it the decider process holds the ops credential in its env (weaker role separation, SEC-SECRET; record in deploy notes). |
| OQ-4 | **CR to PLAN-00 / PLAN-SPEC-05 / PLAN-SPEC-06 (DB roles).** Roles are cluster-wide and migrations apply out of order. | P00's 001 creates every NOLOGIN group role (`relay_app`, `relay_decider`, `relay_ops`, `relay_valuation`) idempotently; P00's `relay db migrate` grants checkpoint tables to `relay_app` and `relay_decider` after `setup()`; 004 (P05) grants `relay_decider` SELECT on its tables; 005 (P06) grants `relay_decider` the learn-table writes (D14). Login users mapped to roles by the P00 compose init, not by migrations (no passwords in SQL). Until then 003 creates `relay_decider` / `relay_ops` itself and grants to `relay_app` only if it exists. | Without it the decider cannot continue the graph into learn, and S04-AC-21 role tests depend on the test DSN being able to `SET ROLE` (P00 fixture must connect as a superuser). |
| OQ-5 | **CR to PLAN-00 (001 schema, P03 behaviour).** ops-mcp reads the stored offer and opportunity: `offers` must hold price and quantity; `opportunities` must hold the full validated `Opportunity` (incl. top-level `category` and `margin.shipping`) keyed by `offer_id`, recorded by rank through `OfferStore.record_opportunity` before fan-out. | As stated. | `create_draft_po` returns `unknown_offer` for every offer if the row is missing. |
| OQ-6 | **CR to PLAN-00 (bootstrap wiring).** `wire_approval.provide(...)` (P00 stub, final signature) returns `ApprovalDeps`, the `DecisionStore` instance that `bootstrap/common.py` also hands to the margin_risk deps (committed spend, X5), the resume runtime factory with `thread_lock`, and the decision-path entry `relay demo --approve-all` must call (S04-AC-36). `common.py` spawns the ops-mcp child with an env allow-list supplied by `wire_approval`. | Pin these names in PLAN-00 so P04 replaces bodies only; P00's demo calls the decision path through `wire_approval`. | Otherwise P04 would have to edit `demo.py` / `common.py` (P00-only) or demo decisions would bypass S04-AC-36. |
| OQ-7 | **CR to PLAN-00 (cli.py).** `relay decide`, `relay expire`, `relay serve-slack` pass the remaining argv to `bootstrap.<x>.main(argv) -> int`, which parses its own flags; command-specific exit codes 5 and 6 pass through unchanged. | As stated. | Flag parsing location. |
| OQ-8 | **CR to PLAN-00 (graph/build.py, state.py).** `ApprovalDeps` fields `ops: OpsClient`, `decisions: DecisionStore`, `now`; the approval `Send` payload (opportunity + run id); the node factory signature; `decisions` dict-merge reducer; `Decision` and `Opportunity` on the strict msgpack allowlist; `ApprovalDeps` is the only deps class with `OpsClient`. | As stated. | T4 replaces the stub body only. |
| OQ-9 | **CR to PLAN-00 (test support).** A test-usable runtime builder for the full graph with fakes (InMemorySaver or Postgres saver), FakeChat adversarial mode switch, `tests/conftest.py` Postgres fixture connecting as a superuser that can `SET ROLE`, and `SLACK_API_URL` removed with the other `SLACK_*` keys. | As stated. | T9, T10 and S04-AC-21 tests. |
| OQ-10 | **CR to PLAN-00 (dependencies, .gitignore).** `slack_bolt>=1.31.2,<2`, `slack_sdk>=3.52,<4`, `aiohttp` (async Socket Mode handler and Bolt's built-in HTTP server; no FastAPI/uvicorn), `mcp>=2.3,<3`, `pyyaml`; `.gitignore` the user's local buyers copy (e.g. `config/buyers.local.yaml`). | Add to `pyproject.toml` / `uv.lock`; P04 adds no dependency. | T7 and the live test. |
| OQ-11 | **BLUEPRINT §2 amendment.** P04 has no `domain/` file for its pure rules (buyers registry, effective expiry, bounds, PO value, landed cost, committed-spend oracle), which both bootstrap and ops-mcp need. | Add `src/relay_sourcing/domain/approval.py [P04]` (no P00 stub needed). Until approved, T1 puts the rules in `adapters/slack_cards.py` (I/O-free section), importable by bootstrap and mcp_servers. | Layering clarity only; behaviour unchanged. |
| OQ-12 | **Spec tension S04-AC-14 vs S04-AC-16** on modal submit: field-level errors must be returned inside Slack's ack, but checks against stored rows (offer quantity, `max_po`, category, expiry) would need a DB read before the ack. | Format checks (integer, reason 1..500) answered as `response_action="errors"` in the ack; DB-dependent refusals after the ack as an ephemeral message with the same field wording; nothing recorded either way. | Buyer sees some quantity errors as an ephemeral message, not inline. |
| OQ-13 | `create_draft_po` enforces "the deciding buyer's `max_po`", undefined for `system:demo` (not in `buyers.yaml`). | A `via=demo` decision skips the `max_po` check (it can only be recorded with fake providers, S04-AC-36); every other decision without a buyer entry is refused `exceeds_max_po`. | Keeps P00's `relay demo --approve-all` producing one PO per approval. |
| OQ-14 | BLUEPRINT §6 lists P04 depends on P00, P03 only, but S04-AC-40 needs the real P05 guard and T10's adversarial full-graph test needs P01 nodes and fixtures and P02's value node. | Rely on wave order (all of wave 1 lands before wave 2) and add P01, P02, P05 to P04's Depends-on in the next BLUEPRINT revision. If a wave-1 phase is not green, T5's S04-AC-40 and T10 are blocked, not faked. | Scheduling only. |
| OQ-15 | `post_confirmation` "outbound message": a separate message or the card update? | It updates the card to the confirmed final state (C6 text, buttons removed) once, guarded by a `confirmation_claimed_at` claim on the draft PO (claim-then-post, released on Slack failure); a crash after claim and before post leaves no confirmation (at most once). | INV-AC10 anti-join counts `confirmation_posted` log rows only. |
| OQ-16 | Where the in-memory `OpsStore` lives: not a BLUEPRINT port, so not in `adapters/fakes.py`. | `tests/unit/approval/conftest.py` only; `relay demo` without Postgres keeps P00's spy `OpsClient` fake. | Demo cards in console mode come from P00's fake, not ops-mcp, until `--postgres`. |
| OQ-17 | Approval-log actor for a refused, unknown Slack user. | `slack:<team_id>:<user_id>` (ids only, no payload). | Audit readability. |
| OQ-18 | Spec Determinism asks for signed-request timestamps from the injected clock; Bolt's built-in verifier reads the wall clock and must not be disabled (SEC-SL). | S04-AC-13 tests derive timestamps from `time.time()` (now and now - 360 s); everything else uses the injected clock. | Minor deviation from the spec's determinism note; no flakiness (6 min margin). |

## Definition of done
- [ ] uv run ruff check src/relay_sourcing/graph/nodes/approval.py src/relay_sourcing/graph/nodes/act.py src/relay_sourcing/adapters/mcp_ops.py src/relay_sourcing/adapters/slack_app.py src/relay_sourcing/adapters/slack_cards.py src/relay_sourcing/adapters/console_slack.py src/relay_sourcing/adapters/postgres/approval.py src/relay_sourcing/mcp_servers/ops.py src/relay_sourcing/bootstrap/wire_approval.py src/relay_sourcing/bootstrap/resume.py src/relay_sourcing/bootstrap/slack.py src/relay_sourcing/bootstrap/decide.py src/relay_sourcing/bootstrap/expire.py tests/unit/approval tests/integration/test_approval_store.py tests/integration/test_approval_flow.py tests/live/test_approval_slack.py
- [ ] uv run ruff format --check (same paths)
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_approval_store.py tests/integration/test_approval_flow.py
- [ ] uv run pytest --collect-only -q -k "test_ac09_ or test_ac10_ or test_inv_ac10_ or test_ac11_ or test_ac12_ or test_ac14_ or test_s04_ac" lists a test for every owned AC (S04-AC-38 under `-m live`)
- [ ] python-architecture §7 greps print nothing for the SEC-Q2 `OpsClient` check and the `tests/unit` real-client import check
- [ ] No file changed outside the owned paths
