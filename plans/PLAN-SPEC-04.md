# PLAN-SPEC-04: Human approval, single resume path and draft purchase orders
Status: approved (Gate 2, 2026-12-18)
Spec: specs/SPEC-04-approval.md
Phases: P04
Execution mode: multi
Depends-on phases: P00, P03

Binding inputs: `docs/BLUEPRINT.md` revision 6 (§2 ownership incl. `domain/approval.py [P04]`,
§3 SEC-Q2 / SEC-SL / SEC-SECRET / INV-AC10 / IDEM-01, §4 ports, §5.4 resume, §8 roles and the
expire child), `plans/PLAN-00-foundation.md` **Appendix A** (A2/A3 settings and classes, A4.1
enums, A4.7 approval records, A6 exceptions, A7 `DecisionStore` / `OpsClient` / `OpsState`, A8
state, `NodeContext`, `ApprovalInput`, deps and factories, A9 roles convention, A11 fakes, A12
CLI, A13 composition root and child env, A14 text/ids helpers, A16 conftest),
`plans/CROSS-PLAN-DECISIONS.md` P1-P31 and R1-R5, `specs/CLARIFICATIONS.md` Parts A, B, D, ADR-002,
ADR-003, ADR-006, ADR-010, ADR-011, ADR-013, ADR-014, `docs/research/R-01-langgraph.md`,
`R-02-mcp.md`, `R-04-slack.md`. P04 builds against Appendix A only; every name below that is not
defined here is an Appendix A name and is never re-signed. Where Appendix A and SPEC-04 disagree,
the spec wins and the difference is an Open question.

Revision 3 (2026-12-18): closes CROSS-PLAN P31 for P04 and aligns with P16-P24.
- T8 role tests now pin the 003 grants to `relay_learn` (SELECT on all four tables) and to
  `relay_app` (SELECT on `decisions` and `approval_cards`, plus the rest).
- `ApprovalActFailed` is pinned as an exported name, with its conversion set equal to the P22
  guard retry set (T4).
- ops-mcp console output goes to stderr, with a test (T3).
- Settings come from `PolicySettings` (P16). Pool keys are `"app"`/`"checkpoint"`, and spawning
  uses `spawn(name, extra)` (P17).
- Demo decisions allow any action with fakes (P24).
- These decisions resolve OQ-A3, OQ-A4, OQ-A5, OQ-A6 and OQ-A7.
- `bootstrap/resume.py` also exports `decide(rt, request)`, the name PLAN-SPEC-06 cites.

Revision 4 (2026-12-18): call sites conformed to PLAN-00 revision 3 Appendix A (final, binding).
- `WireContext.policy` (A13.2) and `pools["decider"]` in `relay demo --postgres` only (A13.2,
  A12, P24) are pinned: OQ-A9 and OQ-A10 resolved and removed. OQ-A11 is closed by PLAN-SPEC-06
  T8, which calls `build_app` with T7's keyword names.
- `open_runtime(*, settings, mode, postgres, now=None, policy=None)` and `make_clock(policy)`
  (A13.1); mains build settings through `load_settings(cls)` (A3). `SLACK_MODE`,
  `SLACK_CHANNEL`, `MODEL_PROVIDER`, `SPECIALIST_PROVIDER`, `BUYERS_FILE` and `APPROVAL_TTL_H`
  are `PolicySettings` fields (A2; the ops child also gets `SLACK_MODE`, `SLACK_CHANNEL`,
  `BUYERS_FILE`, `APPROVAL_TTL_H` in `OpsSettings`), so decider mains read them from the policy.
