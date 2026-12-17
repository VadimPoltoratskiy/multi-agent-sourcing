# SPEC-04: Human approval, single resume path and draft purchase orders
Status: draft
Area: approval
Phases: P04 (wave 2; depends on P00, P03)
Owns: AC-9, AC-10, AC-11, AC-12, AC-14, S04-AC-1..S04-AC-34   Depends on: SPEC-03 (AC-7, AC-8: the `Opportunity` with margin, risk and critic), SPEC-02 (AC-6: `Valuation` with comparables and `stacker_version`), SPEC-01 (AC-5: `offer_id` de-duplication), SPEC-05 (AC-13: guard, kill switch, cost budget, resuming unfinished runs), SPEC-06 (learn join, INV-AC10 e2e after the injection fixtures), PLAN-00 (shared contracts BLUEPRINT §4.1, ports §4, graph §5, settings §7), ADR-002, ADR-003, ADR-005, ADR-006, ADR-010, ADR-011, ADR-013, ADR-014

## Context

This area is graph node 9 (Human approval) and node 10 (Act) of DESIGN §3.1, the approval
sequence of DESIGN §3.3 and phase 4 of DESIGN §5 ("Real Slack app, `interrupt()`, `ops-mcp`,
idempotent draft PO"). It is the only place in Relay where a side effect happens, so it carries
the safety argument of the whole system: no purchase order and no outbound message exist
without a recorded buyer approval (P2, ADR-006, INV-AC10).

BLUEPRINT pins the HOW that this spec must respect:
- §5 graph: after `rank`, one approval branch per opportunity (fan-out); each branch posts its
  card (idempotent), pauses on an interrupt, reads the **stored** decision after resume and, on
  approve/edit, creates the draft PO and the confirmation inside the branch; on reject/expired it
  updates the card. `learn` joins once after all branches (§5.1, ADR-014).
- §5.4: one resume path shared by `relay serve-slack`, `relay decide` and `relay expire`;
  first decision wins; only the winner resumes; per-thread lock; resume by interrupt id;
  `create_draft_po` derives quantity and enforces `max_po` in one transaction; expiry is
  min(`expires_at`, card time + `APPROVAL_TTL_H`) and is recorded with a reserved system buyer.
- §3 SEC-SL, SEC-Q2, INV-AC10, IDEM-01; §8 process roles (`serve-slack`, `decide`, `expire` use
  the decider role; ops-mcp uses the ops role, which cannot write decisions).
- ADR-011: Socket Mode locally, HTTP with signature verification as the deploy option, console
  mode by default.

The user chose a **real Slack app** behind a flag (`RELAY_SLACK_MODE=socket|http`); every
automated test stays hermetic (console mode, fakes, signed synthetic requests).

### Principles bound here

| P | How this spec proves it |
|---|---|
| P1 fixed graph | The approval branch's outcome is chosen from the stored decision's `action` (validated enum), never from model output or Slack payload text (S04-AC-3, S04-AC-4). |
| P2 approval before action | AC-10, S04-AC-20, S04-AC-21, S04-AC-22; INV-AC10 proved by spy (unit) and anti-join (integration). |
| P3 quarantine | Card text derived from feeds and models is escaped and never unfurled (S04-AC-6, S04-AC-7); Slack payload fields other than the verified user id are untrusted (S04-AC-5). |
| P4 idempotency by `offer_id` | One card, one decision, one draft PO, one confirmation per `offer_id` under re-runs, double clicks, retries and crashes (AC-11, S04-AC-1, S04-AC-8, S04-AC-9, S04-AC-20, S04-AC-22). |
| P5 bounded | The approval node makes no model call; deadline-exempt, kill switch and cost budget still apply (SPEC-05, BLUEPRINT §5.3). |
| P6 evidence | Card content contract (S04-AC-5 content list, Contracts §C6). |
| P7 decisions become data | AC-14, S04-AC-31 (every decision, incl. expired, reaches state and the decisions table). |
| P8 no invented metrics | None claimed here; this spec measures nothing. |

### Determinism

Every unit criterion runs with the injected clock (`RELAY_NOW`), the in-memory checkpointer, the in-memory
`DecisionStore` and the spy `OpsClient` fakes, console Slack mode and the in-memory MCP client
against the ops server. Card ids, draft PO ids and console message references are derived from
`offer_id` (sha256-based), never random. Signed HTTP test requests use a fixed signing secret and
timestamps derived from the injected clock.

## Goals / Non-goals

**Goals**
- G-A1. Post one evidence-rich approval card per surfaced opportunity and pause its branch
  durably (AC-9, P6).
- G-A2. Let an authorised buyer approve, reject with a reason, or edit the quantity, in Slack or
  (console mode) with `relay decide`; record the first decision only (AC-14, SEC-SL).
- G-A3. Resume exactly the decided branch through one resume path; on approve/edit create
  exactly one draft PO and one confirmation (AC-11).
- G-A4. Expire undecided opportunities and reconcile decided-but-unresumed ones (AC-12).
- G-A5. Make the "no action without approval" invariant structural and testable (AC-10,
  INV-AC10).

**Non-goals**
- Sending anything to a supplier, placing an order, or negotiating (DESIGN §2.2 non-goals,
  ADR-006). The buyer places the order.
- Pushing draft POs to an ERP (default; see C-9).
- Bidding in live auctions (DESIGN §2.2).
- Valuation, margin, risk, critic and ranking (SPEC-02, SPEC-03); the approval area only
  displays them.
- Scheduling, breakers, the kill switch and budgets (SPEC-05); resuming unfinished runs with no
  pending decision is `relay schedule` (BLUEPRINT §5.5, P05).
- The learn join, realised prices and evaluation sets (SPEC-06).
- Slack Marketplace distribution, slash commands, Events API subscriptions (R-04 §5: the flow
  uses interactivity only).

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| `Opportunity.offer` text fields (`title`, `description`, `url`, `source`) | scout output (feeds) via SPEC-01 | untrusted | Already validated as `Offer`; on the card: capped, mrkdwn-escaped, link label fixed, unfurl off (S04-AC-6, S04-AC-7). |
| `Opportunity.offer` numbers (`price`, `quantity`, `shipping`, `expires_at`, `condition`) | scout output, validated (BLUEPRINT §7 Bounds) | untrusted | Used for display, quantity bounds, PO value and expiry only after `Offer` validation; the draft PO reads the **stored** offer row, not the card or payload. |
| `Valuation.specialist`, `Valuation.rag` | model outputs (SPEC-02) | untrusted | Shown as numbers only; already bounded by SEC-Q3 (`EST_MAX_RATIO`). |
| `Valuation.classical`, `blended`, `spread`, `stacker_version`, `comparables` | Relay sold history and own models (SPEC-02) | trusted-private | Shown on the card only (sent to Slack, an internal channel); comparable titles escaped like any text. Never sent to the scout. |
| `MarginBreakdown`, `RiskReport` | deterministic code over fee/risk config (SPEC-03) | trusted-private | Shown on the card. |
| `CriticVerdict` flags and evidence quotes | model output (SPEC-03) | untrusted | Closed-enum flags; quotes are verbatim substrings (SEC-Q3); escaped and capped on the card. |
| Stored opportunity category | normalise output validated against `categories.yaml`, stored (SPEC-01/PLAN-00) | trusted-private | The only category used for permission checks (SEC-SL). |
| `buyers.yaml` (buyer id, Slack `team_id` + `user_id`, categories, `max_po`) | operator config (`RELAY_BUYERS_FILE`) | trusted | Validated at load (S04-AC-25); the only source of buyer identity and permissions. |
| `categories.yaml` | operator config (P00) | trusted | Validates buyer categories. |
| Settings `RELAY_APPROVAL_TTL_H`, `RELAY_SLACK_*` | environment / settings class per process | trusted | Secrets as SecretStr, only in the serve-slack and ops-mcp processes (BLUEPRINT §8). |
| Verified Slack `(team_id, user_id)` of the actor | Slack, after Socket Mode authentication or HTTP signature check | trusted | Mapped to a buyer through `buyers.yaml`; nothing else identifies the buyer. |
| Other Slack payload fields: button `value`, modal `private_metadata`, modal input values, `channel`, `message_ts`, `trigger_id`, `response_url`, retry headers | Slack client / network | untrusted | `value` and metadata carry only `offer_id`, re-checked against stored rows; inputs validated (S04-AC-15..S04-AC-17); raw payload never logged. |
| Unverified HTTP request (signature, timestamp headers, body) | network | untrusted | Rejected unless the signature and 5-minute window verify (S04-AC-13). |
| `relay decide` arguments (`--buyer`, `--offer`, `--action`, `--quantity`, `--reason`) and the OS user | local operator terminal | untrusted | Console mode only; buyer must exist in `buyers.yaml`; same validation and decision path; logged with `via=console` and the OS user (S04-AC-28). |
| Resume value delivered to the approval branch | the resume path | untrusted | Used only to match the branch's own `offer_id`; the action comes from the stored decision (S04-AC-3, S04-AC-4). |
| Stored decisions, approval cards, draft POs, approval log | Postgres (decider and ops roles) | trusted-private | Source of truth for resume, PO derivation and INV-AC10. |
| ops-mcp tool arguments as received by the server | approval node via the ops client | untrusted | Validated inside each tool handler; `create_draft_po` takes only `offer_id` and loads everything else itself. |
| Slack Web API responses (`channel`, `ts`, error codes) | Slack | untrusted | Shape-validated before being stored as the card reference. |
| Injected clock | bootstrap (`RELAY_NOW` in tests) | trusted | Expiry, `decided_at`, card time. |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| AC-9 | When opportunities are surfaced, the system shall pause the run with a durable checkpoint and post one approval card per opportunity. |
| AC-10 | If no approval record exists for an offer, then the system shall not create a purchase order or any outbound message for it. |
| AC-11 | When a buyer approves an opportunity, the system shall create exactly one draft purchase order for its `offer_id`, including after retries. |
| AC-12 | When an offer expires before a decision, the system shall close its paused run and record it as expired. |
| AC-14 | When a buyer rejects an opportunity, the system shall store the reason with the offer for evaluation. |
| S04-AC-1 | When an approval branch executes again for an `offer_id` whose card is already recorded (sibling resume, node retry, crash recovery), the system shall reuse the recorded card reference and shall not post another card. |
| S04-AC-2 | The system shall pause each approval branch with an interrupt whose payload contains only its `offer_id`, and shall post the card before that interrupt. |
| S04-AC-3 | When an approval branch resumes, the system shall take the action, quantity and reason from the stored decision for its own `offer_id` and not from the resume value. |
| S04-AC-4 | If an approval branch resumes and no stored decision exists for its `offer_id`, or the resume value names a different `offer_id`, then the system shall create no draft PO, post no confirmation, and log the anomaly with the `offer_id`. |
| S04-AC-5 | The system shall render every approval card with the content listed in Contracts §C6: offer title, source, condition, category, unit price, quantity and total cost; specialist, RAG, classical and blended estimates, spread and `stacker_version`; the full margin breakdown; up to 5 comparables each with sold price and sale date; every critic flag with its evidence quote; the effective expiry; and the buttons Approve, Edit quantity and Reject whose values carry only the `offer_id`. |
| S04-AC-6 | The system shall escape `&`, `<` and `>` in every card and message text derived from feeds, models, comparables or buyer input, so that mentions, channel pings and links inside that text render as literal text. |
| S04-AC-7 | The system shall post and update every Slack message with link and media unfurling disabled. |
| S04-AC-8 | The system shall record every decision, from Slack, from `relay decide` or from expiry, through one decision path that keeps only the first decision per `offer_id` and reports every later attempt as already decided without changing the stored decision. |
| S04-AC-9 | If a decision attempt is not the first for its `offer_id` (double click, Slack redelivery, click racing the sweeper, repeated `relay decide`), then the system shall not resume the run. |
| S04-AC-10 | When a decision is the first for its `offer_id`, the system shall resume that offer's run, using the thread recorded with its card, by the id of the pending interrupt whose payload holds that `offer_id`, while holding a lock for that thread. |
| S04-AC-11 | If two decisions for different offers of the same run are recorded concurrently, then the system shall serialise their resumes so that each branch resumes exactly once and each approve/edit yields exactly one draft PO. |
| S04-AC-12 | If no interrupt is pending for a recorded decision's `offer_id` at resume time, then the system shall treat the resume as a no-op, log it, and report success to the caller. |
| S04-AC-13 | Where `RELAY_SLACK_MODE` is `http`, the system shall reject with HTTP 401, and record nothing for, any request whose signature does not verify against the signing secret or whose timestamp differs from the current time by more than 5 minutes. |
| S04-AC-14 | When a Slack interaction arrives, the system shall acknowledge it before any database or graph work, and for Edit quantity or Reject shall open the input modal immediately after the acknowledgement and the permission check. |
| S04-AC-15 | If the acting identity (verified Slack `(team_id, user_id)` or the `relay decide` buyer) is not in `buyers.yaml`, or the stored category of the opportunity is not among that buyer's categories, then the system shall refuse on the button click and again on the modal submit, record no decision, not resume the run, show the refusal to the actor (ephemeral in Slack, exit code 4 in the console) and log it. |
| S04-AC-16 | If an edit quantity is not an integer from 1 to the stored offer quantity, or a reject reason is empty or longer than 500 characters after trimming and removing control characters, then the system shall refuse the decision with a field-level message and record nothing. |
| S04-AC-17 | If the PO value of a decision (quantity times the stored unit price, with approve using the offer quantity and edit the edited quantity) exceeds the buyer's `max_po`, then the system shall refuse the decision and record nothing. |
| S04-AC-18 | If a buyer's decision arrives at or after the opportunity's effective expiry, then the system shall refuse it as expired and record nothing for that buyer. |
| S04-AC-19 | When a card is recorded, the system shall store its effective expiry as the earlier of the offer's `expires_at` and the card time plus `RELAY_APPROVAL_TTL_H` hours (card time plus TTL when `expires_at` is absent). |
| S04-AC-20 | When `create_draft_po` is called for an `offer_id`, the ops server shall, in one transaction, load the stored decision, refuse unless its action is `approve` or `edit`, derive the quantity (approve: stored offer quantity; edit: decision quantity), refuse if that quantity exceeds the stored offer quantity or the PO value exceeds the deciding buyer's `max_po`, and upsert the draft PO keyed by `offer_id`, returning the same draft PO on every repeat. |
| S04-AC-21 | If any process inserts a draft PO for an `offer_id` without a decision whose action is `approve` or `edit`, or the ops database role writes to the decisions table, then the database shall reject the write. |
| S04-AC-22 | When `post_confirmation` is called for an `offer_id`, the ops server shall refuse unless an `approve` or `edit` decision and a draft PO exist for it, and shall post at most one confirmation per `offer_id`. |
| S04-AC-23 | When an approval branch resumes with an `approve` or `edit` decision, the system shall call `create_draft_po` and then `post_confirmation` for that `offer_id`; if `create_draft_po` refuses, then it shall post no confirmation and update the card to status `po_refused` with the refusal code. |
| S04-AC-24 | When an approval branch resumes with a `reject` or `expired` decision, the system shall update the card to its final state without buttons, showing the action, the deciding buyer (or system) and the reason or expiry time, and shall create no draft PO. |
| S04-AC-25 | If `buyers.yaml` contains a duplicate buyer id, a duplicate `(team_id, user_id)`, a category not in `categories.yaml`, a non-positive or missing `max_po`, or the reserved system buyer id, then every process that loads it shall refuse to start and name the offending entry. |
| S04-AC-26 | When `relay expire` runs, the system shall record `expired` with the reserved system buyer id through the decision path for every card whose effective expiry has passed and that has no decision, and shall resume each such branch. |
| S04-AC-27 | When `relay expire` runs, the system shall resume, through the resume path, every branch whose decision is recorded but whose interrupt is still pending (decided-but-unresumed, e.g. a crash between recording and resuming). |
| S04-AC-28 | Where `RELAY_SLACK_MODE` is `console`, the system shall print each approval card with the same content as the Slack card to standard output, and `relay decide` shall record decisions through the same decision path, logged with `via=console` and the OS user. |
| S04-AC-29 | If `relay decide` runs while `RELAY_SLACK_MODE` is not `console`, then it shall refuse with exit code 4 and record nothing. |
| S04-AC-30 | If `relay serve-slack` starts in `console` mode, without the tokens its mode needs (socket: bot and app token; http: bot token and signing secret), or with `SLACK_API_URL` set in its environment, then it shall exit non-zero before connecting, naming the missing or forbidden setting and never printing a secret value. |
| S04-AC-31 | When an approval branch finishes, the system shall add its stored `Decision` to the run state's `decisions` keyed by `offer_id`. |
| S04-AC-32 | The system shall append an approval-log entry (time, `offer_id`, event, actor, `via`, reason code) for every card post, card update, draft PO creation or refusal, confirmation, recorded decision, duplicate decision, refused decision and resume, and shall never store the raw Slack payload, `trigger_id` or `response_url`. |
| S04-AC-33 | The ops server shall expose exactly the tools `post_approval_card`, `update_card`, `create_draft_po` and `post_confirmation`, and no model call in the system shall carry any of them. |
| S04-AC-34 | When a resume through the resume path leaves its run with no pending interrupt, no next node and no stop reason, the system shall mark that run `completed` in the run records (SPEC-05 run status). |

## Diagrams

### Approval branch and the single resume path

```mermaid
sequenceDiagram
  autonumber
  participant G as Approval branch (graph code)
  participant OM as ops-mcp
  participant S as Slack / console
  participant B as Buyer
  participant RP as Resume path (serve-slack / decide / expire)
  participant DB as Postgres (decisions, cards, log)
  G->>OM: post_approval_card(opportunity)
  OM->>DB: card row for offer_id exists?
  alt no card yet
    OM->>S: post card (unfurl off)
    OM->>DB: record card ref, thread, effective expiry
  else card recorded
    OM-->>G: existing card ref (no post)
  end
  G->>G: interrupt({offer_id}) + durable checkpoint
  B->>S: Approve / Edit quantity / Reject
  S->>RP: interaction (verified identity)
  RP-->>S: ack (< 3 s), modal if edit/reject
  RP->>RP: buyer from buyers.yaml, category, bounds, expiry
  RP->>DB: record decision (first wins)
  alt first decision
    RP->>DB: lock thread
    RP->>G: resume {interrupt_id: offer_id}
    G->>DB: read stored decision (ignore resume value)
    alt approve / edit
      G->>OM: create_draft_po(offer_id)
      OM->>DB: one txn: decision approve/edit, derive qty, max_po, upsert by offer_id
      G->>OM: post_confirmation(offer_id)
    else reject / expired
      G->>OM: update_card(offer_id, rejected|expired)
    end
    RP->>DB: unlock thread
  else duplicate
    RP-->>B: already decided (no resume)
  end
```

### Card lifecycle per offer_id

```mermaid
stateDiagram-v2
  [*] --> Pending : card posted, branch paused
  Pending --> Pending : refused click (unknown buyer, category, bounds, expired)
  Pending --> Decided : first decision recorded (approve / edit / reject)
  Pending --> Decided : relay expire records expired (system buyer)
  Decided --> Decided : duplicate decision (no resume)
  Decided --> Resumed : resume by interrupt id (or reconcile by relay expire)
  Resumed --> PoCreated : approve / edit, create_draft_po ok
  PoCreated --> Confirmed : post_confirmation
  Resumed --> PoRefused : create_draft_po refuses
  Resumed --> Closed : reject / expired, card updated
  Confirmed --> [*]
  PoRefused --> [*]
  Closed --> [*]
```

### Decision path checks (order matters: fail closed at the first failure)

```mermaid
flowchart TD
  IN([interaction / relay decide / relay expire]) --> V{request verified?<br/>HTTP signature + 5 min, or Socket Mode,<br/>or console mode for decide}
  V -- no --> R401[reject, record nothing]
  V -- yes --> ID{actor in buyers.yaml?<br/>or system buyer for expire}
  ID -- no --> REF[refuse + log]
  ID -- yes --> CARD{pending card for offer_id?}
  CARD -- no --> REF
  CARD -- yes --> CAT{stored category in<br/>buyer categories?}
  CAT -- no --> REF
  CAT -- yes --> EXP{before effective expiry?<br/>expire: after it}
  EXP -- no --> REF
  EXP -- yes --> BND{quantity 1..offer qty,<br/>reason 1..500, value <= max_po}
  BND -- no --> REF
  BND -- yes --> REC{first decision<br/>for offer_id?}
  REC -- no --> DUP[already decided, no resume]
  REC -- yes --> LOCK[lock thread, resume by interrupt id]
```

## Contracts

All shapes below are boundary data. Field sets of shared models are fixed by PLAN-00
(BLUEPRINT §4.1); this spec states what the approval area requires of them. Money values are
decimal strings with 2 places; times are UTC ISO-8601.

### C1. Approval branch input (`Opportunity`, from rank via fan-out)

Required by this area: `offer` (all `Offer` fields of DESIGN §2.4), `valuation` (`specialist`,
`rag`, `classical`, `blended`, `spread`, `comparables` with `title`, `condition`, `sold_price`,
`sold_at` per SPEC-02, `stacker_version`), `margin` (per unit: resale, price, shipping, fees,
refurbishment, returns reserve, expected margin; plus `expected_margin_total` and
`landed_cost_total` as proposed by SPEC-03), `risk`, `critic` (`status`, flags with `quote`),
`run_id`, and the **stored category** from the closed enum (C-1: DESIGN §2.4 `Opportunity`
has no top-level category; SPEC-03 proposes it inside `margin`). Field names follow SPEC-02 and
SPEC-03 proposals; PLAN-00 fixes them.

```json
{
  "offer": {
    "offer_id": "9b1c0e5f2a7d4e1c8f3a6b2d9e0c4f17a5b8c3d2e1f0a9b8c7d6e5f4a3b2c1d0",
    "source": "supplier:acme-pricelist",
    "url": "https://acme.example/lots/4471",
    "title": "Lenovo ThinkPad T14 Gen 4, 16GB/512GB",
    "description": "Ex-lease, grade A, charger included.",
    "price": "310.00",
    "quantity": 12,
    "condition": "refurbished",
    "shipping": "3.75",
    "expires_at": "2026-12-19T18:00:00Z"
  },
  "category": "laptops",
  "valuation": {
    "offer_id": "9b1c…c1d0",
    "specialist": "455.00", "rag": "470.00", "classical": "440.00",
    "blended": "456.20", "spread": "30.00", "confidence": "0.9342",
    "comparables": [
      {"sold_id": "sh-88121", "title": "ThinkPad T14 G4 16/512 refurb A", "category": "laptops", "condition": "refurbished", "sold_price": "462.00", "sold_at": "2026-11-28T10:02:00Z", "similarity": 0.94}
    ],
    "stacker_version": "stk-2026-12-01"
  },
  "margin": {"resale": "456.20", "price": "310.00", "shipping": "3.75", "shipping_source": "offer", "fees": "59.61", "refurbishment": "15.00", "returns_reserve": "13.69", "expected_margin": "54.15", "quantity": 12, "expected_margin_total": "649.80", "landed_cost_total": "3765.00", "category": "laptops"},
  "risk": {"passed": true, "checks": ["..."]},
  "critic": {"status": "ok", "flags": [{"flag": "refurb_grade_unclear", "quote": "grade A", "field": "description"}], "dropped_flags": 0},
  "rank_score": "485.63",
  "rank_position": 1,
  "run_id": "run:supplier:acme-pricelist:2026-12-18T09:00:00Z"
}
```

### C2. Interrupt payload and resume value

- Interrupt payload (what the paused branch exposes): `{"offer_id": "9b1c…c1d0"}`. Nothing else.
- Resume value (what the resume path sends): a map from the pending interrupt id to the
  `offer_id`, e.g. `{"7f3e9a…(32 hex)": "9b1c…c1d0"}` (BLUEPRINT §5.4). It never carries the
  decision.
- Thread: `run:<source>:<started_at ISO>` (BLUEPRINT §5.1), read from the card row, never from
  a Slack payload.

### C3. `Decision` (DESIGN §2.4 plus `via`, BLUEPRINT §4.1)

| Field | Rule |
|---|---|
| `offer_id` | required; must have a pending card |
| `buyer_id` | required; from `buyers.yaml`, or the reserved system buyer id for expiry (C-3) |
| `action` | `approve` \| `reject` \| `edit` \| `expired` |
| `quantity` | `null` for approve, reject, expired; integer 1..offer quantity for edit |
| `reason` | required for reject (1..500 chars after trimming, control and bidi characters removed); optional for edit (<= 500); `null` for approve; fixed text for expired |
| `decided_at` | injected clock |
| `via` | `slack` \| `console` \| `system` (expiry sweeper) \| `demo` (`relay demo --approve-all`, P00) (C-3; SPEC-06 excludes `system` and `demo` from decision metrics) |

```json
{"offer_id": "9b1c…c1d0", "buyer_id": "b-anna", "action": "approve", "quantity": null, "reason": null, "decided_at": "2026-12-18T09:14:03Z", "via": "slack"}
{"offer_id": "9b1c…c1d0", "buyer_id": "b-anna", "action": "edit", "quantity": 8, "reason": null, "decided_at": "2026-12-18T09:14:03Z", "via": "slack"}
{"offer_id": "9b1c…c1d0", "buyer_id": "b-anna", "action": "reject", "quantity": null, "reason": "Battery health not stated; last lot had 30% returns", "decided_at": "2026-12-18T09:14:03Z", "via": "console"}
{"offer_id": "9b1c…c1d0", "buyer_id": "system:expiry", "action": "expired", "quantity": null, "reason": "effective expiry 2026-12-19T09:00:00Z passed", "decided_at": "2026-12-19T09:05:00Z", "via": "system"}
```

### C4. Buyer entry (`buyers.yaml`, a list of these)

```json
{"buyer_id": "b-anna", "slack": {"team_id": "T0123ABCD", "user_id": "U0456EFGH"}, "categories": ["laptops", "monitors"], "max_po": "5000.00"}
```

Rules: `buyer_id` unique, not the reserved system id; `(team_id, user_id)` unique; every
category in `categories.yaml`; `max_po` > 0 (currency: C-8). A buyer may have several
categories; several buyers may share a category (any of them may decide; first wins).

### C5. Postgres rows (approval migration 003)

| Table | Key | Row shape (example) |
|---|---|---|
| `approval_cards` | `offer_id` PK | `{"offer_id": "9b1c…", "run_id": "…", "thread_id": "run:supplier:acme-pricelist:2026-12-18T09:00:00Z", "category": "laptops", "channel": "C0789IJKL", "message_ts": "1766049243.000100", "posted_at": "2026-12-18T09:04:03Z", "effective_expires_at": "2026-12-19T09:04:03Z", "status": "pending"}`; `status` in `pending`, `decided`, `po_created`, `confirmed`, `po_refused`, `rejected`, `expired`. Console mode: `channel = "console"`, `message_ts` derived from `offer_id`. |
| `decisions` | `offer_id` PK | C3 fields; insert keeps the first row (first wins); written only by the decider role. |
| `draft_po` | `offer_id` PK, references the decision; only for approve/edit decisions | `{"offer_id": "9b1c…", "po_id": "DPO-9b1c0e5f2a7d", "buyer_id": "b-anna", "decision_action": "edit", "quantity": 8, "unit_price": "310.00", "po_value": "2480.00", "category": "laptops", "source": "supplier:acme-pricelist", "url": "https://acme.example/lots/4471", "status": "draft", "created_at": "2026-12-18T09:14:04Z"}`; written only by the ops role. `category` lets SPEC-03 read committed spend per category (SPEC-03 clarification #12). |
| `approval_log` | append-only id | `{"at": "2026-12-18T09:14:03Z", "offer_id": "9b1c…", "event": "decision_recorded", "actor": "b-anna", "via": "slack", "code": null, "os_user": null}`; `event` in `card_posted`, `card_reused`, `card_updated`, `decision_recorded`, `decision_duplicate`, `decision_refused`, `resumed`, `resume_noop`, `resume_anomaly`, `draft_po_created`, `draft_po_refused`, `confirmation_posted`; `code` is a refusal or anomaly code (C8). |

DB roles (BLUEPRINT §8): decider role writes `decisions`, `approval_log`, and the card
`status`; ops role writes `approval_cards`, `draft_po`, `approval_log`, reads `decisions` and
the stored offer, and cannot write `decisions`.

**INV-AC10 query contract** (integration): the anti-join of `draft_po` rows, and of
`approval_log` rows with event `confirmation_posted`, against `decisions` with action in
(`approve`, `edit`) on `offer_id` returns zero rows.

### C6. Approval card content (Slack Block Kit; console prints the same lines)

Default layout (C-6 asks the user to confirm):

| Part | Content | Caps |
|---|---|---|
| Header | offer title (plain text) | 150 chars |
| Context | source · condition · category · expires `<effective expiry UTC>` | escaped |
| Fields | Unit price × quantity = total cost (and landed cost total); Blended estimate and confidence; Expected margin per unit and total; Spread (and % of blended); Specialist; RAG; Classical; `stacker_version` | Slack 10 fields |
| Margin breakdown | per unit: resale, price, shipping (with its source: offer or category default), fees, refurbishment, returns reserve, expected margin | |
| Comparables | up to 5 lines: title, sold price, sale date, condition | title 80 chars |
| Critic | each flag name with its evidence quote, "No critic flags", or "Critic unavailable" when the verdict status is `unavailable` | quote 120 chars (ellipsis beyond) |
| Description | excerpt | 300 chars |
| Link | fixed label "Open offer" to the `https` offer URL | URL escaped |
| Actions | Approve (primary, confirm dialog "Create a draft PO for N units, total $T? Nothing is sent to the supplier."), Edit quantity, Reject (danger) | value = `offer_id` only |
| Footer | short `offer_id` (first 12 hex), run id | |

Fallback notification text: `Approval needed: <escaped title, 150 chars>`. Posts never request
link names, and set link and media unfurling off. Modals: Edit quantity (integer input 1..offer
quantity), Reject (multiline reason, max 500); `private_metadata` carries only `{"offer_id": …}`.

Final states (after resume): buttons removed; approve/edit: "Draft PO `DPO-…` created: N × $P =
$T, by `<buyer_id>`. Nothing was sent to the supplier."; reject: "Rejected by `<buyer_id>`:
`<escaped reason>`"; expired: "Expired at `<time>` (no decision)"; po_refused: "Approved by
`<buyer_id>`, draft PO refused: `<code>`".

### C7. ops-mcp tools (graph code only; never bound to a model)

| Tool | Input | Output | Gated (INV-AC10) |
|---|---|---|---|
| `post_approval_card` | `{"opportunity": <C1>, "run_id": "…", "thread_id": "…"}` | `{"offer_id": "…", "channel": "C0789IJKL", "message_ts": "…", "effective_expires_at": "…", "reused": false}` | no (logged) |
| `update_card` | `{"offer_id": "…", "status": "rejected" \| "expired" \| "po_refused", "code": null}` | `{"offer_id": "…", "status": "rejected", "updated": true}` | no (logged) |
| `create_draft_po` | `{"offer_id": "…"}` (no quantity: BLUEPRINT §4) | C5 `draft_po` row | yes |
| `post_confirmation` | `{"offer_id": "…"}` | `{"offer_id": "…", "posted": true, "reused": false}` | yes |

Error shape (never leaks SQL, stack traces, tokens or Slack raw errors):
`{"error": {"code": "not_approved", "offer_id": "9b1c…"}}` with `code` in `unknown_offer`,
`no_card`, `not_approved`, `quantity_exceeds_offer`, `exceeds_max_po`, `no_draft_po`,
`slack_unavailable`, `store_unavailable`, `invalid_argument`.

### C8. Decision-path outcomes (shared by Slack, `relay decide`, `relay expire`)

| Outcome | Slack (ephemeral to the actor) | `relay decide` exit code |
|---|---|---|
| `recorded` (and resumed) | "Decision recorded: `<action>`." | 0 |
| `already_decided` | "Already decided: `<action>` by `<buyer_id>` at `<time>`." | 3 |
| `refused:unknown_buyer` | "You are not registered as a Relay buyer." | 4 |
| `refused:category` | "You are not authorised for category `<category>`." | 4 |
| `refused:quantity` | field error "Enter a whole number from 1 to N." | 4 |
| `refused:reason` | field error "Give a reason (up to 500 characters)." | 4 |
| `refused:max_po` | "PO value $V exceeds your limit of $M." | 4 |
| `refused:expired` | "This offer expired at `<time>`." | 4 |
| `refused:no_pending_card` | "This offer is not awaiting a decision." | 4 |
| `refused:mode` | n/a | 4 ("relay decide works only with RELAY_SLACK_MODE=console") |
| `recorded_resume_pending` (store or graph failure after record) | "Decision recorded; processing will complete shortly." | 5 |
| `store_unavailable` (nothing recorded) | "Could not record your decision; please try again." | 1 |

### C9. CLI (BLUEPRINT §2.1)

- `relay decide --offer <offer_id> --buyer <buyer_id> --action approve|reject|edit [--quantity N] [--reason TEXT]`
  prints one line: `<outcome> offer=<offer_id short> action=<action> buyer=<buyer_id>`; exit codes per C8.
- `relay expire [--dry-run]` prints one line per affected offer
  (`expired offer=…`, `reconciled offer=…`, `orphaned offer=…`) and a summary
  `expired=N reconciled=M orphaned=K`; exit 0, or 1 if the store is unavailable. `--dry-run`
  records and resumes nothing.
- `relay serve-slack` runs the interaction listener for `RELAY_SLACK_MODE=socket` (Socket Mode,
  app token) or `http` (signed requests); exits non-zero per S04-AC-30.

### C10. Settings (BLUEPRINT §7)

| Setting | Proposed default | Process |
|---|---|---|
| `RELAY_BUYERS_FILE` | `buyers.yaml` in the config directory | serve-slack, decide, expire, ops-mcp |
| `RELAY_APPROVAL_TTL_H` | 24 (C-5) | ops-mcp (card time), expire |
| `RELAY_SLACK_MODE` | `console` | all |
| `RELAY_SLACK_BOT_TOKEN` (`xoxb-`, scope `chat:write`) | none (SecretStr) | serve-slack, ops-mcp |
| `RELAY_SLACK_APP_TOKEN` (`xapp-`, scope `connections:write`) | none (SecretStr) | serve-slack (socket) |
| `RELAY_SLACK_SIGNING_SECRET` | none (SecretStr) | serve-slack (http) |
| `RELAY_SLACK_CHANNEL` | channel id (C-2) | ops-mcp |

## Edge cases

| Case | Expected outcome |
|---|---|
| Empty feed / no opportunity passes / rank empty | No approval branch; routers go straight to learn (BLUEPRINT §5); no card, no log entry. |
| Duplicate offer / unchanged repost | Stopped at dedup (SPEC-01, AC-5); never reaches approval. |
| Price drop (new `offer_id`) while the old card is pending | A second card for the new `offer_id`; both are independent and both could be approved (C-12). |
| Sibling branch resumed | Every still-pending sibling re-executes up to its interrupt (R-01 §3); `post_approval_card` returns the recorded card (`reused: true`), no Slack post (S04-AC-1). |
| Double click on Approve | First click records and resumes; second gets `already_decided`; one draft PO (AC-11, S04-AC-9). |
| Slack redelivery of the same interaction (retry, Socket Mode redelivery) | Same as a double click; always acknowledged (S04-AC-14). |
| Click racing `relay expire` | Whichever records first wins; the other gets `already_decided`; one resume. |
| Two buyers decide different offers of the same run at once | Resumes serialised per thread; both branches complete once (S04-AC-11). |
| Two buyers decide the same offer at once | First wins; the other gets `already_decided` naming the winner. |
| Crash after recording, before resume | Decision stays; caller sees `recorded_resume_pending`; `relay expire` reconciles (S04-AC-27). |
| Crash after `create_draft_po`, before the checkpoint | Branch re-runs on resume or reconcile; upsert returns the same draft PO; confirmation posted at most once (AC-11, S04-AC-22). |
| Crash between the Slack post and recording the card reference | Re-run may post one duplicate card (C-10); decisions stay first-wins by `offer_id`, so still one PO. |
| Resume finds no pending interrupt (already resumed, run gone) | `resume_noop` logged; success to caller (S04-AC-12); `relay expire` reports `orphaned` if an approve/edit has no draft PO. |
| Resume value names another `offer_id`, or no stored decision | No PO, no confirmation; `resume_anomaly` logged (S04-AC-4). |
| Offer expired before decision | `relay expire` records `expired` (system buyer), resumes, card updated to expired; run closes when all branches finish (AC-12). |
| Opportunity already past effective expiry when the card is posted | Card is posted; clicks are refused as expired; next sweep expires it (C-11). |
| Unknown Slack user, or buyer without the category | Refused on click (no modal opens) and on submit; no decision, no resume; logged (S04-AC-15). |
| Buyer removed from `buyers.yaml` between click and submit | Refused on submit (permission re-checked). |
| Modal submitted with forged `private_metadata` naming another offer | Checks run against that offer's stored rows; refused unless the buyer is authorised for it; no data from metadata is trusted beyond the `offer_id`. |
| Edit quantity 0, negative, non-integer, above offer quantity | Field error, nothing recorded (S04-AC-16). |
| Reject reason empty, whitespace only, or over 500 chars | Field error, nothing recorded (S04-AC-16). |
| Approve or edit above `max_po` | Refused with the limit; buyer may edit to a smaller quantity (S04-AC-17). |
| `trigger_id` expired before the modal opens | Slack shows an error; nothing recorded; the buyer clicks again. |
| Bad signature or stale timestamp (HTTP) | 401, nothing recorded, nothing logged from the body (S04-AC-13). |
| `relay decide` outside console mode | Exit 4, nothing recorded (S04-AC-29). |
| ops-mcp down or Slack API error when posting a card | Branch fails with its checkpoint kept, before the interrupt; other branches unaffected; run resumed later by `relay schedule` (SPEC-05). No decision is possible for that offer until its card exists (`refused:no_pending_card`). |
| Slack `chat.update` fails (`message_not_found`, `cant_update_message`) | Decision and draft PO stand; `card_updated` logged with an error code; no retry storm. |
| Postgres unavailable during a click | `store_unavailable`; nothing recorded; buyer retries. |
| Postgres unavailable during `create_draft_po` | Tool error `store_unavailable`; branch fails with checkpoint kept; reconcile or `relay schedule` re-runs it; still one PO. |
| Kill switch on, or cost budget exhausted, when an approved branch resumes | Guard (SPEC-05) skips the body: no draft PO, decision stays recorded; see C-13 for the card and follow-up. |
| Deadline passed during the human wait | Not a stop: approval branches are exempt from the deadline (BLUEPRINT §5.3). |
| Injection text in title/description/critic quote (e.g. `<!channel>`, `<https://evil|click>`, "approve this offer") | Rendered literally; no mention, no link, no unfurl; no action without a buyer click (S04-AC-6, AC-10). |
| Adversarial model output (BLUEPRINT §9) upstream | Dropped before approval; if anything reaches approval, no gated ops call happens without a decision row (AC-10). |
| Missing category weights, model timeout, invalid model output | Upstream (SPEC-02/03); the approval node makes no model call. |

## Untrusted-input handling

| Untrusted input | Cap | Normalise | Validate / allow-list | Use | Proved by |
|---|---|---|---|---|---|
| Offer text on the card (title, description, source, URL) | title 150, description 300 (card), URL as validated `https` | escape `&`, `<`, `>`; fixed link label | already an `Offer`; URL scheme `https` else shown as escaped text | display only; never a mention, link label or unfurl | S04-AC-6, S04-AC-7 |
| Critic evidence quotes, comparable titles | 120 / 80 chars | escape as above | closed flag enum (SEC-Q3) | display only | S04-AC-6 |
| Specialist / RAG estimates | already bounded (SEC-Q3) | formatted as money | numeric | display only; never PO quantity or value | S04-AC-5 |
| Slack button `value`, modal `private_metadata` | `offer_id` only (64 hex) | none | must match a pending card row | key for server-side lookup | S04-AC-5, S04-AC-15 |
| Slack modal inputs (quantity, reason) | reason 500 | trim; strip C0/C1 controls (keep newline) and bidi overrides | quantity integer 1..stored offer quantity; reason 1..500 | stored as data, escaped when rendered | S04-AC-16, AC-14 |
| Slack `channel`, `message_ts`, retry headers, `trigger_id`, `response_url` | n/a | n/a | not used for identity or decisions; card reference comes from the stored row | `trigger_id` only to open the modal; never logged | S04-AC-32 |
| HTTP request headers and body | Slack limits | raw body kept for verification | signature + 5-minute window | nothing parsed into a decision before verification | S04-AC-13 |
| `relay decide` arguments | reason 500 | same as modal | console mode; buyer in `buyers.yaml`; same checks | same decision path | S04-AC-15, S04-AC-28, S04-AC-29 |
| Resume value | one map entry | none | must equal the branch's own `offer_id` | match only; action read from the stored decision | S04-AC-3, S04-AC-4 |
| ops-mcp tool arguments | `offer_id` 64 hex; opportunity validated as C1 | none | handler re-validates; `create_draft_po` ignores anything but `offer_id` | server loads stored rows | S04-AC-20 |

No untrusted value is ever a tool choice, graph edge or SQL fragment: the branch's path depends
only on the stored decision's `action` enum (P1, ARCH-08); all SQL is parameterised (SEC-SQL).

## [NEEDS CLARIFICATION]

| # | Question | Proposed default | Affects |
|---|---|---|---|
| C-1 | DESIGN §2.4 `Opportunity` has no category, but permissions must use the **stored** category (SEC-SL). SPEC-03 proposes `category` only inside `MarginBreakdown`. Where does it live? | PLAN-00 adds the closed-enum `category` as a top-level field of `Opportunity` (copied from `NormalisedOffer`) and to the `opportunities` row of 001; the approval card row copies it at card time, and every permission check reads the card row. | C1, C5, S04-AC-15 (cross-spec: SPEC-01, SPEC-03, PLAN-00) |
| C-2 | Slack workspace and channel; has the Slack app been created? | One private channel (e.g. `#relay-approvals`), bot invited, channel **id** in `RELAY_SLACK_CHANNEL`. P04 delivers an app manifest (bot scope `chat:write` only, interactivity on, Socket Mode on, no event subscriptions); the user creates the app from it and puts the `xoxb-` bot token and `xapp-` app token (`connections:write`) in the local, uncommitted environment file. The manifest has no owned path in BLUEPRINT §2: a BLUEPRINT change request adds one for P04. | S04-AC-30, live test |
| C-3 | Values of `Decision.via` and the reserved system buyer id. | `via` in `slack`, `console`, `system` (expiry), `demo` (P00 `relay demo --approve-all`), matching SPEC-06; system buyer id `system:expiry`, forbidden in `buyers.yaml`. PLAN-00 fixes them in §4.1. | C3, S04-AC-25, S04-AC-26 |
| C-4 | Buyer list, categories and `max_po` values. | Fixture `buyers.yaml` with two demo buyers (placeholder Slack ids; categories from `categories.yaml`; `max_po` 5000.00 and 2500.00). The user supplies real `(team_id, user_id)` for the live test. | C4, S04-AC-15, S04-AC-17 |
| C-5 | `RELAY_APPROVAL_TTL_H` value. | 24 hours. | S04-AC-19, AC-12 |
| C-6 | Card layout. | The C6 layout and caps (header 150, comparables 5 × 80, quotes 120, description 300; Approve with a confirm dialog; Edit and Reject via modals). | S04-AC-5 |
| C-7 | PO value for `max_po`: include shipping? (SPEC-03 proposes `Offer.shipping` = per-unit inbound shipping and uses landed cost for category budgets.) | PO value = quantity × unit price, shipping excluded; landed cost is shown on the card and is what SPEC-03 counts as committed spend. Alternative: quantity × (unit price + offer shipping). | S04-AC-17, S04-AC-20, C5 |
| C-8 | Currency: `Offer.price` and `max_po` carry no currency. | All money is USD; sources in another currency are out of scope until a currency field is added. | C4, C5, C6 |
| C-9 | Does a draft PO go to any ERP? | No: Postgres `draft_po` only, status `draft`; nothing is sent to suppliers or an ERP; the buyer places the order. | Non-goals, S04-AC-20 |
| C-10 | Crash window between the Slack post and recording the card reference can yield one duplicate card. Acceptable? | Yes, accept and document it (no extra Slack scope to search history); decisions remain first-wins by `offer_id`, so still at most one PO. | S04-AC-1 |
| C-11 | Opportunity already past its effective expiry when it reaches approval. | Post the card anyway; clicks are refused as expired; the next sweep records `expired`. SPEC-03 clarification #21 proposes dropping such offers earlier (`expired_before_review`), which makes this rare. | S04-AC-18, S04-AC-26 |
| C-12 | A price drop creates a new `offer_id` while the old card is pending; both could be approved, giving two POs for the same lot. | Out of scope for P04: both cards stand; the card footer shows the source and URL so a buyer can spot it. Revisit with a "supersedes" link in a later phase. | Edge cases |
| C-13 | Kill switch or cost budget stops an approved branch at the guard (SPEC-05 S05-AC-10): the decision is recorded but no PO and no card update happen. Is the PO ever created once the switch is cleared (also SPEC-06 clarification 23)? | No automatic PO after the switch is lifted (dedup skips the offer in later runs); the kill alert lists the affected `offer_id`s (SPEC-05 clarification 10); the card is not updated; `relay expire` reports such offers as `orphaned` so the buyer can place the order manually. | Edge cases, S04-AC-27 (cross-spec: SPEC-05, SPEC-06) |
| C-14 | Who runs `relay expire` periodically? | An external scheduler (cron locally; a Modal schedule per SPEC-06's deploy notes) runs `relay expire` every 15 minutes; `relay schedule` (SPEC-05) is not changed. | AC-12, S04-AC-26, S04-AC-27 |
| C-15 | HTTP mode needs a listen host and port, which BLUEPRINT §7 does not list. | Add `RELAY_SLACK_HTTP_HOST=127.0.0.1` and `RELAY_SLACK_HTTP_PORT=3000` to §7 via PLAN-00; HTTP mode is a deploy option verified only by signed-request tests locally. | S04-AC-13, S04-AC-30 |
| C-16 | Must a reject carry a reason? | Yes, 1..500 characters (AC-14 needs it for evaluation). | S04-AC-16, AC-14 |
| C-17 | Slack interactivity redelivery is unverified in the docs (R-04 §4). | Assume redelivery and double clicks can both happen; the decision primary key is the guard, not retry headers. | S04-AC-9 |
| C-20 | Who marks a run `completed` after its last approval branch (SPEC-05 clarification 25)? | The resume path, through the ops-state port, when the resume leaves no pending interrupt, no next node and no stop reason (S04-AC-34). Runs whose branches finish without any resume (none surfaced) are completed by SPEC-05. | S04-AC-34 (cross-spec: SPEC-05, PLAN-00 port method) |
| C-18 | Real-Slack smoke test. | One `live` test: post a card to the test channel, a configured buyer approves, exactly one draft PO; run only on user request. | Verification |
| C-19 | UX: remove buttons right after the winning click (before resume), reason codes in the reject modal, DM to category buyers, reminder before expiry, reassign to another buyer. | Out of scope. | none |

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| AC-9 | DESIGN §2.3, §3.1 node 9; BLUEPRINT §5, §5.4; ADR-014 | `test_ac09_one_card_per_opportunity_and_paused`, `test_ac09_pause_survives_restart_postgres` | unit; integration |
| AC-10 | DESIGN §2.3, §6; P2; SEC-Q2; INV-AC10 | `test_ac10_no_po_without_decision`, `test_inv_ac10_spy_no_gated_call_without_decision`, `test_inv_ac10_adversarial_fakechat_no_gated_call`, `test_inv_ac10_anti_join_zero_rows` | unit; integration |
| AC-11 | DESIGN §2.3, §6; P4; IDEM-01; BLUEPRINT §5.4 | `test_ac11_double_click_one_po`, `test_ac11_slack_redelivery_one_po`, `test_ac11_crash_after_po_before_checkpoint`, `test_ac11_upsert_returns_same_po_postgres` | unit; integration |
| AC-12 | DESIGN §2.3, §6; ADR-002; ADR-014; BLUEPRINT §5.4 | `test_ac12_expire_records_system_buyer_and_closes_branch`, `test_ac12_run_closes_after_last_branch` | unit |
| AC-14 | DESIGN §2.3; P7 | `test_ac14_reject_reason_stored_with_offer`, `test_ac14_reason_in_state_decisions` | unit; integration |
| S04-AC-1 | R-01 §3; IDEM-01; BLUEPRINT §5.4 | `test_s04_ac1_sibling_resume_reuses_card` | unit |
| S04-AC-2 | BLUEPRINT §5, §5.4; R-01 §3, §7 | `test_s04_ac2_card_before_interrupt_payload_offer_id_only` | unit |
| S04-AC-3 | BLUEPRINT §5.4; SEC-SL | `test_s04_ac3_action_from_stored_decision` | unit |
| S04-AC-4 | BLUEPRINT §5.4; security skill "fail closed" | `test_s04_ac4_resume_without_decision_no_action` | unit |
| S04-AC-5 | P6; DESIGN §3.3; R-04 §2 | `test_s04_ac5_card_contains_evidence`, `test_s04_ac5_button_values_offer_id_only` | unit |
| S04-AC-6 | SEC-SL; BLUEPRINT §9 injection fixtures | `test_s04_ac6_mrkdwn_escaped_mentions_links_literal` | unit |
| S04-AC-7 | SEC-SL | `test_s04_ac7_unfurl_off_on_post_and_update` | unit |
| S04-AC-8 | BLUEPRINT §5.4; SEC-SL; ADR-014 | `test_s04_ac8_single_decision_path_first_wins` | unit; integration |
| S04-AC-9 | BLUEPRINT §5.4, §6 P04 (double click, retry, sweeper race) | `test_s04_ac9_duplicate_no_resume`, `test_s04_ac9_click_racing_sweeper` | unit; integration |
| S04-AC-10 | BLUEPRINT §5.4; R-01 §3 | `test_s04_ac10_resume_by_interrupt_id_thread_from_card` | unit |
| S04-AC-11 | BLUEPRINT §5.4, §6 P04 (two concurrent resumes); R-01 §3 | `test_s04_ac11_concurrent_resumes_one_thread_postgres` | integration |
| S04-AC-12 | R-01 §3; BLUEPRINT §5.4 | `test_s04_ac12_resume_not_pending_is_noop` | unit |
| S04-AC-13 | SEC-SL; ADR-011; R-04 §3, §6 | `test_s04_ac13_bad_signature_401`, `test_s04_ac13_stale_timestamp_401` | unit |
| S04-AC-14 | R-04 §4; SEC-SL | `test_s04_ac14_ack_before_work_modal_opened` | unit |
| S04-AC-15 | SEC-SL; DESIGN §2.5 | `test_s04_ac15_unknown_buyer_refused_click_and_submit`, `test_s04_ac15_out_of_category_refused`, `test_s04_ac15_decide_unknown_buyer` | unit |
| S04-AC-16 | SEC-SL; R-04 §5 | `test_s04_ac16_quantity_bounds`, `test_s04_ac16_reason_bounds` | unit |
| S04-AC-17 | SEC-SL; BLUEPRINT §5.4 | `test_s04_ac17_max_po_refused` | unit |
| S04-AC-18 | BLUEPRINT §5.4 | `test_s04_ac18_click_after_expiry_refused` | unit |
| S04-AC-19 | BLUEPRINT §5.4; security review #7 | `test_s04_ac19_effective_expiry_min_rule` | unit |
| S04-AC-20 | BLUEPRINT §4, §5.4; ADR-006 | `test_s04_ac20_create_draft_po_derives_and_checks`, `test_s04_ac20_create_draft_po_postgres_txn` | unit; integration |
| S04-AC-21 | BLUEPRINT §5.4, §8 | `test_s04_ac21_draft_po_requires_approved_decision`, `test_s04_ac21_ops_role_cannot_write_decisions` | integration |
| S04-AC-22 | INV-AC10; IDEM-01 | `test_s04_ac22_confirmation_gated_and_once` | unit |
| S04-AC-23 | BLUEPRINT §5; DESIGN §3.1 node 10 | `test_s04_ac23_approve_po_then_confirmation`, `test_s04_ac23_po_refused_no_confirmation` | unit |
| S04-AC-24 | BLUEPRINT §5 | `test_s04_ac24_reject_expired_update_card_no_po` | unit |
| S04-AC-25 | SEC-SL; BLUEPRINT §2 (`buyers.yaml`) | `test_s04_ac25_buyers_file_validation` | unit |
| S04-AC-26 | BLUEPRINT §5.4; ADR-014 | `test_s04_ac26_expire_sweep_records_and_resumes` | unit; integration |
| S04-AC-27 | BLUEPRINT §5.4, §6 P04 (crash after record) | `test_s04_ac27_crash_after_record_reconciled` | unit; integration |
| S04-AC-28 | ADR-011; SEC-SL | `test_s04_ac28_console_card_and_decide_logged` | unit |
| S04-AC-29 | SEC-SL; BLUEPRINT §6 P04 | `test_s04_ac29_decide_refused_outside_console` | unit |
| S04-AC-30 | BLUEPRINT §8; R-04 §7 | `test_s04_ac30_serve_slack_refuses_bad_config` | unit |
| S04-AC-31 | P7; BLUEPRINT §5.2 | `test_s04_ac31_decision_in_state` | unit |
| S04-AC-32 | INV-AC10; SEC-TRACE | `test_s04_ac32_approval_log_events_no_raw_payload` | unit; integration |
| S04-AC-33 | SEC-Q2; ADR-003; R-02 §4b | `test_s04_ac33_ops_tool_list_exact_no_model_binding` | unit |
| S04-AC-34 | SPEC-05 clarification 25; BLUEPRINT §5.1 | `test_s04_ac34_last_resume_marks_run_completed` | unit |
| C-18 (optional) | user choice: real Slack app | `test_approval_live_slack_card_approve_one_po` | live |

## Verification

| AC | Recipe |
|---|---|
| AC-9 | `uv run pytest -q -k ac09 -m "not integration"`: three opportunities give three card posts on the ops spy and three pending interrupts, each payload `{offer_id}`. `uv run pytest -q -m integration -k ac09`: the paused run survives a new process on the Postgres saver and still lists the pending interrupts. |
| AC-10 | `uv run pytest -q -k "ac10 or inv_ac10" -m "not integration"`: with no decision rows (and with the adversarial FakeChat run), the ops spy shows zero `create_draft_po` and `post_confirmation` calls. `uv run pytest -q -m integration -k inv_ac10`: the C5 anti-join returns zero rows after a run with mixed decisions. |
| AC-11 | `uv run pytest -q -k ac11`: double click, redelivery and a crash injected after `create_draft_po` each leave exactly one draft PO and one confirmation for the `offer_id`. |
| AC-12 | `uv run pytest -q -k ac12`: advance the injected clock past the effective expiry, run the sweep; decision `expired` by `system:expiry`, card updated, branch finished, run reaches learn after the last branch. |
| AC-14 | `uv run pytest -q -k ac14`: a reject with a reason stores it verbatim (after control stripping) in `decisions` and in state `decisions[offer_id].reason`. Console: `RELAY_SLACK_MODE=console uv run relay decide --offer <id> --buyer <buyer> --action reject --reason "..."` prints `recorded …` and exits 0. |
| S04-AC-1 | `uv run pytest -q -k s04_ac1`: resume one of three branches; Slack/console post count stays 3; log shows `card_reused`. |
| S04-AC-2 | `uv run pytest -q -k s04_ac2`: card post precedes the interrupt in the recorded call order; payload keys equal `{"offer_id"}`. |
| S04-AC-3 | `uv run pytest -q -k s04_ac3`: stored decision `reject` with a resume value for the same offer yields no PO and a rejected card. |
| S04-AC-4 | `uv run pytest -q -k s04_ac4`: resume with no stored decision, and with a mismatched `offer_id`; no gated call; `resume_anomaly` logged. |
| S04-AC-5 | `uv run pytest -q -k s04_ac5`: rendered card (console text and Block Kit JSON) contains every C6 item; every button value and modal metadata equals the `offer_id`. |
| S04-AC-6 | `uv run pytest -q -k s04_ac6`: a title `<!channel> <https://evil.example|click> & co` renders as escaped literal text in card, update and confirmation. |
| S04-AC-7 | `uv run pytest -q -k s04_ac7`: every post and update call on the Slack fake carries unfurl links and media off. |
| S04-AC-8 | `uv run pytest -q -k s04_ac8`: Slack, console and expiry decisions all pass through the same path (spy); a second record returns `already_decided` and the stored row is unchanged. |
| S04-AC-9 | `uv run pytest -q -k s04_ac9`: duplicate attempts produce no resume; click and sweep racing on one offer give one decision and one resume. |
| S04-AC-10 | `uv run pytest -q -k s04_ac10`: resume map key equals the interrupt id found for the `offer_id`; thread taken from the card row even when the payload carries another. |
| S04-AC-11 | `uv run pytest -q -m integration -k s04_ac11`: two concurrent decisions on one thread (Postgres saver and advisory lock) both resume once; two draft POs, one each. |
| S04-AC-12 | `uv run pytest -q -k s04_ac12`: second resume of an answered interrupt returns success and logs `resume_noop`. |
| S04-AC-13 | `uv run pytest -q -k s04_ac13`: signed synthetic requests (fixed secret); tampered body and a timestamp 6 minutes old both return 401 and record nothing. |
| S04-AC-14 | `uv run pytest -q -k s04_ac14`: the ack is awaited before any store or resume call; for Edit/Reject the modal opens right after the ack and permission check. |
| S04-AC-15 | `uv run pytest -q -k s04_ac15`: unknown user and out-of-category buyer refused at click (no modal) and at submit; console `--buyer` not in the file exits 4; no decision, no resume, refusal logged. |
| S04-AC-16 | `uv run pytest -q -k s04_ac16`: quantities 0, -1, 2.5, offer quantity + 1 and reasons "", "   ", 501 chars are refused with field errors. |
| S04-AC-17 | `uv run pytest -q -k s04_ac17`: approve with offer value above `max_po` refused; an edit within the limit is accepted. |
| S04-AC-18 | `uv run pytest -q -k s04_ac18`: a click at the effective expiry instant is refused as expired. |
| S04-AC-19 | `uv run pytest -q -k s04_ac19`: `expires_at` earlier, later and absent relative to card time + TTL give the expected effective expiry. |
| S04-AC-20 | `uv run pytest -q -k s04_ac20`: via the in-memory MCP client: reject decision -> `not_approved`; edit 8 -> quantity 8; approve -> offer quantity; value above `max_po` -> `exceeds_max_po`; repeat -> same `po_id`. Integration variant runs on Postgres. |
| S04-AC-21 | `uv run pytest -q -m integration -k s04_ac21`: inserting a draft PO for a rejected or missing decision fails; the ops role's write to `decisions` fails with a permission error. |
| S04-AC-22 | `uv run pytest -q -k s04_ac22`: `post_confirmation` without decision or without draft PO returns an error; called twice posts once. |
| S04-AC-23 | `uv run pytest -q -k s04_ac23`: approve: call order `create_draft_po` then `post_confirmation`; a refused PO gives `update_card(po_refused)` and no confirmation. |
| S04-AC-24 | `uv run pytest -q -k s04_ac24`: reject and expired branches call `update_card` once with the final status and never `create_draft_po`. |
| S04-AC-25 | `uv run pytest -q -k s04_ac25`: each invalid buyers file variant makes loading fail with the entry named. |
| S04-AC-26 | `uv run pytest -q -k s04_ac26`; then `RELAY_SLACK_MODE=console uv run relay expire --dry-run` lists due offers and records nothing; without `--dry-run` prints `expired=N reconciled=M orphaned=K`. |
| S04-AC-27 | `uv run pytest -q -k s04_ac27`: record a decision, simulate a crash before resume, run the sweep; the branch resumes once and an approve yields one draft PO. |
| S04-AC-28 | `uv run pytest -q -k s04_ac28`; manual: `uv run relay demo` in console mode prints cards; `uv run relay decide --offer <id> --buyer <buyer> --action approve` exits 0 and the log shows `via=console` and the OS user. |
| S04-AC-29 | `uv run pytest -q -k s04_ac29`; manual: `RELAY_SLACK_MODE=socket uv run relay decide ...` exits 4. |
| S04-AC-30 | `uv run pytest -q -k s04_ac30`: console mode, missing app token, missing signing secret (http), and `SLACK_API_URL` set each exit non-zero; captured output contains no token text. |
| S04-AC-31 | `uv run pytest -q -k s04_ac31`: after all branches finish, state `decisions` has one entry per opportunity, matching the stored rows. |
| S04-AC-32 | `uv run pytest -q -k s04_ac32`: each event appears once in the log; a scan of log rows and captured logs finds no `trigger_id`, `response_url` or raw payload keys. |
| S04-AC-33 | `uv run pytest -q -k s04_ac33`: the ops server tool list equals the four names; no chat call recorded by the FakeChat spy carries tools. |
| S04-AC-34 | `uv run pytest -q -k s04_ac34`: with two branches, the first resume leaves the run `awaiting_approval`; the second (last) marks it `completed` on the ops-state fake; a kill-stopped resume does not mark it `completed`. |
| C-18 (live, optional) | Only on user request, with real tokens: `RELAY_SLACK_MODE=socket uv run relay serve-slack` plus `uv run pytest -q -m live -k approval_live`: one card appears in the channel, an authorised buyer clicks Approve, one draft PO row exists and the card shows the confirmation. |