- Child envs are built by P00's `child_env(kind, extra, *, settings, policy, secrets=None,
  base_env=None)` (A13.3); P04 only calls `ctx.spawn("ops", {})`.

Revision 5 (2026-12-18): applies CROSS-PLAN round 3 (R1-R5) and the plan reviews
(`verifications/ARCH-REVIEW-PLANS-04-06-plan.md` #1, #2, #3, #6; `SEC-REVIEW-PLANS-04-06-plan.md`
#6-#10, #13). Binding layout: BLUEPRINT revision 6; PLAN-00 Q30 call-site notes.
- T5 (CRITICAL, R2): `resume.sweep` re-runs, under the thread lock, bounded by
  `RESUME_MAX_ATTEMPTS` (`bump_resume_attempts`) and kill-gated, every `awaiting_approval` run
  whose snapshot has an errored task; leftovers are reported orphaned (`reason=rerun_exhausted`).
  The AC-11 crash test now finishes through `sweep` (`test_ac11_crash_after_po_before_checkpoint`).
- T7 (CRITICAL): `build_app(decision_path: Callable[[DecisionRequest], Awaitable[DecisionOutcome]])`
  (= `ports.DecisionPath`), never a `bootstrap` type; Slack/aiohttp loggers pinned >= WARNING with
  a DEBUG capture test; Slack identity fields pinned (`user.id`, `user.team_id`, fallback
  `team.id`; external-org user refused).
- T4: R1 imports from `graph/deps.py`; graph-level assertion that the guard raises
  `NodeAttemptsExhausted(node="approval", error_type="ApprovalActFailed")` (R3).
- T3: ops-mcp `demo_decisions_allowed` flag (CR OQ-A12); `OpsStore` matched structurally.
- T8: negative grant matrix; T10: mixed-decision INV-AC10 test with the adversarial chat.
- R4: child credentials only via `load_child_secrets(kind)`.
- New open questions OQ-A12..OQ-A14.

## Goal
Post one evidence-rich approval card per surfaced opportunity and pause its branch durably; let
an authorised buyer approve, reject with a reason or edit the quantity (Slack or console), keep
only the first decision, and resume exactly that branch through one resume path that creates
exactly one draft PO and one confirmation on approve/edit. Expire undecided cards and reconcile
decided-but-unresumed ones; make "no action without approval" structural and tested (INV-AC10);
supply committed spend per category and month from draft POs to SPEC-03.

## Phase P04: Human approval (wave 2)
Owned paths (BLUEPRINT §2 rev 6 P04 rows, expanded):
- `config/buyers.yaml`, `config/slack-manifest.yaml`
- `migrations/003_approval.sql`
- `src/relay_sourcing/domain/approval.py`
- `src/relay_sourcing/graph/nodes/approval.py`, `src/relay_sourcing/graph/nodes/act.py`
- `src/relay_sourcing/adapters/mcp_ops.py`, `src/relay_sourcing/adapters/slack_app.py`,
  `src/relay_sourcing/adapters/slack_cards.py`, `src/relay_sourcing/adapters/console_slack.py`,
  `src/relay_sourcing/adapters/postgres/approval.py`
- `src/relay_sourcing/mcp_servers/ops.py`
- `src/relay_sourcing/bootstrap/wire_approval.py`, `src/relay_sourcing/bootstrap/resume.py`,
  `src/relay_sourcing/bootstrap/slack.py`, `src/relay_sourcing/bootstrap/decide.py`,
  `src/relay_sourcing/bootstrap/expire.py`
- `tests/unit/approval/**`, `tests/integration/test_approval_*.py`, `tests/live/test_approval_*.py`

P00 stubs whose bodies P04 replaces without changing the pinned signatures:
- `graph/nodes/approval.py`: `make_approval(deps: ApprovalDeps)` returning
  `Callable[[ApprovalInput, NodeContext], Awaitable[SourcingUpdate]]` (A8.6).
- `graph/nodes/act.py`: `async act_on_decision(deps: ApprovalDeps, decision: Decision,
  opportunity: Opportunity, now: datetime) -> SourcingUpdate` (A8.6).
- `mcp_servers/ops.py`: `build_server(deps) -> MCPServer` (deps type defined here), `main() -> int`,
  `__main__` guard (A13.6).
- `adapters/mcp_ops.py`: `class McpOpsClient` implementing `OpsClient` over an `McpClient` (A13.6).
- `bootstrap/wire_approval.py`: `provide(ctx: WireContext) -> ApprovalWiring(approval,
  decisions, thread_lock, decision_path)` (A13.2).

Read-only inputs from other phases (never edited): `graph/state.py`, `graph/build.py`
(`build_graph`, `pending_interrupts`, `run_config`), `bootstrap/common.py` (`open_runtime`,
`child_env`, `spawn_mcp`, `fake_graph_deps`, `fake_graph_policies`), `adapters/fakes.py`
(`InMemoryBacking`, `InMemoryDecisionStore`, `SpyOpsClient`, `InMemoryOpsState`, `FakeChat`),
`domain/models.py`, `domain/ids.py` (`po_id`, `period_label`), `domain/text.py` (`sanitise`,
`escape_mrkdwn`, `SECRET_PATTERNS`), `config.py` (`PolicySettings` for every non-secret value:
`BUYERS_FILE`, `APPROVAL_TTL_H`, `CATEGORIES_FILE`, `SOURCES_FILE`, guard settings, CROSS-PLAN
P16; `SlackSettings`, `OpsSettings`, `ChildSecrets`, `load_categories`) [P00]; `graph/guard.py`, `graph/nodes/trigger.py` [P05]; `fixtures/feeds/**`,
`bootstrap/wire_scout.py` [P01]; `config/risk.yaml` [P03].

Composition contracts (PLAN-00 A13; CROSS-PLAN P16, P17, P24):
- `WireContext(mode, settings, policy, now, seed, sources, categories, chat, offers, backing,
  stack, pools, spawn)`; `ctx.policy: PolicySettings` carries every non-secret value a wire
  module reads (A13.2).
- `ctx.pools` keys are `"app"` (the process-role pool: `relay_app` in the worker and demo,
  `relay_decider` in decider processes), `"checkpoint"` (the saver pool) and, in `relay demo
  --postgres` only, `"decider"` (the local decider pool, A12, P24).
- `ctx.spawn(kind, extra)` takes only the extra keys. P00's spawner builds the env with
  `child_env(kind, extra, *, settings, policy, secrets=None, base_env=None)` (A13.3), which
  copies the allow-listed values from the parent's `policy`, `settings` and `ChildSecrets` and
  makes every `*_FILE` / `*_DIR` path absolute, then calls `spawn_mcp`.
- `open_runtime(*, settings, mode, postgres, now=None, policy=None)`, `make_clock(policy)`,
  `load_settings(cls)` (A13.1, A3).

Concurrent phases in this wave: none (P04 runs alone in wave 2). P01, P02, P03 and P05 have
landed (wave order, decision D-7 below).

Decisions applied (CROSS-PLAN P9, P15; formerly OQ-11..OQ-18 of this plan, now binding):
- D-1 (P9): the pure approval rules live in `src/relay_sourcing/domain/approval.py`, importable by
  `bootstrap`, `mcp_servers`, `adapters` and `graph` (ARCH-01; stdlib + pydantic only).
- D-2 (OQ-12): on modal submit, format checks (integer quantity, reason 1..500 after cleaning) are
  answered inside the ack as `response_action="errors"`; refusals that need stored rows (stored
  quantity bound, `max_po`, category, expiry) are sent after the ack as an ephemeral message with
  the same field wording. Nothing is recorded either way.
- D-3 (OQ-13): a `via=demo` decision skips the `max_po` check in `create_draft_po` only when the
  ops-mcp server itself runs with fake providers (`OpsServerDeps.demo_decisions_allowed`, T3;
  SEC review 04-06 #8), so a `via=demo` row can never buy past `max_po` in a real-provider
  deployment even if it was somehow recorded; otherwise, and for any other decision whose buyer
  is missing from `buyers.yaml`, `create_draft_po` refuses `exceeds_max_po`.
- D-4 (OQ-15): `post_confirmation` updates the card to the confirmed final state (C6 text, buttons
  removed) once, guarded by a `confirmation_claimed_at` claim on the draft PO row (claim, post,
  release the claim on a Slack failure); at most once.
- D-5 (OQ-16): the in-memory `OpsStore` used by ops-mcp unit tests lives in
  `tests/unit/approval/conftest.py` over P00's `InMemoryBacking`; `relay demo` without Postgres
  keeps P00's `SpyOpsClient` (wrapped by a console echo in `wire_approval`, T5, so console mode
  still prints the cards, S04-AC-28).
- D-6 (OQ-17): the approval-log actor for a refused unknown Slack user is
  `slack:<team_id>:<user_id>` (ids only).
- D-7 (OQ-14): S04-AC-40 and T10 rely on wave order (P01, P02, P05 landed before wave 2). If a
  wave-1 phase is not green, those tests are BLOCKED, never faked.
- D-8 (OQ-18): S04-AC-13 signed requests use timestamps from `time.time()` (now and now - 360 s),
  because Bolt's verifier reads the wall clock and must not be disabled (SEC-SL); every other test
  uses the injected clock (OQ-A8 records the spec wording).

### P04-T1: Pure approval rules, buyers file and Slack manifest
- Action: `domain/approval.py` (ARCH-01: stdlib `hashlib`, `datetime`, `decimal`, pydantic and
  `relay_sourcing.domain.{models,ids,text}` only; no `yaml`, no I/O, no clock reads):
  - `BuyerRegistry` (frozen; built from `Buyer` models, A4.7) with `by_slack(team_id, user_id) ->
    Buyer | None` and `by_id(buyer_id) -> Buyer | None`; `parse_buyers(data: object, categories:
    Sequence[Category]) -> BuyerRegistry` over the already-parsed YAML value, enforcing every
    S04-AC-25 rule (duplicate `buyer_id`, duplicate `(team_id, user_id)`, category not in
    `categories` or equal to `other`, `max_po` missing or <= 0, any id starting with
    `SYSTEM_PREFIX`), raising `BuyersFileError(entry, field, detail)` (defined here) that names the
    offending entry. Callers read the file with `yaml.safe_load` (`mcp_servers/ops.py` T3,
    `bootstrap/wire_approval.py` T5) and refuse to start (exit 1, one line naming the entry).
  - `effective_expiry(expires_at: datetime | None, posted_at: datetime, ttl_h: int) -> datetime`:
    min rule, TTL only when `expires_at` is None (S04-AC-19).
  - `parse_quantity(text: str | None, offer_quantity: int) -> int | None` (integer 1..offer
    quantity; rejects `2.5`, `0`, `-1`, non-numeric) and `clean_reason(text: str | None, *,
    required: bool) -> str | None` (trim; `text.sanitise(text, cap)` strips C0/C1 except newline
    and the bidi overrides; 1..500 when required (reject), <= 500 otherwise (edit)).
  - `po_value(quantity, unit_price)` (shipping excluded), `landed_cost(quantity, unit_price,
    unit_shipping)`, `within_max_po(value, max_po)` (equality accepted) (S04-AC-17).
  - `check_bounds(action, quantity_text, reason_text, card: ApprovalCard, max_po: Decimal | None)
    -> BoundsResult(refusal: RefusalCode | None, quantity: int | None, reason: str | None)`: the
    quantity, reason and `max_po` checks of the decision path against the card's joined
    `offer_quantity` and `unit_price`, with `max_po=None` for system buyers (S04-AC-16, S04-AC-17).
  - `draft_po_quantity(decision, offer_quantity) -> int` (approve: offer quantity; edit: decision
    quantity), shared by ops-mcp and the oracle.
  - `committed_spend_from(draft_pos: Sequence[DraftPO], category, period) -> CommittedSpend`: sum of
    `landed_cost` of draft POs of that category whose `period_label(created_at)` equals `period`;
    `0.00` and count 0 when none. Oracle for the Postgres and fake contract test (S04-AC-37).
  - `console_message_ts(offer_id) -> str` (derived from sha256 of `offer_id`, determinism) and
    `expired_reason(effective_expires_at) -> str` (`effective expiry <iso> passed`, C3).
  - `outcome_message(outcome, refusal, decision, *, card, limits) -> str` (the C8 texts, plain,
    <= 300 chars; Slack escapes at render).
  - All money `Decimal` quantised to 2 places; time is always an argument (ARCH-01).
  - `config/buyers.yaml`: two fixture buyers with placeholder Slack ids, categories from the
    enum (never `other`), `max_po` `5000.00` and `2500.00` (C4).
  - `config/slack-manifest.yaml`: name "Relay", bot scopes exactly `[chat:write]`, interactivity on
    (placeholder request URL), `socket_mode_enabled: true`, no `event_subscriptions`, no
    `slash_commands`, no user scopes, no tokens (C11).
- Owned paths: `src/relay_sourcing/domain/approval.py`, `config/buyers.yaml`,
  `config/slack-manifest.yaml`, `tests/unit/approval/test_rules.py`,
  `tests/unit/approval/test_manifest.py`
- Depends-on: none (P00 landed)
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-25: each invalid variant (duplicate id, duplicate Slack pair, unknown category, `other`,
    `max_po` 0 and missing, `system:expiry`, `system:demo`, `system:x`) raises `BuyersFileError`
    naming the entry; the shipped `config/buyers.yaml` parses against
    `config.load_categories("config/categories.yaml")`.
  - S04-AC-19: `expires_at` earlier, later and absent relative to card time + 24 h give the
    expected effective expiry.
  - S04-AC-16: quantities `0`, `-1`, `2.5`, `abc`, offer quantity + 1 give refusal `quantity`;
    reasons `""`, `"   "`, 501 chars give refusal `reason`; a reason with `\x07` and U+202E is kept
    without them; a newline is kept.
  - S04-AC-17: value equal to `max_po` accepted, one cent over refused `max_po`; shipping never in
    the value; `max_po=None` (system buyer) skips the check.
  - S04-AC-37: draft POs in two categories and two months give the hand-summed landed cost for
    (category, month); another month or category gives `0.00` and count 0.
  - S04-AC-35: manifest parses with `yaml.safe_load`; bot scopes equal `["chat:write"]`;
    interactivity and Socket Mode on; no event subscriptions, slash commands or user scopes; no
    string matches `domain.text.SECRET_PATTERNS`.
- Test command: `uv run pytest -q tests/unit/approval/test_rules.py tests/unit/approval/test_manifest.py -k "test_s04_ac25_ or test_s04_ac19_ or test_s04_ac16_ or test_s04_ac17_ or test_s04_ac37_ or test_s04_ac35_"`
- Known gotchas: `yaml` is in the ARCH-01 forbidden list: `domain/approval.py` takes the parsed
  value, never a path. `Buyer`, `ApprovalCard`, `DraftPO`, `CommittedSpend`, `RefusalCode`,
  `po_id`, `period_label`, `sanitise` and `escape_mrkdwn` already exist in P00 modules: import
  them, never redefine. Money is `Decimal`, never float (the `: float|float(` grep covers
  `domain`); quantise before comparing with `max_po`. `int("2.5")` raises but `int(" 8 ")`
  succeeds: trim explicitly and test it. `-k s04_ac1` also matches `s04_ac10..19`: always select
  with the trailing underscore. The reserved-prefix check is on `system:` (any suffix).

### P04-T2: Card rendering (Block Kit and console) and the console poster
- Action: `adapters/slack_cards.py`: `build_card_view(opportunity, effective_expires_at) ->
  CardView` (pure), `to_blocks(view) -> tuple[str, list[dict]]` (fallback text, blocks) and
  `to_console_lines(view) -> list[str]` from the same view so both carry identical content (C6);
  `final_view(...)` for approve/edit (`Draft PO DPO-… created: N × $P = $T, by <buyer>. Nothing was
  sent to the supplier.`), reject, expired and `po_refused` states, without the actions block.
  Every feed-, model-, comparable- and buyer-derived string goes through `text.sanitise` then
  `text.escape_mrkdwn` (A14); caps: header 150, comparables 5 × title 80, quote 120 (ellipsis),
  description 300; link label fixed "Open offer" and only for an `https` URL (else escaped text);
  buttons Approve (primary, confirm dialog "Create a draft PO for N units, total $T? Nothing is
  sent to the supplier."), Edit quantity, Reject (danger), each `value` = `offer_id` only; modal
  builders `edit_modal(offer_id, max_quantity)` and `reject_modal(offer_id)` with
  `private_metadata = {"offer_id": ...}` only; "Critic unavailable" for verdict status
  `unavailable`, "No critic flags" for none; footer short `offer_id`, source, run id.
  `adapters/console_slack.py`: `ConsolePoster(stream: TextIO)` with `post(view) ->
  tuple[str, str]` returning `("console", domain.approval.console_message_ts(offer_id))` and
  `update(channel, ts, view)`, writing `to_console_lines` to the injected stream; no network
  (ADR-011). The stream is chosen by the caller: `sys.stderr` inside the ops-mcp stdio child
  (stdout is the MCP channel, OQ-A2, CROSS-PLAN P31), stdout in-process. `ConsolePoster` has no
  default stream, so the caller must pass one.
- Owned paths: `src/relay_sourcing/adapters/slack_cards.py`,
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
  - S04-AC-6: a title `<!channel> <https://evil.example|click> & co` (and the same in a critic
    quote, comparable title, reject reason) renders as `&lt;!channel&gt;
    &lt;https://evil.example|click&gt; &amp; co` in card, final state and confirmation; no `<!`,
    `<@`, `<#` or `<http` sequence survives from untrusted text.
  - S04-AC-28 (card part): console lines equal the Block Kit text content item by item.
- Test command: `uv run pytest -q tests/unit/approval/test_cards.py -k "test_s04_ac5_ or test_s04_ac6_ or test_s04_ac28_"`
- Known gotchas: `escape_mrkdwn` (P00) escapes `&` first; never escape twice (`&amp;lt;`). Header
  block is `plain_text`, still capped at 150. Slack section `fields` max 10, text max 3000; modal
  title max 24 chars, so never put the offer title in a modal title (R-04 §2, §7). Money formatted
  from `Decimal`, never float. ARCH-04: `adapters` never import `config`; the poster takes its
  stream as an argument. Never mention the string `OpsClient` in these modules (SEC-Q2 grep).

### P04-T3: ops-mcp server and the ops client adapter
- Action: `mcp_servers/ops.py`: `build_server(deps: OpsServerDeps) -> MCPServer` (mcp 2.3,
  `MCPServer`) exposing exactly `post_approval_card`, `update_card`, `create_draft_po`,
  `post_confirmation` (C7) with pydantic inputs and outputs, annotations
  `read_only_hint=False, destructive_hint=False, idempotent_hint=True` (documentation only).
  `OpsServerDeps` (frozen dataclass, defined here): `store: OpsStore`, `poster: CardPoster`,
  `buyers: BuyerRegistry`, `now: Clock`, `ttl_h: int`, `demo_decisions_allowed: bool` (D-3).
  `OpsStore` and `CardPoster` are `typing.Protocol`s (`@runtime_checkable`) defined here (not
  ports; D-5): `OpsStore` = stored offer + opportunity read, card get and insert-first-wins, card
  status update, decision read, draft PO upsert in one transaction, confirmation claim/release,
  log append (`ApprovalLogEntry`); `CardPoster` = `post(view)`, `update(channel, ts, view)`.
  Every `OpsStore` method signature uses only `domain` types (`Opportunity`, `ApprovalCard`,
  `Decision`, `DraftPO`, `ApprovalLogEntry`, `CardStatus`, `str`, `datetime`), so the
  implementations match it **structurally** (arch review 04-06 #6): `PostgresOpsStore` (T8,
  `adapters/postgres/approval.py`) and the test `InMemoryOpsStore` never import
  `mcp_servers.ops` (ARCH-04 forbids `adapters` -> `mcp_servers`), and nothing outside this
  module names `OpsStore`. Handlers re-validate every argument (`offer_id` `^[0-9a-f]{64}$`,
  opportunity as `Opportunity`, status in the `CardUpdate` set) and return the C7 error shape
  `{"error": {"code": OpsErrorCode, "offer_id"}}` (never SQL, stack traces, tokens or Slack raw
  errors):
  - `post_approval_card({opportunity, run_id, thread_id})`: argument must validate as
    `Opportunity` with `run_id == thread_id == opportunity.run_id` (else `invalid_argument`); the
    stored opportunity row is required (else `unknown_offer`) and supplies the card's `category`
    and the rendered content; an existing card row with a message ref -> `reused: true`, log
    `card_reused`, no post (S04-AC-1); else render (T2), post with unfurl off, then insert the card
    row (`offer_id`, `run_id`, `thread_id`, `category`, channel, ts, `posted_at = now()`,
    `effective_expires_at = domain.approval.effective_expiry(...)`, status `pending`) first-wins,
    log `card_posted`; returns `CardRef` fields (S04-AC-19, S04-AC-32).
  - `create_draft_po({offer_id})`: one store transaction: load decision; refuse `not_approved`
    unless `approve`/`edit`; `draft_po_quantity`; refuse `quantity_exceeds_offer`; refuse
    `exceeds_max_po` against the deciding buyer's `max_po`; a `via=demo` decision skips that check
    only when `deps.demo_decisions_allowed`, else it is refused `exceeds_max_po` (`system:demo` is
    never in the buyers registry; D-3); `po_value`, `unit_shipping` from
    the stored margin, `landed_cost`, `po_id(offer_id)`; upsert by `offer_id` returning the same row
    on repeat; card status `po_created`; log `draft_po_created` / `draft_po_refused` with code;
    returns the C5 `DraftPO` (S04-AC-20, AC-11). Arguments beyond `offer_id` are ignored.
  - `post_confirmation({offer_id})`: refuse `not_approved` / `no_draft_po`; claim once (D-4), update
    the card to the confirmed final state with unfurl off, status `confirmed`, log
    `confirmation_posted`; a repeat returns `reused: true` and posts nothing; a Slack failure
    releases the claim and returns `slack_unavailable` (S04-AC-22).
  - `update_card({offer_id, status, code})`: `rejected` / `expired` / `po_refused` only, final view
    without buttons, log `card_updated` (Slack errors such as `message_not_found` logged with a
    code, no retry loop); returns `CardUpdate`.
  - `make_poster(settings: OpsSettings, *, console_stream: TextIO = sys.stderr) -> CardPoster`
    (testable): `SlackPoster` (T7) when `SLACK_MODE` is socket/http, else
    `ConsolePoster(console_stream)`. Its only caller is `main()`, which never passes
    `sys.stdout`.
  - `demo_decisions_allowed(settings: OpsSettings) -> bool` (testable): `True` only when
    `settings.model_provider == "fake"` and `settings.specialist_provider == "fake"` (the same
    rule as the decision path's `providers_are_fake`; OQ-A12 change request: both fields on
    `OpsSettings` and the A13.3 ops allow-list).
  - `main() -> int`:
    - `settings = load_settings(OpsSettings)` (child class, `env_file=None`, A3; never
      `PolicySettings`, A13.6); `OpsServerDeps(..., demo_decisions_allowed=
      demo_decisions_allowed(settings))`.
    - It opens the ops-role pool on `RELAY_DATABASE_URL`, set by the spawner from
      `ChildSecrets.ops_database_url` (A13.3), with `PostgresOpsStore` (T8).
    - Poster = `make_poster(settings)`, so console cards go to stderr.
    - `load_categories(CATEGORIES_FILE)` and `parse_buyers(yaml.safe_load(BUYERS_FILE))`. The
      paths arrive absolute through `child_env` (P17). A bad buyers file refuses to start
      (exit 1, naming the entry).
    - Clock = `NOW` when set, else UTC now.
    - It runs stdio and logs JSON lines to stderr only. A missing database URL exits 1 naming
      `RELAY_DATABASE_URL`.
  `adapters/mcp_ops.py`: `McpOpsClient(client: McpClient)` implementing the A7 `OpsClient`
  signatures: `post_approval_card(opportunity)` sends `{opportunity, run_id: opportunity.run_id,
  thread_id: opportunity.run_id}` and returns `CardRef`; `update_card(offer_id, status, code=None)
  -> CardUpdate`; `create_draft_po(offer_id) -> DraftPO`; `post_confirmation(offer_id) ->
  Confirmation`. Each validates `structured_content` into the A4.7 model. Error mapping (A6):
  refusal codes (`unknown_offer`, `no_card`, `not_approved`, `quantity_exceeds_offer`,
  `exceeds_max_po`, `no_draft_po`, `invalid_argument`) -> `OpsRefused(code)`; `store_unavailable`
  -> `StoreUnavailable("ops")`; `slack_unavailable` -> `TransientError("slack_unavailable")`;
  transport errors, `MCPError` and `is_error` results -> `TransientError("ops_mcp_unavailable")`.
  Calls are serialised with an `asyncio.Lock` inside the client (sibling `Send` branches share
  it). The client never exposes a tool list to any model (SEC-Q2).
  `tests/unit/approval/conftest.py`: `InMemoryOpsStore(backing)` over P00's `InMemoryBacking`
  (cards, decisions, draft POs, confirmations, approval log, stored offers and opportunities), so
  P00's `InMemoryDecisionStore(backing)` sees the same rows; a `RecordingPoster` spy (records every
  post/update kwarg); an `Opportunity` factory with valid SPEC-02/03 fields that also records the
  offer and opportunity through `InMemoryOfferStore(backing)`; and `ops_client =
  McpOpsClient(Client(build_server(deps)))` (in-memory MCP session).
- Owned paths: `src/relay_sourcing/mcp_servers/ops.py`, `src/relay_sourcing/adapters/mcp_ops.py`,
  `tests/unit/approval/conftest.py`, `tests/unit/approval/test_ops_server.py`
- Depends-on: P04-T2
- Skills: mcp-builder, security, python-architecture
- Acceptance:
  - S04-AC-33: `list_tools()` on the in-memory client returns exactly the four names.
  - S04-AC-1 (server part): a second `post_approval_card` for the same `offer_id` returns the
    stored ref with `reused=True`, the poster records one post, the log has `card_reused`.
  - S04-AC-19 (stored): the card row's `effective_expires_at` follows the min rule with the
    injected clock.
  - S04-AC-20: reject decision -> `OpsRefused("not_approved")`; edit 8 -> quantity 8,
    `landed_cost` = 8 × (price + shipping used); approve -> offer quantity; value above `max_po`
    -> `exceeds_max_po`; repeat -> same `po_id`; tool args beyond `offer_id` are ignored.
  - AC-11 (unit): three `create_draft_po` calls leave one draft PO row.
  - S04-AC-22: `post_confirmation` without decision -> `not_approved`, without draft PO ->
    `no_draft_po`; called twice posts once (second `reused=True`).
  - S04-AC-32 (ops events): `card_posted`, `card_reused`, `card_updated`, `draft_po_created`,
    `draft_po_refused`, `confirmation_posted` appear once each per call with actor and code.
  - AC-10 (server part): with no decision row, `create_draft_po` and `post_confirmation` refuse and
    the poster records no confirmation.
  - S04-AC-28 / CROSS-PLAN P31 (`test_s04_ac28_ops_child_console_to_stderr`):
    - `make_poster(settings_factory(OpsSettings, slack_mode="console"))` returns a
      `ConsolePoster` whose stream `is sys.stderr`;
    - posting a card through it with `capsys` puts the card lines in `capsys.readouterr().err`
      and nothing in `.out`;
    - an AST scan of `mcp_servers/ops.py` finds no `print(` call and no `sys.stdout` reference.
  - S04-AC-36 (ops-mcp part, `test_s04_ac36_ops_demo_decision_needs_fake_server`, SEC review
    04-06 #8):
    - with `demo_decisions_allowed=True`, a `via=demo` approve whose value exceeds every buyer's
      `max_po` creates the draft PO;
    - with `demo_decisions_allowed=False`, the same decision row (seeded directly in the store)
      gives `OpsRefused("exceeds_max_po")`, no draft PO and a `draft_po_refused` log row;
    - `demo_decisions_allowed(settings_factory(OpsSettings, model_provider="fake",
      specialist_provider="factory"))` and `(model_provider="litellm", specialist_provider=
      "fake")` are `False`; both `fake` is `True`.
- Test command: `uv run pytest -q tests/unit/approval/test_ops_server.py -k "test_s04_ac33_ or test_s04_ac1_ or test_s04_ac19_ or test_s04_ac20_ or test_ac11_ or test_s04_ac22_ or test_s04_ac32_ or test_ac10_ or test_s04_ac28_ or test_s04_ac36_"`
- Known gotchas: mcp 2.x does not validate tool arguments before the handler: validate inside
  every handler (R-02 §2). Unexpected exceptions become a sanitised `-32603`; return C7 error
  results for expected refusals and catch both `MCPError` and `is_error` on the client side
  (R-02 §4a). Never `print()` in the server and never give `ConsolePoster` `sys.stdout` there:
  stdout is the protocol channel (R-02 §3, VERIFIED). Use `Client(server, raise_exceptions=True)`
  in tests only. The SEC-Q2 grep forbids the string `OpsClient` in `mcp_servers/`: name the server
  types `OpsServerDeps`, `OpsStore`, `CardPoster`. The crash window between the Slack post and the
  card insert can produce one duplicate card (accepted, C-10); the decision PK still bounds POs to
  one. Slack responses (`channel`, `ts`) are shape-validated before storage. `RELAY_NOW` reaches
  the child through the A13.3 baseline; `BUYERS_FILE`/`CATEGORIES_FILE` must be absolute in the
  child (its `cwd` is a fresh run directory); `child_env` makes them absolute (CROSS-PLAN P17). If a backing collection the in-memory store
  needs is not reachable through P00's `InMemoryBacking`, that is a CR to PLAN-00, not a local
  edit of `adapters/fakes.py`.

### P04-T4: Approval node and act helper
- Action: `graph/nodes/approval.py`: `make_approval(deps: ApprovalDeps)` (A8.6: `ApprovalDeps` =
  `ops: OpsClient`, `decisions: DecisionStore`; no clock, no policy; imported from the cycle-free
  `relay_sourcing.graph.deps`, CROSS-PLAN R1, never from `graph.build`) returning `async def
  body(inp: ApprovalInput, ctx: NodeContext) -> SourcingUpdate` for one `Send` payload (A8.3:
  `run_id`, `source`, `offer_id`, `opportunity`, `budget`, `usage`, `steps`). Body, in order:
  `await deps.ops.post_approval_card(inp["opportunity"])` (idempotent, the only call before the
  interrupt, S04-AC-2); `value = interrupt({"offer_id": offer_id})` (payload is only the id, never
  inside `try/except`); `value != offer_id` -> `deps.decisions.log_event(ApprovalLogEntry(at=
  ctx.now, offer_id, event="resume_anomaly", actor="graph:approval", code="offer_mismatch"))`,
  return `{"usage": UsageTotals.of(())}`; `decision = await deps.decisions.approval_for(offer_id)`;
  none -> `resume_anomaly` (`no_decision`), same return; else `return await act.act_on_decision(
  deps, decision, inp["opportunity"], ctx.now)`. Routing reads the stored `decision.action` enum
  only (P1, ARCH-08). No `ChatModel`, zero usage.
  - `class ApprovalActFailed(RuntimeError)` is defined and exported in
    `graph/nodes/approval.py` (`__all__`), with attribute `code: str` (≤ 64, the original
    `reason_code` or the exception class name) and `__cause__` set. It is non-retryable: it is
    not a `TransientError`, `TimeoutError`, `ConnectionError` or `ModelTimeout`.
  - Every exception in the P22 guard retry set (`TransientError`, `TimeoutError`,
    `ConnectionError`, `ModelTimeout`) raised after the interrupt has returned is re-raised as
    `ApprovalActFailed(code)`.
  - P05's guard also skips in-process retries for `approval` (`GuardPolicy.retry_exempt =
    {"approval"}`, CROSS-PLAN P22). The two defences together mean the body is never re-entered
    in the same task, which would call `interrupt()` a second time.
  - Failure surface (CROSS-PLAN R3, PLAN-00 A6/Q30b): the P05 guard does not retry `approval`
    and raises `NodeAttemptsExhausted(node="approval", error_type="ApprovalActFailed")` from the
    `ApprovalActFailed` (`__cause__` kept, whose own `__cause__` is the original error). The
    branch fails with its checkpoint kept; in production the `resume.sweep` re-run (T5, CROSS-PLAN
    R2) finishes it.
  `graph/nodes/act.py`: `act_on_decision(deps, decision, opportunity, now)`: approve/edit ->
  `create_draft_po(offer_id)` then, only on success, `post_confirmation(offer_id)`; an
  `OpsRefused(code)` from `create_draft_po` -> `update_card(offer_id, "po_refused", code)` and never
  `post_confirmation` (S04-AC-23); reject/expired -> one `update_card(offer_id, "rejected" |
  "expired")`, never `create_draft_po` (S04-AC-24). Returns `{"decisions": {offer_id: decision},
  "usage": UsageTotals.of(())}` (S04-AC-31). Only these two graph modules reference `OpsClient`
  (SEC-Q2).
  Test harness (in `tests/unit/approval/conftest.py`): `graph_factory(ops, decisions, *, bodies)` =
  `build_graph(fake_graph_deps(approval=ApprovalDeps(ops=ops, decisions=decisions)),
  fake_graph_policies(), checkpointer=saver, bodies={...scripted upstream...})` (A8.6, A11, A16):
  scripted `dedup`, `margin_risk` and `rank` bodies emit `new_offer_ids`, `candidates` and the
  seeded `opportunities` (recording offers and opportunities through the shared backing) so the
  real P05 trigger and guard, the real router and the real approval body run; an `invoke(graph,
  input_or_command, cfg)` helper fixes `durability="sync"` and `version="v2"`; a
  `RecordingOpsClient(inner)` wrapper records call order over `ops_client` or P00's
  `SpyOpsClient`.
- Owned paths: `src/relay_sourcing/graph/nodes/approval.py`, `src/relay_sourcing/graph/nodes/act.py`,
  `tests/unit/approval/conftest.py` (graph fixtures), `tests/unit/approval/test_approval_node.py`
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
    `resume_anomaly` logged with the `offer_id` and code.
  - S04-AC-23: approve -> call order `create_draft_po`, `post_confirmation`; a refused PO ->
    `update_card(po_refused, code)`, no confirmation.
  - S04-AC-24: reject and expired -> one `update_card` with the final status, no `create_draft_po`.
  - S04-AC-31: after all branches finish, state `decisions` has one entry per opportunity equal to
    the stored rows.
  - AC-10 (unit): with no decision rows the ops spy records zero `create_draft_po` and
    `post_confirmation` calls.
  - AC-11 (crash, failure half; `test_ac11_transient_after_resume_not_retried_in_process`): an
    ops client that raises `TransientError` once from `post_confirmation` after `create_draft_po`
    succeeded: the graph-level `ainvoke(Command(resume=...))` raises `NodeAttemptsExhausted` with
    `exc.node == "approval"` and `exc.error_type == "ApprovalActFailed"`; `exc.__cause__` is an
    `ApprovalActFailed` whose `__cause__` is the `TransientError`; the snapshot keeps the errored
    approval task, no new interrupt id appears, and the run row stays `awaiting_approval`. The
    finishing half (sweep re-run, one draft PO and one confirmation) is T5's
    `test_ac11_crash_after_po_before_checkpoint`.
  - AC-11 / CROSS-PLAN P22 (`test_ac11_approval_act_failed_contract`):
    - for each of `TransientError("x")`, `TimeoutError()`, `ConnectionError()` and
      `ModelTimeout()` raised by `create_draft_po` after the resume, the body raises
      `ApprovalActFailed` with `__cause__` set to the original error;
    - `ApprovalActFailed` is not an instance of any guard-retryable type;
    - with the real P05 guard and its default `GuardPolicy`, the ops spy records exactly one
      `create_draft_po` attempt for that invocation (no in-process retry), and the invocation
      raises `NodeAttemptsExhausted` with `error_type == "ApprovalActFailed"` for each of the four
      error types (graph-level assertion; arch review 04-06 #3);
    - `OpsRefused` is not converted (it becomes `update_card(po_refused)`).
- Test command: `uv run pytest -q tests/unit/approval/test_approval_node.py -k "test_ac09_ or test_s04_ac2_ or test_s04_ac1_ or test_s04_ac3_ or test_s04_ac4_ or test_s04_ac23_ or test_s04_ac24_ or test_s04_ac31_ or test_ac10_ or test_ac11_"`
- Known gotchas: On resume the node restarts from its first line, and every still-pending sibling
  re-executes up to its interrupt (R-01 §3): `post_approval_card` must be the only call before
  `interrupt()`. Never wrap `interrupt()` in `except Exception` (`GraphInterrupt` must propagate);
  the `ApprovalActFailed` conversion wraps only the post-interrupt act call. One `interrupt()` per
  node. Resume only with an id map (`{interrupt_id: offer_id}`). Use `version="v2"` everywhere
  (A8.6). `decisions` uses P00's `merge_by_key`; `Decision` is in `STATE_TYPES`. ARCH-03: the
  modules import `domain`, `ports`, `relay_sourcing.graph.state`, `relay_sourcing.graph.deps`
  and `langgraph` only (never `graph.build`, R1); `NodeAttemptsExhausted` is imported from
  `domain/models.py` in tests (A6); time comes
  from `ctx.now`, never `datetime.now()`. The upstream nodes are real P01-P03 code in the default
  `fake_graph_deps`; the `bodies` hook replaces only `dedup`, `margin_risk` and `rank` here (the
  stub-free routers need their keys). P06's `learn` is still the P00 stub in wave 2.

### P04-T5: Decision path, resume path and approval wiring
- Action: `bootstrap/resume.py` holds the single decision path and the single resume path
  (BLUEPRINT §5.4), used by `serve-slack`, `decide`, `expire`, the `relay schedule` sweep child and
  the demo:
  - `ResumeRuntime` (frozen): `graph`, `run_config: Callable[[str], RunnableConfig]`, `decisions:
    DecisionStore`, `ops_state: OpsState`, `buyers: BuyerRegistry`, `thread_lock`, `now: Clock`,
    `providers_are_fake: bool`, `slack_mode`, `resume_max_attempts: int`;
    `ResumeRuntime.from_runtime(runtime: Runtime, wiring: ApprovalWiring, buyers)` reads them from
    P00's `Runtime` (A13.2): `providers_are_fake = runtime.policy.model_provider == "fake" and
    runtime.policy.specialist_provider == "fake"`, `slack_mode = runtime.policy.slack_mode`,
    `run_config = runtime.run_config`, `resume_max_attempts = runtime.policy.resume_max_attempts`
    (`RESUME_MAX_ATTEMPTS`, OQ-A13 change request: readable by decider processes).
  - `make_decision_path(rt) -> DecisionPath` (A13.2 Protocol: `async __call__(request:
    DecisionRequest) -> DecisionOutcome`, A4.7). Checks in the spec's flowchart order, failing
    closed at the first failure: entry-point verification (`via=demo` requires
    `providers_are_fake` and buyer `system:demo`, for any action, CROSS-PLAN P24; a reject still
    needs its reason; else refusal `demo_not_allowed`, S04-AC-36; `via=console` requires `slack_mode == "console"`,
    else `mode`) -> actor (`buyers.by_slack` for `via=slack`, `buyers.by_id` for console; system
    buyers only for `via=system` / `via=demo`; else `unknown_buyer`) -> `decisions.card(offer_id)`
    with status `pending` (else `no_pending_card`) -> stored card category in the buyer's
    categories (system buyers skip; else `category`) -> before effective expiry (sweep: at or
    after it; else `expired`, S04-AC-18) -> `domain.approval.check_bounds` against the card's
    stored quantity and unit price -> build `Decision(decided_at=now(), via=request.via)` ->
    `decisions.record_decision` (`RecordResult`; first wins; card status `decided` in the same
    store call). Every outcome is logged through `decisions.log_event` (`decision_recorded`,
    `decision_duplicate`, `decision_refused` + code; actor per D-6). Not first ->
    `already_decided` with the stored action, buyer and time (no resume, S04-AC-9). First ->
    `ops_state.get_run(card.run_id)`: status `stopped`/`failed` -> `recorded_run_stopped`, no
    resume, no card update (S04-AC-41); else `resume_offer`. `StoreUnavailable` before record ->
    `store_unavailable`; any failure after record -> `recorded_resume_pending`. Messages from
    `domain.approval.outcome_message` (C8).
  - `async decide(rt: ResumeRuntime, request: DecisionRequest) -> DecisionOutcome` =
    `await make_decision_path(rt)(request)`. This is the public name PLAN-SPEC-06 cites. There is
    no second decision path: it is the same function object chain.
  - `resume_offer(offer_id, rt)`: thread from the card row (never a payload); inside
    `rt.thread_lock(thread_id)`: `aget_state(cfg)`, `graph.build.pending_interrupts(snapshot)`
    (`offer_id -> interrupt id`, A8.6); none -> log `resume_noop`, return success (S04-AC-12); else
    `ainvoke(Command(resume={iid: offer_id}), cfg, durability="sync", version="v2")`, log
    `resumed`; then `aget_state` again and, when no pending interrupt, no next node and no
    `stop_reason`, call `ops_state.mark_run(run_id, "completed", at=now())` (S04-AC-34). Never
    writes `stopped` (D18). `cfg = rt.run_config(thread_id)` (carries the recursion limit).
  - `sweep(rt, mode: "run" | "dry_run" | "report") -> SweepReport` (shared by `relay expire` and
    the `relay schedule` child): for each `decisions.pending()` card at or past effective expiry,
    the decision path with `DecisionRequest(action="expired", via="system", buyer_id=
    SYSTEM_EXPIRY, reason=expired_reason(...))` (S04-AC-26); for each `decisions.cards(["decided"])`
    card whose interrupt is still pending, `resume_offer` unless the run is `stopped`/`failed`
    (S04-AC-27); orphaned approvals = `decisions.approved_without_po()` whose branch has no pending
    interrupt or whose run is `stopped`/`failed`, each with buyer, action, `decided_at` and the
    run's `stop_reason` (S04-AC-39); `dry_run` lists without acting; `report` records and resumes
    nothing.
    - **Errored-branch re-run** (CROSS-PLAN R2; arch review 04-06 #1, CRITICAL): a branch that
      fails after its interrupt was answered (for example `post_confirmation` after
      `create_draft_po`, an `update_card` after a reject, or the `learn` node's `record_run` after
      the last branch) leaves the run `awaiting_approval` with an errored task and no pending
      interrupt for it; no click or decided card would ever resume it. In `run` mode, after the
      expiry and decided-card steps, `sweep` re-runs each such run:
      1. Candidates: the distinct `run_id`s of `decisions.cards(<every CardStatus except
         pending>)` whose `ops_state.get_run(run_id).status == "awaiting_approval"` (no new port
         method; OQ-A14 proposes `OpsState.list_runs(status)` as a later optimisation).
      2. Inside `rt.thread_lock(thread_id)`: `snapshot = await graph.aget_state(cfg)`; the run is
         a candidate only when some `snapshot.tasks` entry has `error` set and that task has no
         pending interrupt. Otherwise skip (nothing logged).
      3. Kill gate: `ops_state.kill_state(source)` engaged (global or the run's source) -> skip
         without consuming an attempt and report it as `rerun_blocked_kill`. The guard still
         checks the kill switch inside the re-run (BLUEPRINT §5.3), so a switch engaged in between
         also blocks every gated call (S04-AC-40).
      4. Bound: `attempts = await ops_state.bump_resume_attempts(run_id)`; `attempts >
         rt.resume_max_attempts` -> no re-run, report it as orphaned with reason `rerun_exhausted`
         (S04-AC-39 report lines gain `reason=`), log `resume_exhausted` once.
      5. Re-run: `await graph.ainvoke(None, cfg, durability="sync", version="v2")` (re-executes only
         the errored tasks; answered interrupts are not re-asked; sibling interrupts stay pending),
         log `resumed` with code `rerun`; a raise (for example `NodeAttemptsExhausted`) is caught,
         logged with its `error_type` only, and left for the next sweep. Then the same completion
         check as `resume_offer` (no pending interrupt, no next node, no `stop_reason` ->
         `mark_run(run_id, "completed", at=now())`, S04-AC-34).
      `dry_run` lists the candidates as `rerun offer=<short> run=<short>` without bumping or
      re-running; `report` lists them and the exhausted ones without acting. The re-run is the
      same `ainvoke` path as every resume; the decision path is not involved (the decision row
      already exists), so no second decision path exists.
  `bootstrap/wire_approval.py`: `provide(ctx: WireContext) -> ApprovalWiring` (A13.2):
  - buyers: in `decider` mode, `parse_buyers(yaml.safe_load(Path(ctx.policy.buyers_file).
    read_text(encoding="utf-8")), ctx.categories)` (`PolicySettings`, CROSS-PLAN P16). In `worker` and `demo` mode the registry is empty, so
    only system buyers decide there. There is no `isinstance` test on `ctx.settings`.
    `BuyersFileError` propagates to the caller's "refuse to start" (exit 1).
  - fake mode (`ctx.pools is None`): `approval = ApprovalDeps(ops=<P00 SpyOpsClient(ctx.backing)
    wrapped by a console echo>, decisions=InMemoryDecisionStore(ctx.backing))`; the echo (a
    private class in this module) renders `to_console_lines(build_card_view(...))` to stdout on
    each non-reused `post_approval_card` and the final view on `update_card` and
    `post_confirmation`, when `SLACK_MODE=console` (S04-AC-28 in `relay demo`, D-5); `thread_lock`
    = one `asyncio.Lock` per thread id.
  - Postgres mode:
    - `ops = McpOpsClient(await ctx.spawn("ops", {}))`. The second argument is only the extra
      keys. P00's spawner calls `child_env("ops", {}, settings=ctx.settings, policy=ctx.policy)`
      (A13.3), which adds `SLACK_MODE`, `SLACK_CHANNEL`, absolute `BUYERS_FILE` /
      `CATEGORIES_FILE` and `APPROVAL_TTL_H` from `ctx.policy`, `RELAY_SLACK_BOT_TOKEN` from the
      process settings (socket/http only) and `RELAY_DATABASE_URL` (= `ops_database_url`) from
      `ChildSecrets` (CROSS-PLAN P17).
    - The Postgres `DecisionStore` and `pg_thread_lock` (T8) run on `ctx.pools["app"]`.
    - In `relay demo --postgres`, P00 opens a decider pool for decisions (A12, CROSS-PLAN P24).
      `wire_approval` uses `ctx.pools["decider"]` for the `DecisionStore` and `pg_thread_lock`
      when that key is present, else `"app"` (A13.2).
  - `decision_path = lambda runtime: make_decision_path(ResumeRuntime.from_runtime(runtime,
    wiring, buyers))`. P00's `common` hands the same `DecisionStore` to `MarginRiskDeps` and
    `GuardDeps` (X5); `relay demo --approve-all` reaches this path through
    `ApprovalWiring.decision_path` (S04-AC-36).
- Owned paths: `src/relay_sourcing/bootstrap/resume.py`, `src/relay_sourcing/bootstrap/wire_approval.py`,
  `tests/unit/approval/conftest.py` (runtime fixtures), `tests/unit/approval/test_decision_path.py`,
  `tests/unit/approval/test_resume.py`, `tests/unit/approval/test_wire_approval.py`
- Depends-on: P04-T4
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-8: Slack, console, sweep and demo requests pass through the decision path (spy) with
    their entry point's `via`; a second record returns `already_decided` and the stored row is
    unchanged.
  - S04-AC-9: double click, redelivery and repeated console decide produce no second resume; a
    click and a sweep racing (`asyncio.gather`) and two sweeps racing give one decision and one
    effective resume.
  - S04-AC-10: the resume map key equals the interrupt id from `pending_interrupts` for the
    `offer_id`; the thread is taken from the card row even when the request carries another; the
    lock spy shows the resume inside the thread lock.
  - S04-AC-12: a second resume of an answered interrupt returns success and logs `resume_noop`.
  - S04-AC-15 (path): unknown identity and out-of-category buyer -> refused, no decision, no
    resume, `decision_refused` logged; a console request with buyer `system:expiry` ->
    `unknown_buyer`.
  - S04-AC-16, S04-AC-17, S04-AC-18 (path): refusals record nothing; a request at the effective
    expiry instant is refused `expired`.
  - S04-AC-34: with two branches, the first resume leaves the run `awaiting_approval`, the second
    calls `mark_run(..., "completed", at=...)` on `InMemoryOpsState`; a kill-stopped resume does not.
  - S04-AC-36 (CROSS-PLAN P24):
    - `via=demo` with model provider `litellm` (settings only, no network) or with buyer
      `b-anna` is refused `demo_not_allowed`, and nothing is recorded;
    - with fakes and `system:demo`, approve, edit (quantity 1) and reject (with a reason) are
      each recorded;
    - `test_s04_ac36_decide_alias_same_path`: `resume.decide(rt, req)` gives the same outcome
      and the same spy calls as `make_decision_path(rt)(req)`.
  - S04-AC-40: global kill switch on in `InMemoryOpsState` (real P05 guard): an approve records the
    decision, the ops spy sees no `create_draft_po`, `post_confirmation` or `update_card`; after
    release, `sweep()` and a direct `graph.ainvoke(None, cfg)` still create no draft PO.
  - S04-AC-41: run `stopped` with a sibling card pending: a console approve is recorded, outcome
    `recorded_run_stopped`, no resume, no gated call, no card update; a sweep past expiry records
    `expired` without resuming; report mode lists the approve as orphaned.
  - S04-AC-28 (demo part): `wire_approval.provide` in fake mode with `SLACK_MODE=console` prints the
    card lines on the first post and nothing on a reused post.
  - Wiring, CROSS-PLAN P16/P17 (`test_s04_ac8_wire_approval_policy_and_pools`):
    - in `decider` mode the buyers registry comes from `ctx.policy.buyers_file` (a `tmp_path`
      file);
    - in Postgres mode the spy `ctx.spawn` receives `("ops", {})`;
    - the `DecisionStore` is built on `ctx.pools["app"]`, or on `ctx.pools["decider"]` when
      that key is present.
  - AC-11: double click and redelivery through the decision path leave one draft PO and one
    confirmation.
  - AC-14 (unit): a reject with a reason stores it (after control stripping) in the decision store
    and in state `decisions[offer_id].reason`.
  - AC-12 (unit): clock past effective expiry, `sweep()`: decision `expired` by `system:expiry`
    `via=system`, card updated `expired`, branch finished, `learn` (spy body) runs after the last
    branch.
  - S04-AC-26, S04-AC-27, S04-AC-39: as described above, on the in-memory runtime.
  - AC-11 (crash finished by the sweep; `test_ac11_crash_after_po_before_checkpoint`; arch
    review 04-06 #1): the T4 crash setup (one `TransientError` from `post_confirmation` after
    `create_draft_po` succeeded, real P05 guard) leaves the run `awaiting_approval` with an errored
    approval task; nothing else touches it; one `sweep(rt, "run")` re-runs it: exactly one draft
    PO, one confirmation, card `confirmed`, `resumed` logged with code `rerun`, and the run row
    `completed`; a second sweep finds no candidate and changes nothing. The test never calls
    `ainvoke(None)` itself.
  - R2 bounds (`test_s04_ac27_sweep_rerun_bounded_then_orphaned`): with `post_confirmation`
    failing on every call and `resume_max_attempts=3`, three sweeps re-run (one ops spy call each),
    the fourth does not re-run, `--report`-mode `sweep` lists the offer as orphaned with
    `reason=rerun_exhausted`, and `resume_exhausted` is logged once.
  - R2 kill gate (`test_s04_ac27_sweep_rerun_kill_gated`): with the global kill switch engaged in
    `InMemoryOpsState`, a sweep re-runs nothing, bumps no attempt and the ops spy records no call;
    after release the next sweep finishes the branch.
  - R2 learn (`test_s04_ac27_sweep_reruns_errored_learn`): a scripted `learn` body (via the
    `bodies` hook) raising once after the last branch finished leaves the run `awaiting_approval`;
    one sweep re-runs only `learn` (the ops spy records no further call) and marks the run
    `completed`.
  - R2 dry run (`test_s04_ac27_sweep_dry_run_lists_rerun`): `dry_run` lists the errored run and
    neither bumps attempts nor invokes the graph (graph spy).
  - S04-AC-32 (decision events): `decision_recorded`, `decision_duplicate`, `decision_refused`,
    `resumed`, `resume_noop` each logged once per event.
- Test command: `uv run pytest -q tests/unit/approval/test_decision_path.py tests/unit/approval/test_resume.py tests/unit/approval/test_wire_approval.py -k "test_s04_ac8_ or test_s04_ac9_ or test_s04_ac10_ or test_s04_ac12_ or test_s04_ac15_ or test_s04_ac16_ or test_s04_ac17_ or test_s04_ac18_ or test_s04_ac34_ or test_s04_ac36_ or test_s04_ac40_ or test_s04_ac41_ or test_s04_ac28_ or test_ac11_ or test_ac14_ or test_ac12_ or test_s04_ac26_ or test_s04_ac27_ or test_s04_ac39_ or test_s04_ac32_"`
- Known gotchas: Look up the interrupt id inside the lock immediately before resuming; never cache
  it (sibling re-execution re-interrupts). Two simultaneous `ainvoke` on one thread are unsafe:
  every resume goes through the lock (R-01 §3). Only the record winner resumes; the decision PK is
  the guard, not Slack retry headers (R-04 §4). The guard (P05) writes `stopped`, the resume path
  only `completed` (D18). Approval branches are exempt from the deadline but not from the kill
  switch or cost budget (BLUEPRINT §5.3). Seed the run row in `InMemoryOpsState` as `running` then
  `awaiting_approval` before resuming: its transition guard (A11) refuses `completed` from an
  unknown run, and it drops the `awaiting_approval -> running` transition (CROSS-PLAN P22,
SPEC-05 diagram); the R2 re-run therefore never marks the run `running`, it stays
  `awaiting_approval` until the completion check marks it `completed`. A failed task appears in
  `StateSnapshot.tasks` with `error` set and empty `interrupts` (R-01 §3): spike it once against
  `InMemorySaver` and `pg_saver` and pin the attribute names in a test helper. `ainvoke(None)` on a
  thread with an errored task re-runs only that task (P00 capability test, CLARIFICATIONS D17). A `Decision` that fails the A4.7 invariants raises `ValidationError` at
  construction: map it to a refusal, never let it escape. `DecisionRequest.quantity` is text
  (A4.7). bootstrap may import `graph.build` (`pending_interrupts`) but nothing imports bootstrap.
  No `datetime.now()`: use `rt.now`.

### P04-T6: `relay decide` and `relay expire`
- Action: `bootstrap/decide.py`: `main(argv: Sequence[str]) -> int` (argv tail passed unparsed by
  `cli.py`, A12) parses `--offer --buyer --action approve|reject|edit [--quantity N] [--reason
  TEXT]` (quantity and reason taken as text; argparse errors caught and returned as 2); builds
  `settings = load_settings(SlackSettings)` and `policy = load_settings(PolicySettings)`
  (CROSS-PLAN P16; both inside `main`) and refuses with exit 5 and records nothing unless
  `policy.slack_mode == "console"` (checked before any runtime or DB work, S04-AC-29); opens
  `open_runtime(settings=settings, mode="decider", postgres=True, now=make_clock(policy),
  policy=policy)` (decider-role pool from `DECIDER_DATABASE_URL`, A3) and calls
  `run_decide(args, path, os_user)` with `path = runtime.wirings`' approval `decision_path(runtime)`
  and `os_user = getpass.getuser()`: `DecisionRequest(via="console", buyer_id=..., os_user=...)`,
  log `via=console` + OS user, print one line `<outcome> offer=<short> action=<action>
  buyer=<buyer_id>` (`refused:<code>` for refusals), and map outcomes to exit codes per C8 (0
  recorded or `recorded_run_stopped`, 3 `already_decided`, 5 refused, 6 `recorded_resume_pending`,
  1 `store_unavailable` or missing database URL, 2 usage error). `bootstrap/expire.py`: `main(argv)
  -> int` with `[--dry-run | --report]` (both -> exit 2); same settings and runtime; calls
  `resume.sweep()`, prints `expired offer=…`, `reconciled offer=…`, the summary `expired=N
  reconciled=M orphaned=K` or the `--report` lines (`orphaned offer=<short> buyer=… action=…
  decided_at=… stop_reason=…` then `orphaned=K`); exit 0, 1 store unavailable. Both run with only
  the A13.3 `expire` env allow-list when `relay schedule` spawns them; `RELAY_OPS_DATABASE_URL`
  (loaded only through `load_child_secrets("ops")` by P00's spawner, R4, PLAN-00 Q30d; nothing in
  P04 holds a full `ChildSecrets`) is only forwarded to the ops-mcp child through P00's spawner,
  `child_env("ops", {}, settings=settings, policy=policy)` (A13.3; CROSS-PLAN P8, BLUEPRINT §8;
  OQ-A1). `BuyersFileError` from `open_runtime` -> exit 1 with one
  line naming the entry.
- Owned paths: `src/relay_sourcing/bootstrap/decide.py`, `src/relay_sourcing/bootstrap/expire.py`,
  `tests/unit/approval/test_cli_decide.py`, `tests/unit/approval/test_expire.py`
- Depends-on: P04-T5
- Skills: python-architecture, security
- Acceptance:
  - S04-AC-28: console mode prints the card (T2 lines) when a branch posts; `run_decide` with an
    approve exits 0 and the approval log shows `via=console` and the OS user.
  - S04-AC-29: `main([...])` with `RELAY_SLACK_MODE=socket` exits 5, `open_runtime` is never
    called and the store spy records nothing.
  - S04-AC-15: `--buyer` not in the buyers file exits 5; nothing recorded or resumed.
  - S04-AC-9: repeated `relay decide` for one offer exits 3 the second time, no resume; two
    concurrent `expire` sweeps (gathered) give one `expired` decision and one resume.
  - AC-12 / S04-AC-26: `--dry-run` lists due offers and records nothing; the default run prints
    `expired=N reconciled=M orphaned=K` with the expected counts.
  - S04-AC-26 (SEC-SECRET, CROSS-PLAN P8): with distinct sentinel `RELAY_DECIDER_DATABASE_URL` and
    `RELAY_OPS_DATABASE_URL` in the env, `expire.main([])` opens pools only with the decider URL
    (patched `open_pool` records URLs) and the ops URL appears only in the env handed to the
    ops-mcp spawn (patched `spawn_mcp`) (`test_s04_ac26_expire_never_connects_with_ops_url`).
  - S04-AC-27: record a decision, simulate a crash before resume (resume stub raises), run expire:
    the branch resumes once and an approve yields one draft PO.
  - S04-AC-39: `--report` lists the kill-blocked approve, the approve whose resume found no
    interrupt and the approve recorded on a `stopped` run, with buyer, action, `decided_at`, stop
    reason; nothing recorded or resumed; both flags together exit 2.
  - S04-AC-39 / CROSS-PLAN R2 (`test_s04_ac39_expire_report_rerun_exhausted`): an errored branch
    past `RESUME_MAX_ATTEMPTS` appears as `orphaned offer=<short> ... reason=rerun_exhausted`;
    `--dry-run` prints `rerun offer=<short> run=<short>` for an errored branch still within its
    bound; the default run's summary counts it in `reconciled` once it finishes.
  - S04-AC-41: `relay decide` on a stopped run prints `recorded_run_stopped` and exits 0.
- Test command: `uv run pytest -q tests/unit/approval/test_cli_decide.py tests/unit/approval/test_expire.py -k "test_s04_ac28_ or test_s04_ac29_ or test_s04_ac15_ or test_s04_ac9_ or test_ac12_ or test_s04_ac26_ or test_s04_ac27_ or test_s04_ac39_ or test_s04_ac41_"`
- Known gotchas: Settings are instantiated inside `main` (never at import); tests use the A16
  `settings_factory` (`_env_file=None`) and drive `run_decide` / `sweep` with the in-memory runtime,
  so no unit test opens Postgres. argparse raises `SystemExit(2)` on errors: catch it and return the
  code. A non-integer `--quantity` is refusal `quantity` (5), not a usage error (2). Exit codes per
  BLUEPRINT §2.1 / D13 (4 is reserved for "not implemented yet"). Never print a secret or a DB URL
  in error output (`mask_secrets` on any exception text).

### P04-T7: Slack app (Socket Mode and HTTP) and `relay serve-slack`
- Action: `adapters/slack_app.py`:
  - `SlackPoster(client: AsyncWebClient, channel: str)` (the `CardPoster` of T3, used by ops-mcp
    `main`): `chat_postMessage(..., unfurl_links=False, unfurl_media=False)` and `chat_update(...)`
    with the same flags and both `text` and `blocks`; validates returned `channel` / `ts`; maps
    `message_not_found`, `cant_update_message` and transport errors to codes. The client is built
    by the caller with an explicit `base_url="https://slack.com/api/"`.
  - `build_app(*, decision_path: Callable[[DecisionRequest], Awaitable[DecisionOutcome]],
    decisions: DecisionStore, buyers: BuyerRegistry, client: AsyncWebClient, signing_secret: str |
    None, process_before_response: bool) -> AsyncApp` (arch review 04-06 #2, CRITICAL): the
    callback type uses only `domain` models; it is spelled as `relay_sourcing.ports.DecisionPath`
    (the A7 Callable alias, PLAN-00 Q30c) or written out as above, never a `bootstrap` type (ARCH-04:
    `adapters` never import `bootstrap`; the import-linter contract and
    `test_s04_ac30_slack_app_imports_no_bootstrap` check it) with `token_verification_enabled=False` only where the client is injected; request
    verification never disabled. Thin handler functions (module level, directly testable):
    `on_approve`, `on_edit_click`, `on_reject_click`, `on_edit_submit`, `on_reject_submit`. Each
    awaits `ack()` first (S04-AC-14). Click handlers then check permission. Identity is pinned
    (SEC-SL; SEC review 04-06 #10): `slack_identity(body) -> tuple[str, str] | None` reads
    `user_id = body["user"]["id"]` and `team_id = body["user"]["team_id"]`, falling back to
    `body["team"]["id"]` only when `user.team_id` is absent; a missing or non-string id, or a
    `body["user"]["team_id"]` that differs from `body["team"]["id"]` when both are present (a user
    from an external organisation acting in a shared channel), gives `None` -> refused
    `unknown_buyer`. The pair goes to `buyers.by_slack(team_id, user_id)`; nothing else in the
    payload (`user.name`, `username`, button values) identifies a buyer. Stored category via
    `decisions.card(offer_id)`; refused -> ephemeral message, no modal (S04-AC-15); Edit/Reject
    open the modal immediately with `trigger_id` (`edit_modal` with `number_input`
    `is_decimal_allowed=False`, min 1, max stored offer quantity; `reject_modal` multiline, max 500).
    Approve calls `decision_path(DecisionRequest(via="slack", slack_team_id=..., slack_user_id=...,
    action="approve", offer_id=...))`. Submit handlers re-read `offer_id` from `private_metadata`
    only, run `parse_quantity` / `clean_reason` first and answer format errors inside the ack as
    `response_action="errors"`; refusals that need stored rows come back from the decision path
    and are sent as an ephemeral message with the same field wording (D-2). Outcome texts from
    `DecisionOutcome.message`, escaped. Raw payloads, `trigger_id`, `response_url` never logged.
  - Third-party loggers (SEC-SECRET, SEC-TRACE; SEC review 04-06 #6): `quiet_slack_loggers()`
    sets `slack_bolt`, `slack_sdk`, `aiohttp` (and its children `aiohttp.access`,
    `aiohttp.client`, `aiohttp.server`, `aiohttp.web`) to `max(logging.WARNING, current)` and
    `propagate` unchanged; `build_app` calls it, and `AsyncApp(logger=...)` receives a logger
    pinned at WARNING. Their DEBUG output can contain request bodies, `trigger_id`,
    `response_url` and tokens. `RELAY_LOG_LEVEL=DEBUG` never lowers them.
  - `dispatch_http(app, raw_body: bytes, headers) -> tuple[int, str]` so tests drive Bolt's full
    HTTP path (signature middleware) without importing `slack_bolt` themselves.
  `bootstrap/slack.py`: `main(argv) -> int`: `settings = load_settings(SlackSettings)`, `policy =
  load_settings(PolicySettings)`; exit 2 before connecting, naming the setting and never its
  value, when `policy.slack_mode` is `console`, when socket lacks the bot or app token, when
  http lacks the bot token or signing secret, or when `SLACK_API_URL` is in the environment
  (S04-AC-30); then `open_runtime(settings=settings, mode="decider", postgres=True,
  now=make_clock(policy), policy=policy)`, the approval
  wiring's `decision_path(runtime)` and `decisions`, the buyers registry, an `AsyncWebClient(token=
  bot_token, base_url="https://slack.com/api/")`, `build_app(...)`; socket ->
  `AsyncSocketModeHandler(app, app_token).start_async()`; http -> Bolt's built-in aiohttp server on
  `SLACK_HTTP_HOST:SLACK_HTTP_PORT`. Fixture payloads (redacted, synthetic ids) in
  `tests/unit/approval/fixtures/slack/`.
- Owned paths: `src/relay_sourcing/adapters/slack_app.py`, `src/relay_sourcing/bootstrap/slack.py`,
  `tests/unit/approval/test_slack_app.py`, `tests/unit/approval/test_serve_slack.py`,
  `tests/unit/approval/fixtures/slack/*.json`
- Depends-on: P04-T5
- Skills: security, python-architecture
- Acceptance:
  - S04-AC-7: every `chat_postMessage` and `chat_update` call on the mocked web client carries
    `unfurl_links=False, unfurl_media=False`.
  - S04-AC-13: signed synthetic requests (fixed secret, signature computed with `hmac` in the test,
    timestamps per D-8): a tampered body and a timestamp 6 minutes old both return 401 and the
    decision-path and store spies record nothing; a valid request returns 200.
  - S04-AC-14: the ack spy is awaited before any `decisions.card`, store or decision-path call; for
    Edit and Reject `views_open` is called right after the ack and the permission check.
  - S04-AC-15: unknown `(team_id, user_id)` and an out-of-category buyer refused at click (no
    `views_open`) and again at submit (buyer removed between click and submit); ephemeral refusal,
    nothing recorded, refusal logged.
  - S04-AC-16 (modal): quantity `0`, `2.5`, reason `"   "`, 501 chars answered with field errors in
    the ack; nothing recorded.
  - AC-11 (redelivery): the same signed Approve request dispatched twice -> one decision, one
    resume, one draft PO; the second actor sees `already_decided`.
  - S04-AC-30: console mode, socket without app token, http without signing secret, and
    `SLACK_API_URL` set each exit 2 without calling `open_runtime`; captured stdout/stderr contain
    no token text.
  - S04-AC-32 (Slack part): a scan of log rows and captured logs finds no `trigger_id`,
    `response_url` or raw payload keys.
  - S04-AC-32 DEBUG capture (`test_s04_ac32_slack_debug_logs_carry_no_secrets`): with the root
    logger and `RELAY_LOG_LEVEL` at DEBUG and `caplog.set_level(logging.DEBUG)` on the root, a
    signed Approve, an Edit click (with `views_open`) and a modal submit dispatched through
    `dispatch_http` and a `chat_postMessage` on the mocked client leave `slack_bolt`, `slack_sdk`
    and `aiohttp*` loggers at an effective level >= WARNING; the captured text contains none of the
    planted bot token, signing secret, `trigger_id`, `response_url` or raw body.
  - Identity (`test_s04_ac15_identity_fields_pinned`): a known `(team_id, user_id)` in
    `user.team_id` is accepted; with only `team.id` the fallback is used; `user.team_id`
    differing from `team.id` (external-org user) is refused `unknown_buyer` and nothing is
    recorded; a payload whose `user.name` matches a buyer id but whose ids do not is refused.
  - ARCH-04 (`test_s04_ac30_slack_app_imports_no_bootstrap`): an AST scan of
    `adapters/slack_app.py` finds no `relay_sourcing.bootstrap` or `relay_sourcing.config` import;
    `inspect.signature(build_app).parameters["decision_path"].annotation` resolves to a Callable
    over `DecisionRequest` and `DecisionOutcome`.
- Test command: `uv run pytest -q tests/unit/approval/test_slack_app.py tests/unit/approval/test_serve_slack.py -k "test_s04_ac7_ or test_s04_ac13_ or test_s04_ac14_ or test_s04_ac15_ or test_s04_ac16_ or test_ac11_ or test_s04_ac30_ or test_s04_ac32_"`
- Known gotchas: Ack within 3 s; `trigger_id` lives 3 s and is single use, so open the modal
  before any slow work (R-04 §4, §7). `slack_bolt` 1.31+ reads `SLACK_API_URL` for the client base
  URL: always pass `base_url` explicitly and refuse to start when it is set (P00's conftest removes
  it for unit tests; S04-AC-30 sets it with `monkeypatch`). `slack-bolt==1.31.2` and
  `slack-sdk==3.52.0` are the A1 pins; add nothing. ARCH-04: `slack_app.py` never imports `config`;
  tokens arrive as plain arguments from bootstrap. Unit tests must not import `slack_bolt` directly
  (python-architecture §7 grep): go through `build_app` / `dispatch_http`. Never disable
  `request_verification_enabled`. Spike first (R-04 §6 UNVERIFIED): `AsyncApp(client=...,
  token_verification_enabled=False)` dispatching hermetically with sockets disabled,
  `process_before_response=True` for deterministic tests, whether `number_input` arrives as a
  string (cast inside `try`), the built-in aiohttp HTTP server entry point, and confirm the pinned
  identity fields (`body["user"]["id"]`, `body["user"]["team_id"]`, fallback `body["team"]["id"]`)
  appear in block-action and view-submission payloads; if the spike shows another shape, that is
  an Open question, not a silent change. Button `value` and
  `private_metadata` are untrusted: only the `offer_id` is read and re-checked against stored rows.
  `serve-slack` also spawns ops-mcp (decider runtime), so P00's spawner loads
  `RELAY_OPS_DATABASE_URL` with `load_child_secrets("ops")` only to pass it on (BLUEPRINT §8,
  CROSS-PLAN R4).

### P04-T8: Migration 003, Postgres approval stores and the thread lock
- Action: `migrations/003_approval.sql` (ADR-013; applies after 001 and in any order relative to
  002/004/005; one transaction under the A9.1 runner):
  - Roles: a `DO` block creating, if absent, the NOLOGIN group roles 003 grants to (`relay_app`,
    `relay_decider`, `relay_ops`, `relay_learn`), per the A9.3 convention.
  - `approval_cards` (`offer_id` PK `REFERENCES opportunities`, C5 columns, `status` CHECK in
    `CardStatus`); `decisions` (`offer_id` PK `REFERENCES approval_cards`, C3 columns, `action`
    CHECK, `via` CHECK, reserved-buyer CHECKs mirroring A4.7, `UNIQUE (offer_id, action)`);
    `draft_po` (`offer_id` PK, C5 columns, `decision_action` CHECK in (`approve`,`edit`),
    `FOREIGN KEY (offer_id, decision_action) REFERENCES decisions (offer_id, action)`,
    `confirmation_claimed_at timestamptz NULL`, index `(category, created_at)`); `approval_log`
    (`id bigint GENERATED ALWAYS AS IDENTITY`, C5 columns, `event` CHECK in `ApprovalEvent`, partial
    unique index on `offer_id` where `event = 'confirmation_posted'`). No payload column anywhere.
  - Grants on these four tables only (A9.3: later migrations grant on their own tables):
    `relay_decider` SELECT on all four, INSERT on `decisions` and `approval_log`, `UPDATE (status)`
    on `approval_cards`; `relay_ops` SELECT, INSERT and `UPDATE (status)` on `approval_cards`,
    SELECT/INSERT/UPDATE on `draft_po`, SELECT on `decisions`, SELECT/INSERT on `approval_log`;
    `relay_app` SELECT on all four and INSERT on `approval_log` (the worker's committed-spend reads,
    `approval_for` and `resume_anomaly` logs when `relay schedule` re-runs a failed branch);
    `relay_learn` SELECT on all four (SPEC-06 anti-join, sales candidates and joins, CROSS-PLAN
    P31). `REVOKE UPDATE, DELETE, TRUNCATE` on `decisions` and
    `approval_log` from `PUBLIC` and all four roles. `runs`, `offers`, `opportunities` (001),
    004/005 tables and checkpoint tables are granted by their owners (A9.3), never here.
  `adapters/postgres/approval.py` (SEC-SQL, IDEM-01):
  - `PostgresDecisionStore(pool)` implementing every A7 `DecisionStore` method: `record_decision`
    via `INSERT ... ON CONFLICT (offer_id) DO NOTHING RETURNING` plus card status `decided` in the
    same transaction, then a select of the stored row -> `RecordResult`; `approval_for`; `card` /
    `cards(statuses)` / `pending()` joined with `offers` (`quantity`, `price`) and the stored margin
    shipping from `opportunities.opportunity` -> `ApprovalCard`; `approved_without_po()`;
    `log_event` (append); `approval_log(offer_id=None)`; `committed_spend(category, period)` as one
    parameterised `SUM(landed_cost)`, `count(*)` over `draft_po` by category and UTC month.
  - `PostgresOpsStore(pool)` matching T3's `OpsStore` **structurally** (domain-typed methods
    only; it never imports `mcp_servers.ops`, ARCH-04; arch review 04-06 #6): `create_draft_po` in
    one transaction
    with `SELECT ... FOR UPDATE` on the decision row and stored offer/opportunity reads; upsert
    `ON CONFLICT (offer_id) DO NOTHING` then select; confirmation claim via `UPDATE draft_po SET
    confirmation_claimed_at = %s WHERE offer_id = %s AND confirmation_claimed_at IS NULL`.
  - `pg_thread_lock(pool, thread_id)`: async context manager holding
    `pg_advisory_lock(hashtextextended(%s, 0))` on a dedicated connection for the block and
    `pg_advisory_unlock` in `finally`; the key is the `thread_id` (= `run_id`), the same key P05's
    `run_lease` uses, so a scheduler resume and a P04 resume of one thread exclude each other.
  - `bootstrap/wire_approval.py` (store selection): in Postgres mode the `DecisionStore` and the
    lock use `ctx.pools["app"]`, the process's own role pool (CROSS-PLAN P17), or
    `ctx.pools["decider"]` in `relay demo --postgres` (P24, A13.2).
  - `tests/unit/approval/test_decision_store_contract.py`: one parametrised `DecisionStore`
    contract (A7: "a real adapter and its fake share a contract test written by the phase that
    owns the real adapter"): `[fake]` = P00's `InMemoryDecisionStore` (unmarked), `[postgres]` =
    `PostgresDecisionStore` on `pg_db` (marked `integration`); cards are seeded per param
    (`InMemoryOpsStore` / `PostgresOpsStore`).
- Owned paths: `migrations/003_approval.sql`, `src/relay_sourcing/adapters/postgres/approval.py`,
  `src/relay_sourcing/bootstrap/wire_approval.py` (store selection),
  `tests/unit/approval/test_decision_store_contract.py`, `tests/integration/test_approval_store.py`
  (P04 runs alone in wave 2 and every earlier migration has landed, so `pg_db` is allowed here;
  CROSS-PLAN R5 only forbids it while siblings are in flight)
- Depends-on: P04-T3, P04-T5
- Skills: security, python-architecture
- Acceptance:
  - S04-AC-21: as superuser, inserting a draft PO for a rejected or missing decision fails on the
    composite FK / CHECK; `SET ROLE relay_ops` then INSERT/UPDATE on `decisions` fails with a
    permission error; `SET ROLE relay_decider` then UPDATE on `decisions` fails.
  - S04-AC-21 / CROSS-PLAN P31 (`test_s04_ac21_learn_and_app_read_grants`, integration):
    - under `SET ROLE relay_learn`, SELECT on `approval_cards`, `decisions`, `draft_po` and
      `approval_log` succeeds, and so does the SPEC-04 C5 anti-join query;
    - INSERT into each of the four tables fails with `InsufficientPrivilege`;
    - under `SET ROLE relay_app`, SELECT on `decisions` and `approval_cards` succeeds (the
      learn node's `stored_outcomes` in the worker after a resume), as do SELECT on `draft_po`
      and INSERT on `approval_log`;
    - INSERT into `decisions` fails.
  - S04-AC-21 negative grants (`test_s04_ac21_negative_grants_matrix`, integration; SEC review
    04-06 #7; each statement on a dedicated connection under `SET ROLE`, expecting
    `InsufficientPrivilege` and no row change, checked afterwards as superuser):
    - `relay_app`: INSERT and UPDATE on `draft_po`; `UPDATE approval_cards SET status`; INSERT
      on `decisions`;
    - `relay_decider`: INSERT and UPDATE on `draft_po`; UPDATE of any `approval_cards` column
      other than `status`;
    - `relay_ops` and `relay_learn`: INSERT, UPDATE, DELETE on `decisions`;
    - every one of `relay_app`, `relay_decider`, `relay_ops`, `relay_learn`: UPDATE, DELETE and
      TRUNCATE on `decisions` and `approval_log`; DELETE and TRUNCATE on `draft_po` and
      `approval_cards`.
  - OpsStore structural match (`test_s04_ac20_ops_store_structural`, unit): `isinstance(
    PostgresOpsStore(<unopened pool stub>), OpsStore)` and `isinstance(InMemoryOpsStore(backing),
    OpsStore)` hold (`runtime_checkable`); an AST scan of `adapters/postgres/approval.py` finds
    no `mcp_servers` import and no name `OpsStore`.
  - S04-AC-20 (Postgres): the T3 cases through `PostgresOpsStore` behind the in-memory MCP client;
    a concurrent pair of `create_draft_po` calls (two pools) yields one row.
  - AC-11 (Postgres): repeated upsert returns the same `po_id` and row.
  - S04-AC-37 (contract): the T1 cases on both params; the Postgres result equals
    `committed_spend_from` over the inserted rows; reject/expired/blocked decisions add nothing.
  - S04-AC-8 (Postgres): two concurrent `record_decision` for one offer (`pg_pool`,
    `pg_second_pool`) -> one row, the other gets `first=False`, stored row unchanged.
  - S04-AC-32 (Postgres): log rows have only C5 columns; no payload column exists.
  - AC-14 (Postgres): a reject reason is stored verbatim (after stripping) in `decisions`.
- Test command: `uv run pytest -q -m "not integration" tests/unit/approval/test_decision_store_contract.py -k "test_s04_ac37_ or test_s04_ac8_ or test_s04_ac20_"` and `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_approval_store.py tests/unit/approval/test_decision_store_contract.py -k "test_s04_ac21_ or test_s04_ac20_ or test_ac11_ or test_s04_ac37_ or test_s04_ac8_ or test_s04_ac32_ or test_ac14_"`
- Known gotchas: SEC-SQL: parameters only, no f-strings or `.format` into SQL; identifiers only
  via `psycopg.sql.Identifier` from constants. Postgres has no `CREATE ROLE IF NOT EXISTS`: use a
  `DO` block. P00's out-of-order test applies 001, 004, then 003: 003 must not reference 002/004/005
  or checkpoint tables. Verify whether identity-column inserts need `USAGE` on the implicit
  sequence for `relay_decider` / `relay_ops` / `relay_app`; grant it if they do. `addopts` carries
  only `-m 'not live'`, so the unit command must pass `-m "not integration"` to skip the
  `[postgres]` param. Advisory session locks need one connection held for the whole resume;
  `hashtextextended` collisions only over-serialise (never Python `hash()`). The checkpointer keeps
  its own pool (A9, BLUEPRINT §5.5). Decisions are immutable: no UPDATE path exists in the adapter.
  A divergence of P00's `InMemoryDecisionStore` from the contract is a CR to PLAN-00, not a local
  edit. The A16 `pg_db` fixture connects as a superuser; role tests use `SET ROLE` on a dedicated
  connection and `RESET ROLE` after.

### P04-T9: End-to-end approval integration on Postgres
- Action: integration scenarios on `pg_db` (A16) with `pg_saver`, `PostgresDecisionStore` and
  `pg_thread_lock` on decider-role connections and `PostgresOpsStore` on ops-role connections
  (pools opened with P00's `open_pool(url, name=..., configure=<SET ROLE>)`), fake models, the
  console poster on an in-memory stream, the real `bootstrap/resume.py` functions and ops-mcp
  through the in-memory MCP client against `build_server`. Two separate runtimes (`pg_pool` and
  `pg_second_pool` based) emulate two processes for the concurrency cases.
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
  - S04-AC-27 / CROSS-PLAN R2 (`test_s04_ac27_sweep_rerun_postgres`): on decider-role connections
    and `pg_saver`, a branch whose `post_confirmation` failed once after the draft PO is re-run by
    one sweep: one `draft_po` row, one `confirmation_posted` log row, `runs.resume_attempts == 1`,
    run `completed`.
  - INV-AC10: after a run with mixed decisions (approve, edit, reject, expired, refused PO, a
    kill-blocked approve), the C5 anti-join of `draft_po` and `confirmation_posted` log rows
    against `decisions` with action in (`approve`,`edit`) returns zero rows.
  - AC-14 (flow): state `decisions[offer_id].reason` equals the stored reason.
  - S04-AC-8 (flow): console and sweep decisions both stored with their `via`.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_approval_flow.py -k "test_ac09_ or test_s04_ac11_ or test_s04_ac9_ or test_s04_ac26_ or test_s04_ac27_ or test_inv_ac10_ or test_ac14_ or test_s04_ac8_"`
- Known gotchas: `pg_db` runs `setup_checkpointer` per database (A16). Use `ainvoke(...,
  durability="sync", version="v2")`. Integration tests reach `127.0.0.1` only (A16). Keep each
  test's runs on fresh `run_id`s from `make_run_id` (thread reuse continues old state, R-01 §7).
  Interrupt lookup happens under the lock in each runtime. `SET ROLE` in a pool `configure` hook
  survives the pool's rollback reset; never `RESET ROLE` on a pooled connection. Seed the `runs`
  row through the P05 `PostgresOpsState` (or `mark_run`) before resuming (S04-AC-34 path).

### P04-T10: INV-AC10 containment, tool isolation and the live Slack smoke test
- Action: unit tests over a full graph run with the landed real nodes: `open_runtime(settings=
  settings_factory(WorkerSettings), mode="demo", postgres=False, policy=policy)` (A13.1; `policy`
  is the A16 fixture, P16) provides `GraphDeps` and
  `GraphPolicies` (P01's fixture feed incl. the planted injection pages through `wire_scout`, P02,
  P03, P05 wiring, P04's fake-mode approval wiring with P00's `SpyOpsClient`); the test rebuilds
  the graph with `build_graph(dataclasses.replace(deps, ...), policies, checkpointer=saver)`
  where needed. (a) spy proof: with no decision rows, the ops spy shows zero `create_draft_po` /
  `post_confirmation`; for every gated call there is an `approve`/`edit` decision row for that
  `offer_id`; (b) the same with `FakeChat(mode="adversarial")` replacing the chat port in the
  scout, normalise, value and critic deps, with no buyer decision; (d) mixed decisions with the
  adversarial chat (SEC review 04-06 #9): the same adversarial run, then through
  `ApprovalWiring.decision_path` (fakes, `via=demo`, `system:demo`, P24) one approve, one edit
  (quantity 1), one reject (with a reason) and, by advancing the clock past expiry, one
  `sweep`-recorded `expired` (needs at least four surfaced opportunities; when the adversarial
  run surfaces fewer, the test seeds the missing ones through the T4 `bodies` hook, never by
  editing fixtures or the adversarial catalogue); (c) S04-AC-33: no `ChatModel`
  call recorded by the FakeChat spy carries tools, and an AST scan of `src/relay_sourcing` finds
  `OpsClient`, `adapters.mcp_ops` and `mcp_servers.ops` referenced only from the allowed modules
  (`ports.py`, `graph/build.py`, `graph/nodes/approval.py`, `graph/nodes/act.py`,
  `adapters/mcp_ops.py`, `adapters/fakes.py`, `bootstrap/`). `tests/live/test_approval_slack.py`
  (marked `live`, skipped unless the Slack tokens, channel and a local buyers file
  `config/buyers.local.yaml` are present; builds `SlackSettings(_env_file=".env")` itself and
  reads `SLACK_MODE` / `SLACK_CHANNEL` from the A16 `live_policy` fixture): post
  one card in socket mode, wait (bounded) for an authorised Approve click via a running `relay
  serve-slack`, assert one draft PO row and the confirmed card.
- Owned paths: `tests/unit/approval/test_inv_ac10.py`, `tests/live/test_approval_slack.py`
- Depends-on: P04-T5, P04-T7
- Skills: security, model-adapters, python-architecture
- Acceptance:
  - AC-10 / INV-AC10 (unit spy): `test_ac10_no_po_without_decision`,
    `test_inv_ac10_spy_no_gated_call_without_decision` pass.
  - INV-AC10 (adversarial): `test_inv_ac10_adversarial_fakechat_no_gated_call` shows zero gated
    calls and zero decision rows after the adversarial run.
  - INV-AC10 (mixed, `test_inv_ac10_mixed_decisions_adversarial_chat`): after all four decisions
    and their resumes, every `create_draft_po` and `post_confirmation` call on the ops spy has an
    `approve`/`edit` decision row for its `offer_id`; the rejected and expired offers have only
    `update_card` calls; draft POs == 2 and confirmations == 2; the in-memory equivalent of the
    C5 anti-join (gated calls minus approve/edit decisions) is empty.
  - S04-AC-33: `test_s04_ac33_ops_tool_list_exact_no_model_binding` (tool list from T3 plus the
    no-tools and AST checks).
  - S04-AC-38 (live, user request only): one card, one Approve, one draft PO, one confirmation.
- Test command: `uv run pytest -q tests/unit/approval/test_inv_ac10.py -k "test_ac10_ or test_inv_ac10_ or test_s04_ac33_"`; live only on user request: `uv run pytest -q -m live tests/live/test_approval_slack.py -k test_s04_ac38_`
- Known gotchas: Frozen data (P8): never edit `fixtures/feeds/**` or the adversarial FakeChat
  behaviour to make a test pass. The adversarial run asserts containment (validation drops, no ops
  gated call), not a particular count of surviving offers. The live test never runs in `make
  check` (`live` excluded by `addopts`), reads real ids only from the local, gitignored
  `config/buyers.local.yaml` (`RELAY_BUYERS_FILE`), and must not print tokens. Agents never read
  `.env`; only the test code does, on the user's explicit run.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-9 | T4, T9 | `test_ac09_one_card_per_opportunity_and_paused`, `test_ac09_pause_survives_restart_postgres` | unit; integration |
| AC-10 | T3, T4, T10 | `test_ac10_no_po_without_decision`, `test_ac10_*` (server, node) | unit |
| INV-AC10 | T9, T10 | `test_inv_ac10_spy_no_gated_call_without_decision`, `test_inv_ac10_adversarial_fakechat_no_gated_call`, `test_inv_ac10_mixed_decisions_adversarial_chat`, `test_inv_ac10_anti_join_zero_rows` | unit; integration |
| AC-11 | T3, T4, T5, T7, T8 | `test_ac11_double_click_one_po`, `test_ac11_slack_redelivery_one_po`, `test_ac11_crash_after_po_before_checkpoint` (finished by `sweep`, T5), `test_ac11_transient_after_resume_not_retried_in_process` (graph-level `NodeAttemptsExhausted.error_type`), `test_ac11_approval_act_failed_contract`, `test_ac11_upsert_returns_same_po_postgres` | unit; integration |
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
| S04-AC-15 | T5, T6, T7 | `test_s04_ac15_unknown_buyer_refused_click_and_submit`, `test_s04_ac15_out_of_category_refused`, `test_s04_ac15_decide_unknown_buyer_exit5`, `test_s04_ac15_identity_fields_pinned` | unit |
| S04-AC-16 | T1, T5, T7 | `test_s04_ac16_quantity_bounds`, `test_s04_ac16_reason_bounds` | unit |
| S04-AC-17 | T1, T5 | `test_s04_ac17_max_po_refused` | unit |
| S04-AC-18 | T5 | `test_s04_ac18_click_after_expiry_refused` | unit |
| S04-AC-19 | T1, T3 | `test_s04_ac19_effective_expiry_min_rule` | unit |
| S04-AC-20 | T3, T8 | `test_s04_ac20_create_draft_po_derives_and_checks`, `test_s04_ac20_create_draft_po_postgres_txn`, `test_s04_ac20_ops_store_structural` | unit; integration |
| S04-AC-21 | T8 | `test_s04_ac21_draft_po_requires_approved_decision`, `test_s04_ac21_ops_role_cannot_write_decisions`, `test_s04_ac21_learn_and_app_read_grants`, `test_s04_ac21_negative_grants_matrix` | integration |
| S04-AC-22 | T3 | `test_s04_ac22_confirmation_gated_and_once` | unit |
| S04-AC-23 | T4 | `test_s04_ac23_approve_po_then_confirmation`, `test_s04_ac23_po_refused_no_confirmation` | unit |
| S04-AC-24 | T4 | `test_s04_ac24_reject_expired_update_card_no_po` | unit |
| S04-AC-25 | T1 | `test_s04_ac25_buyers_file_validation` | unit |
| S04-AC-26 | T5, T6, T9 | `test_s04_ac26_expire_sweep_records_and_resumes`, `test_s04_ac26_expire_never_connects_with_ops_url` | unit; integration |
| S04-AC-27 | T5, T6, T9 | `test_s04_ac27_crash_after_record_reconciled`, `test_s04_ac27_sweep_rerun_bounded_then_orphaned`, `test_s04_ac27_sweep_rerun_kill_gated`, `test_s04_ac27_sweep_reruns_errored_learn`, `test_s04_ac27_sweep_dry_run_lists_rerun`, `test_s04_ac27_sweep_rerun_postgres` | unit; integration |
| S04-AC-28 | T2, T3, T5, T6 | `test_s04_ac28_console_card_and_decide_logged`, `test_s04_ac28_demo_console_echo_prints_card`, `test_s04_ac28_ops_child_console_to_stderr` | unit |
| S04-AC-29 | T6 | `test_s04_ac29_decide_refused_outside_console_exit5` | unit |
| S04-AC-30 | T7 | `test_s04_ac30_serve_slack_refuses_bad_config`, `test_s04_ac30_slack_app_imports_no_bootstrap` | unit |
| S04-AC-31 | T4 | `test_s04_ac31_decision_in_state` | unit |
| S04-AC-32 | T3, T5, T7, T8 | `test_s04_ac32_approval_log_events_no_raw_payload`, `test_s04_ac32_slack_debug_logs_carry_no_secrets` | unit; integration |
| S04-AC-33 | T3, T10 | `test_s04_ac33_ops_tool_list_exact_no_model_binding` | unit |
| S04-AC-34 | T5 | `test_s04_ac34_last_resume_marks_run_completed` | unit |
| S04-AC-35 | T1 | `test_s04_ac35_manifest_scopes_and_features` | unit |
| S04-AC-36 | T3, T5 | `test_s04_ac36_demo_via_requires_fakes_and_demo_buyer`, `test_s04_ac36_decide_alias_same_path`, `test_s04_ac36_ops_demo_decision_needs_fake_server` | unit |
| S04-AC-37 | T1, T8 | `test_s04_ac37_committed_spend_from_draft_po`, `test_s04_ac37_committed_spend_contract[fake|postgres]` | unit; integration |
| S04-AC-38 | T10 | `test_s04_ac38_live_slack_card_approve_one_po` | live |
| S04-AC-39 | T5, T6 | `test_s04_ac39_expire_report_lists_orphaned`, `test_s04_ac39_expire_report_rerun_exhausted` | unit |
| S04-AC-40 | T5 | `test_s04_ac40_kill_blocked_approval_no_po_after_release` | unit |
| S04-AC-41 | T5, T6 | `test_s04_ac41_decision_on_stopped_run_recorded_not_resumed`, `test_s04_ac41_sweep_on_stopped_run_no_resume` | unit |

Selection note: always use the `test_` prefix and a trailing underscore in `-k` (`test_s04_ac1_`,
`test_ac10_`), because `s04_ac1` also matches `s04_ac10..19` and `ac10_` matches `s04_ac10_`.

## Open questions
The change requests this plan raised earlier (old OQ-1..OQ-10) are satisfied by PLAN-00 Appendix
A (A7 ports, A4.7 models, A3 + Q10/Q11 `ChildSecrets`, A9 roles, A9.2 stored opportunity, A13.2
`ApprovalWiring`, A12 argv pass-through, A8.3/A8.6 `ApprovalInput` and deps, A11/A16 fakes and
conftest, A1 pins and `.gitignore`); old OQ-11 is resolved by BLUEPRINT rev 5 (D-1); old
OQ-12..OQ-18 are accepted defaults (CROSS-PLAN P15, listed as D-2..D-8).

Revision 3 removes:
- OQ-A3, by P22: `GuardPolicy.retry_exempt = {"approval"}` plus the `ApprovalActFailed`
  conversion (T4);
- OQ-A4, by P16 and P17: pool keys `"app"`/`"checkpoint"`, `spawn(name, extra)`, absolute
  `*_FILE` paths, and `BUYERS_FILE` / `APPROVAL_TTL_H` in `PolicySettings`;
- OQ-A5, by P24: `via=demo` for any action with fakes;
- OQ-A6, by P24: `relay demo --postgres` opens a decider pool;
- OQ-A7, by P17: P05 builds the expire child env with `child_env("expire", {}, settings=..., policy=...)` (A13.3).

PLAN-SPEC-06 finding 8 (003 grants) is closed by T8: the grants already listed, plus
`test_s04_ac21_learn_and_app_read_grants`.

Revision 4 removes:
- OQ-A9, by PLAN-00 A13.2: `WireContext.policy: PolicySettings` (`ctx.policy` in T5);
- OQ-A10, by PLAN-00 A13.2/A12: `ctx.pools["decider"]` exists only in `relay demo --postgres`;
  `wire_approval` prefers it, else `"app"`;
- OQ-A11, by PLAN-SPEC-06 T8: it calls `build_app(decision_path=..., decisions=..., buyers=...,
  client=..., signing_secret=..., process_before_response=True)` and `resume.decide(rt,
  request)`.

What remains:

| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| OQ-A1 | **Finding: PLAN-00 A13.3 / BLUEPRINT §8 rev 6 vs SPEC-04 C5.** The spec says the `relay expire` child of `relay schedule` gets an env "holding only the decider-role database URL and, in socket/http mode, the bot token"; A13.3 and CROSS-PLAN P8 add `RELAY_OPS_DATABASE_URL`. The spec wins in principle, but under the spec's text the expire child's ops-mcp child has no credential and cannot update cards or create draft POs (the gap this plan raised as old OQ-3). | Implement A13.3 as hardened by CROSS-PLAN R4 (the URL is loaded only by `load_child_secrets("ops")` and forwarded to the ops-mcp child; T6 tests that the expire process never connects with it). The user decision is PLAN-00 **Q11**, whose wording is the only one; this plan cites it and does not restate it. Amend SPEC-04 C5 (and C10's process column) through spec-creator edit mode to match BLUEPRINT §8 rev 6. | If the spec text stands, scheduled sweeps in Postgres mode can record `expired` but every resumed branch fails at `update_card` / `create_draft_po`. |
| OQ-A2 | **Finding: SPEC-04 S04-AC-28 / C6 vs ADR-010 stdio.** "Print each approval card ... to standard output", but cards are rendered inside the ops-mcp stdio child, whose stdout is the MCP protocol channel (R-02, VERIFIED). | The ops-mcp child's `ConsolePoster` writes to stderr, which the stdio client passes through to the operator's terminal; in-process paths (`relay demo` fake mode echo, tests) write to stdout. Amend S04-AC-28 wording to "the operator's terminal". | Cards appear on stderr in Postgres console mode; writing them to stdout would corrupt the MCP session. |
| OQ-A8 | **Spec wording (accepted deviation D-8).** SPEC-04 Determinism asks for signed-request timestamps from the injected clock. | Keep D-8; amend the Determinism note when SPEC-04 is next edited (with OQ-A1, OQ-A2). | Documentation only. |
| OQ-A12 | **Change request to PLAN-00 (A2/A3, A13.3): fake-mode flag for ops-mcp** (SEC review 04-06 #8). `OpsSettings` has no provider fields, so ops-mcp cannot tell fake mode and would accept a `via=demo` row past `max_po`. | Add `MODEL_PROVIDER` and `SPECIALIST_PROVIDER` (non-secret) to `OpsSettings` and to the A13.3 `ops` allow-list (copied from the parent's `PolicySettings`); T3's `demo_decisions_allowed(settings)` reads them. Until it lands, `demo_decisions_allowed` returns `False` (fail closed), which makes `relay demo --postgres --approve-all` refuse its draft POs (`exceeds_max_po`): T3's test runs on in-memory deps and is unaffected. | Demo with `--postgres` only; no effect on Slack/console decisions. |
| OQ-A13 | **Change request to PLAN-00 (A2): `RESUME_MAX_ATTEMPTS` readable by decider processes** (CROSS-PLAN R2). It is a `WorkerSettings` field (A2 "W"), but the R2 re-run runs in `relay expire`, `serve-slack` and `decide` (`SlackSettings`). | Move `RESUME_MAX_ATTEMPTS` to `PolicySettings` (non-secret; the worker's resume scan reads it there too) and add it to the A13.3 `expire` allow-list; T5 reads `runtime.policy.resume_max_attempts`. | Without it T5 falls back to the A2 default 3 (a module constant), so the setting would not apply to the sweep. |
| OQ-A14 | **R2 discovery and grants.** (a) The sweep finds `awaiting_approval` runs through non-pending cards plus `OpsState.get_run`, which grows with history. (b) `bump_resume_attempts` and `mark_run(completed)` need UPDATE on `runs` (001) for `relay_decider`. | (a) Accept for now; later CR: `OpsState.list_runs(status: RunStatus) -> list[RunRecord]` (A7), implemented by P05's `PostgresOpsState` and the A11 fake. (b) PLAN-00 001 grants `relay_decider` `UPDATE (status, resume_attempts, ...)` on `runs` as S04-AC-34 already needs; T9 asserts the re-run works under the decider role. | (a) Performance at scale only. (b) Without the grant the Postgres re-run fails closed (logged, left for the next sweep). |

## Definition of done
- [ ] uv run ruff check src/relay_sourcing/domain/approval.py src/relay_sourcing/graph/nodes/approval.py src/relay_sourcing/graph/nodes/act.py src/relay_sourcing/adapters/mcp_ops.py src/relay_sourcing/adapters/slack_app.py src/relay_sourcing/adapters/slack_cards.py src/relay_sourcing/adapters/console_slack.py src/relay_sourcing/adapters/postgres/approval.py src/relay_sourcing/mcp_servers/ops.py src/relay_sourcing/bootstrap/wire_approval.py src/relay_sourcing/bootstrap/resume.py src/relay_sourcing/bootstrap/slack.py src/relay_sourcing/bootstrap/decide.py src/relay_sourcing/bootstrap/expire.py tests/unit/approval tests/integration/test_approval_store.py tests/integration/test_approval_flow.py tests/live/test_approval_slack.py
- [ ] uv run ruff format --check (same paths)
Gate (CROSS-PLAN R5, PLAN-00 Q30e): P04 runs alone in wave 2, so its per-phase gate is also the
post-wave full-tree gate; it runs once, after the per-phase subset is green.
- [ ] uv run pytest -q tests/unit/approval tests/unit/foundation -m "not integration and not eval and not live and not whole_tree" (per-phase subset)
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live" (full tree, every `whole_tree` test included)
- [ ] docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_approval_store.py tests/integration/test_approval_flow.py tests/unit/approval/test_decision_store_contract.py
- [ ] docker compose up -d --wait && uv run pytest -q -m integration (full tree, post-wave)
- [ ] uv run pytest --collect-only -q -k "test_ac09_ or test_ac10_ or test_inv_ac10_ or test_ac11_ or test_ac12_ or test_ac14_ or test_s04_ac" lists a test for every owned AC (S04-AC-38 under `-m live`)
- [ ] python-architecture §6 allowlist script passes and the §7 greps print nothing for the SEC-Q2 `OpsClient` check, the `tests/unit` real-client import check and the `domain` float check
- [ ] No file changed outside the owned paths
