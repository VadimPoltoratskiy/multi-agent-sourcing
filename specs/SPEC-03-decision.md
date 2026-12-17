# SPEC-03: Decision (margin, risk, critic, rank)
Status: draft
Area: decision
Phases: P03
Owns: AC-7, AC-8, S03-AC-1..22   Depends on: SPEC-01 (AC-3, AC-5: validated `Offer`, `offer_id`), SPEC-02 (AC-6: `Valuation`, `NormalisedOffer.category`, confidence), SPEC-04 (AC-9: consumes `Opportunity`; committed spend data), SPEC-05 (AC-13: guard, budgets, kill switch), SPEC-06 (consumes `DroppedOffer` and opportunities for the decision eval set), ADR-001, ADR-002, ADR-005, ADR-009, ADR-012, ADR-014

## Context

Buyers today guess the margin after marketplace fees, shipping, refurbishment and returns
(DESIGN 2.1). This area turns each valued offer into either a surfaced `Opportunity` or a
recorded drop. It covers graph steps 6 to 8 of DESIGN 3.1 (Margin and risk, Critic, Rank), which
run between `value` and the approval fan-out in BLUEPRINT §5
(`value -> margin_risk -> critic -> rank -> Send(approval) x N`).

- **Margin and risk** is deterministic code (DESIGN 3.1 node notes). Costs come from the fee
  table. Shipping comes from the offer or a per-category default. Refurbishment and the returns
  reserve depend on the condition. The risk checks are restricted goods, seller reputation,
  remaining category budget, minimum confidence and maximum spread (DESIGN 3.1, 3.2 "Uncertainty").
- **Critic** is a model that reads the normalised offer and its comparables and returns
  red-flag notes from a closed enum, each backed by quoted evidence. It cannot change the
  valuation. Its flags are shown to the buyer and may lower the rank (DESIGN 3.1; BLUEPRINT
  SEC-Q3). It runs only on offers that passed margin and risk (DESIGN 3.5).
- **Rank** orders by expected margin x confidence. A per-category cap stops one category from
  crowding out the shortlist (DESIGN 3.1, DESIGN 8 "Alert fatigue").

Phase deliverable: BLUEPRINT §6 P03 (fee and risk tables, margin, risk checks, critic, rank;
AC-7, AC-8; the critic flags the planted red-flag offers; the evidence-substring rule). P03 is in
wave 1 and depends only on P00. P04 consumes its `Opportunity` output.

## Goals / Non-goals

**Goals**
- G-D1. Compute, for every valued offer, a margin breakdown that adds up exactly: resale minus
  price, shipping, fees, refurbishment and returns reserve (AC-7, DESIGN G2, P6).
- G-D2. Stop every offer that fails a risk or margin check from reaching a buyer, and record it
  with its rule and reason (AC-8, P7, DESIGN 6 "sampled audit of offers the system dropped or
  ranked low").
- G-D3. Attach a critic verdict to every surviving offer. The verdict holds only closed-enum
  flags with verbatim evidence, and it never changes the valuation or the margin (SEC-Q3, P6).
- G-D4. Produce a short, deterministic, diversified shortlist of `Opportunity` records for the
  approval fan-out (DESIGN 3.1 Rank).

**Non-goals**
- Valuation, the stacker and the definition of spread and confidence. These belong to SPEC-02;
  this spec only consumes them.
- Posting cards, interrupts, decisions and draft POs (SPEC-04, AC-9..AC-12, AC-14).
- Budget guard, kill switch and breakers (SPEC-05, AC-2, AC-13).
- Retraining from decisions, and the decision-quality metrics (SPEC-06, DESIGN 6).
- Autonomous purchasing or negotiation, and live-auction bidding (DESIGN 2.2 non-goals).
- Caps per buyer and across runs (DESIGN 8 mentions "per-buyer caps"). This is a UX item; see
  clarification #24.
- A model-based restricted-goods classifier. DESIGN 3.1 calls margin and risk "Deterministic
  code"; see clarification #9.

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| `Offer` fields (title, description, price, quantity, condition, shipping, expires_at, source, url) | scout output (SPEC-01), from feeds | untrusted | Already schema-validated (AC-3). Used only as typed values. Title and description are matched against the restricted-goods terms and quoted to the critic as untrusted data (SEC-Q4). They never appear in drop reasons or traces (SEC-TRACE). |
| `NormalisedOffer.category` | normalise model output (SPEC-01), validated against the closed category enum (SEC-Q3) | untrusted | Used only as the stored enum value for fee rows, budgets and caps. It is never the only restricted-goods signal (S03-AC-4). |
| `Valuation` (specialist, rag, classical, blended, spread, stacker_version) | value node (SPEC-02); model estimates bounded by `EST_MAX_RATIO` | untrusted (validated, bounded) | Read-only for this area. `blended` is the resale estimate. Spread and confidence feed the risk checks and the rank. Never modified (S03-AC-15). |
| Comparables (in `Valuation`) | Relay's own sold history (ADR-007) | trusted-private | Given to the critic model as context only. The critic may not quote them as evidence (S03-AC-13). Their prices never go into traces (SEC-TRACE). |
| Fee table: marketplace fee rate, fixed per-unit fee, default shipping per category; refurbishment and returns reserve per condition | `RELAY_FEE_TABLE_FILE` (the P03 fee table, BLUEPRINT §2) | trusted | Validated when loaded (S03-AC-22). |
| Restricted-goods categories and terms; seller reputation per source | `RELAY_RISK_FILE` (the P03 risk table, BLUEPRINT §2) | trusted | Validated when loaded (S03-AC-22). |
| Category budgets (amount per period) | `RELAY_RISK_FILE` | trusted-private | Compared with committed spend (S03-AC-6). |
| Committed spend per category for the current period | Relay draft POs and decisions (P04 data) | trusted-private | Read only. Never sent to any model. See clarification #12. |
| Thresholds `MIN_MARGIN`, `MIN_CONFIDENCE`, `MAX_SPREAD_RATIO`, `SHORTLIST_N`, `CATEGORY_CAP` (plus the proposed `CRITIC_FLAG_PENALTY`) | `RELAY_*` settings (BLUEPRINT §7 Decision) | trusted | Bounds are checked when settings load. |
| Critic model output | `ChatModel` with the frontier role (ADR-009) | untrusted | Strict schema, closed flag enum, verbatim evidence rule, no valuation fields. Never used for control flow (SEC-Q3, S03-AC-13, S03-AC-14). |
| Clock `now` | injected (BLUEPRINT §4, `RELAY_NOW`) | trusted | Sets the budget period and expiry comparisons. |
| `run_id`, `source` | graph state (P00) | trusted | Stored on every drop and opportunity record. |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| AC-7 | The system shall compute expected margin as estimated resale minus offer price, shipping, fees, refurbishment and returns reserve, and attach the breakdown. |
| AC-8 | If an offer fails a risk check (restricted goods, seller reputation, category budget, minimum confidence), then the system shall not surface it to a buyer. |
| S03-AC-1 | When computing the margin, the system shall take per-unit shipping from the offer's `shipping` when it is present and otherwise from the fee table's default for the offer's category, and shall record which of the two was used (`offer` or `category_default`) in the margin breakdown. |
| S03-AC-2 | The system shall compute per-unit fees as the category's marketplace fee rate times the resale estimate plus the category's fixed per-unit fee, and the refurbishment cost and returns reserve as the rates for the offer's `condition` times the resale estimate. It shall round each component to cents (half-even) so that resale minus price, shipping, fees, refurbishment and returns reserve equals the expected margin exactly. |
| S03-AC-3 | If an offer's expected margin per unit is zero or negative, or its margin ratio (expected margin per unit divided by the resale estimate) is below `MIN_MARGIN`, then the system shall not surface it and shall record a drop with rule `min_margin`. |
| S03-AC-4 | If an offer's title or description contains a term from the restricted-goods term list (case-insensitive whole-word or phrase match after Unicode NFKC normalisation), or its validated category is in the restricted-category list, then the system shall fail the `restricted_goods` check. A term match alone fails the check whatever the model-assigned category is. |
| S03-AC-5 | If the risk file has no reputation entry for the offer's `source`, or the entry's score is below the configured minimum seller reputation, then the system shall fail the `seller_reputation` check. |
| S03-AC-6 | If an offer's landed cost ((price + shipping used) x quantity) exceeds its category's budget for the current period minus the spend already committed in that category for the period, then the system shall fail the `category_budget` check. The period comes from the injected clock. |
| S03-AC-7 | If an offer's confidence is below `MIN_CONFIDENCE`, then the system shall fail the `min_confidence` check. If its spread divided by the resale estimate exceeds `MAX_SPREAD_RATIO`, then the system shall fail the `max_spread` check. |
| S03-AC-8 | The system shall evaluate every margin and risk check for an offer, with no short-circuit, and shall attach a risk report that lists each check with its rule, pass or fail, the observed value, the threshold and a reason. |
| S03-AC-9 | When an offer is dropped in margin and risk or in rank, the system shall record exactly one dropped-offer record for its `offer_id`. The record carries the run id, source, stage, every failed rule, and reasons built only from trusted config values and computed numbers (never offer text or model text). |
| S03-AC-10 | If an offer that reaches margin and risk has no valuation, then the system shall not surface it and shall record a drop with rule `missing_valuation`. |
| S03-AC-11 | The system shall call the critic model only for offers that passed every margin and risk check, with at most one critic call sequence per offer per run. |
| S03-AC-12 | When the system builds a critic prompt, it shall place offer-derived text (sanitised and JSON-encoded) only inside the untrusted-content delimiters after the fixed system prompt (SEC-Q4), and shall bind no tools to the call. |
| S03-AC-13 | If a critic flag's evidence quote is empty, longer than the evidence cap, contains a URL, or is not a verbatim case-sensitive substring of the offer title or description as sent to the critic, then the system shall drop that flag and log the `offer_id`, flag and rule `critic_evidence_invalid`. |
| S03-AC-14 | If the critic output fails schema validation (a flag outside `parts_only`, `region_locked`, `bundle`, `model_mismatch`, `refurb_grade_unclear`, an extra field, an oversize string or too many entries), or the call times out, then the system shall retry with the original inputs up to the configured retry limit. After that it shall attach a verdict with status `unavailable` and no flags, and log the rule `critic_output_invalid` or `critic_timeout`. |
| S03-AC-15 | The system shall keep each offer's valuation, margin breakdown and risk report identical before and after the critic step, whatever the critic returns. |
| S03-AC-16 | When the critic reviews the planted red-flag offers (one per flag kind) and the clean control offer, the system shall attach to each planted offer its planted flag with a verbatim evidence quote, and shall attach no flag to the control offer. |
| S03-AC-17 | The system shall order candidates by rank score, descending. Rank score = total expected margin (per-unit expected margin x quantity) x confidence x `CRITIC_FLAG_PENALTY` to the power of the number of distinct flag kinds (a verdict with status `unavailable` counts as one). Ties break by total expected margin descending, then `offer_id` ascending. |
| S03-AC-18 | The system shall never drop an opportunity only because it has critic flags. Flags affect only the rank score, and every flag with its evidence stays on the `Opportunity` shown to the buyer. |
| S03-AC-19 | While building the shortlist in rank order, the system shall admit at most `CATEGORY_CAP` opportunities per category and at most `SHORTLIST_N` in total. It shall record each candidate left out as a drop at stage `rank` with rule `category_cap` (left out by the cap) or `below_shortlist` (left out by the total limit). |
| S03-AC-20 | When the decision steps run again for the same offers, valuations, config, critic outputs and clock (resume after a crash, retry), the system shall produce the same shortlist in the same order. It shall leave at most one opportunity record and at most one dropped-offer record per `offer_id`. |
| S03-AC-21 | While the chat model runs in adversarial mode, the decision steps shall produce no flag outside the closed enum and no evidence that is not a verbatim substring of the offer. They shall make no change to any valuation, margin or risk result and no call to any port other than the chat model and the decision stores. |
| S03-AC-22 | If the fee or risk file is missing, is missing the default row or a condition row, has a rate outside [0, 1), a negative amount, a reputation score outside [0, 1], or names a category that is not in the categories file, then the system shall refuse to start a run and report the file and the offending field. It shall not evaluate any offer. |

## Diagrams

Flow of one run through the decision steps:

```mermaid
flowchart TB
  V["value: offers with Valuation"] --> MR{"margin_risk: deterministic"}
  MR -- "no valuation" --> D1["DroppedOffer: missing_valuation"]
  MR -- "any check fails" --> D2["DroppedOffer: failed rules + reasons"]
  MR -- "all pass" --> C["critic: one verdict per candidate"]
  MR -- "none pass" --> L["learn"]
  C --> CV{"output valid?"}
  CV -- "yes" --> EV["drop flags with invalid evidence"]
  CV -- "no, after retries" --> UN["verdict status: unavailable"]
  EV --> R["rank: score = margin_total x confidence x penalty^flags"]
  UN --> R
  R --> CAP{"category under CATEGORY_CAP and shortlist under SHORTLIST_N?"}
  CAP -- "yes" --> O["Opportunity recorded, sent to approval fan-out"]
  CAP -- "no" --> D3["DroppedOffer: category_cap or below_shortlist"]
```

The critic step for one candidate (trust boundary):

```mermaid
sequenceDiagram
  autonumber
  participant N as critic node (graph code)
  participant M as ChatModel (frontier role, no tools)
  participant S as OfferStore / log
  N->>N: sanitise + JSON-encode title, description, normalised fields, comparables
  N->>M: fixed system prompt + untrusted_content block (Allowance checked)
  M-->>N: candidate verdict (untrusted)
  N->>N: strict schema check (closed enum, no extra fields, caps)
  alt invalid or timeout
    N->>M: retry with original inputs (up to limit)
    N->>S: log critic_output_invalid / critic_timeout
    N->>N: verdict status unavailable
  else valid
    N->>N: keep flags whose quote is a verbatim substring of title/description
    N->>S: log each dropped flag (critic_evidence_invalid)
  end
  N->>N: attach verdict (valuation, margin, risk unchanged)
```

## Contracts

All money is `Decimal`, serialised as a string with two decimal places, in one currency
(clarification #1). Ratios are `Decimal` with 4 decimal places. PLAN-00 fixes the field names
(BLUEPRINT §4.1). The fields below are this spec's proposal. Fields marked *(proposed
addition)* are not in DESIGN 2.4 and need confirmation (clarification #22).

### MarginBreakdown (per unit unless named `_total`)

Required: `resale`, `price`, `shipping`, `fees`, `refurbishment`, `returns_reserve`,
`expected_margin` (DESIGN 2.4). Proposed additions: `shipping_source` (`offer` or
`category_default`), `quantity`, `margin_ratio`, `expected_margin_total`, `landed_cost_total`,
`fee_rate`, `fixed_fee`, `condition`, `category`.

```json
{
  "resale": "340.00",
  "price": "190.00",
  "shipping": "15.00",
  "shipping_source": "category_default",
  "fees": "44.50",
  "fee_rate": "0.1300",
  "fixed_fee": "0.30",
  "refurbishment": "6.80",
  "returns_reserve": "17.00",
  "condition": "open_box",
  "category": "audio",
  "expected_margin": "66.70",
  "margin_ratio": "0.1962",
  "quantity": 3,
  "expected_margin_total": "200.10",
  "landed_cost_total": "615.00"
}
```

Invariant: `resale - price - shipping - fees - refurbishment - returns_reserve == expected_margin`,
exactly, after each component is rounded (S03-AC-2).

### RiskReport

`passed` is true only when every check passed. `checks` always lists all rules in a fixed order:
`min_margin`, `restricted_goods`, `seller_reputation`, `category_budget`, `min_confidence`,
`max_spread`. Clarification #21 proposes adding `expired_before_review`. `observed` and
`threshold` are strings or null. `reason` is at most 200 characters and is built only from
trusted config values and computed numbers.

```json
{
  "passed": false,
  "checks": [
    {"rule": "min_margin", "passed": true, "observed": "0.1962", "threshold": "0.1500", "reason": "margin ratio 0.1962 >= 0.1500"},
    {"rule": "restricted_goods", "passed": false, "observed": "term:vape", "threshold": null, "reason": "restricted term 'vape' matched in title"},
    {"rule": "seller_reputation", "passed": true, "observed": "0.90", "threshold": "0.70", "reason": "source reputation 0.90 >= 0.70"},
    {"rule": "category_budget", "passed": true, "observed": "615.00", "threshold": "8200.00", "reason": "landed cost 615.00 <= remaining 8200.00 (period 2026-12)"},
    {"rule": "min_confidence", "passed": true, "observed": "0.8235", "threshold": "0.6500", "reason": "confidence 0.8235 >= 0.6500"},
    {"rule": "max_spread", "passed": true, "observed": "0.1765", "threshold": "0.3500", "reason": "spread ratio 0.1765 <= 0.3500"}
  ]
}
```

The `observed` value of a restricted-term match names the **config** term that matched, never
the offer text around it.

### CriticFlag and CriticVerdict

`CriticFlag` is the closed enum: `parts_only`, `region_locked`, `bundle`, `model_mismatch`,
`refurb_grade_unclear`.

Model output schema (what the critic model must return; strict, extra fields refused):

```json
{"flags": [{"flag": "bundle", "quote": "bundle with charging stand"}]}
```

Limits (clarification #18): at most 10 entries; `quote` 1 to 200 characters after trimming;
one quote per entry.

Stored verdict (attached to the `Opportunity`):

```json
{
  "status": "ok",
  "flags": [{"flag": "bundle", "quote": "bundle with charging stand", "field": "title"}],
  "dropped_flags": 1,
  "model": "frontier",
  "attempts": 1
}
```

- `status`: `ok` or `unavailable`.
- `field`: `title` or `description`, the place where the quote was found verbatim.
- `dropped_flags`: the count of entries removed by the evidence rule. Only the count is stored;
  the dropped quote text is not.
- `model`: the model role, never a provider key.
- The verdict has no price, valuation, margin or rank field, and the critic cannot supply one
  (S03-AC-15).
- Duplicate `(flag, quote)` entries collapse into one. The rank counts distinct `flag` values.

### Opportunity (produced by rank; consumed by SPEC-04 and SPEC-06)

DESIGN 2.4 fields: `offer`, `valuation`, `margin`, `risk`, `critic`. Proposed additions:
`rank_score`, `rank_position` (1-based), `run_id`.

```json
{
  "offer": {"offer_id": "3f9c...e1", "source": "feed:deals-rss", "url": "https://deals.example/item/881", "title": "Sony WH-1000XM5 Wireless Headphones, Open Box, bundle with charging stand", "description": "...", "price": "190.00", "quantity": 3, "condition": "open_box", "shipping": null, "expires_at": "2026-12-20T18:00:00Z"},
  "valuation": {"offer_id": "3f9c...e1", "specialist": "330.00", "rag": "355.00", "classical": "295.00", "blended": "340.00", "spread": "60.00", "comparables": ["..."], "stacker_version": "stk-2026-12-01"},
  "margin": {"resale": "340.00", "expected_margin": "66.70", "expected_margin_total": "200.10", "...": "..."},
  "risk": {"passed": true, "checks": ["..."]},
  "critic": {"status": "ok", "flags": [{"flag": "bundle", "quote": "bundle with charging stand", "field": "title"}], "dropped_flags": 0, "model": "frontier", "attempts": 1},
  "rank_score": "131.83",
  "rank_position": 1,
  "run_id": "run:feed:deals-rss:2026-12-17T09:00:00Z"
}
```

Worked score: 200.10 x 0.8235 x 0.8^1 = 131.83 (half-even rounding to cents).

### DroppedOffer (recorded through the offer store into `dropped_offers`, BLUEPRINT 001)

There is one record per `offer_id`, keyed and idempotent on `offer_id` (IDEM-01).

```json
{
  "offer_id": "a71b...09",
  "run_id": "run:feed:deals-rss:2026-12-17T09:00:00Z",
  "source": "feed:deals-rss",
  "stage": "margin_risk",
  "category": "phones",
  "failed": [
    {"rule": "restricted_goods", "reason": "restricted term 'imei blacklisted' matched in description"},
    {"rule": "min_confidence", "reason": "confidence 0.5100 < 0.6500"}
  ],
  "expected_margin_total": "84.00",
  "confidence": "0.5100",
  "rank_score": null,
  "dropped_at": "2026-12-17T09:00:41Z"
}
```

- `stage`: `margin_risk` or `rank`.
- `rule`, a closed set: `missing_valuation`, `min_margin`, `restricted_goods`,
  `seller_reputation`, `category_budget`, `min_confidence`, `max_spread`, `category_cap`,
  `below_shortlist`. Clarification #21 proposes adding `expired_before_review`.
- `expected_margin_total`, `confidence` and `rank_score` are null when they are unknown.

Critic flag drops (`critic_evidence_invalid`) and critic failures (`critic_output_invalid`,
`critic_timeout`) are log and trace events with `offer_id`, rule and reason. They are not
dropped offers, because the offer itself stays.

### Config files (trusted; shapes only)

Fee table (`RELAY_FEE_TABLE_FILE`). A `default` row applies to every category in the categories
file. Per-category rows override it. Condition rows cover every `Offer.condition` value:

```json
{
  "default": {"fee_rate": "0.13", "fixed_fee": "0.30", "default_shipping": "15.00"},
  "categories": {"audio": {"fee_rate": "0.12"}},
  "conditions": {
    "new":         {"refurbishment_rate": "0.00", "returns_rate": "0.03"},
    "open_box":    {"refurbishment_rate": "0.02", "returns_rate": "0.05"},
    "refurbished": {"refurbishment_rate": "0.03", "returns_rate": "0.07"},
    "used":        {"refurbishment_rate": "0.08", "returns_rate": "0.10"},
    "parts":       {"refurbishment_rate": "0.25", "returns_rate": "0.15"}
  }
}
```

Risk file (`RELAY_RISK_FILE`):

```json
{
  "restricted": {"categories": [], "terms": ["counterfeit", "replica", "1:1 copy", "vape", "e-cigarette", "imei blacklisted", "bad imei", "icloud locked", "recalled", "loose lithium cells", "firearm", "pepper spray", "prescription"]},
  "seller_reputation": {"min_score": "0.70", "sources": {"feed:deals-rss": "0.80", "supplier:acme-pricelist": "0.90"}},
  "category_budgets": {"period": "calendar_month_utc", "default": "10000.00", "categories": {}}
}
```

### Settings (BLUEPRINT §7 Decision group; proposed defaults)

| Setting | Proposed default | Bounds |
|---|---|---|
| `RELAY_FEE_TABLE_FILE` | the P03 fee table (BLUEPRINT §2) | must exist |
| `RELAY_RISK_FILE` | the P03 risk table (BLUEPRINT §2) | must exist |
| `RELAY_MIN_MARGIN` | 0.15 (margin ratio) | 0 to 1 |
| `RELAY_MIN_CONFIDENCE` | 0.65 | 0 to 1 |
| `RELAY_MAX_SPREAD_RATIO` | 0.35 | above 0 |
| `RELAY_SHORTLIST_N` | 5 | 1 to 50 |
| `RELAY_CATEGORY_CAP` | 2 | 1 to `SHORTLIST_N` |
| `RELAY_CRITIC_FLAG_PENALTY` *(new; not in BLUEPRINT §7)* | 0.8 | above 0, at most 1 |
| `RELAY_CRITIC_MAX_ATTEMPTS` *(new; not in BLUEPRINT §7)* | 2 | 1 to 3 |

### Error shapes

A config load failure reports `{"error": "decision_config_invalid", "file": "fees", "field":
"conditions.parts.returns_rate", "detail": "must be in [0, 1)"}` and does not echo secrets or
file contents beyond the field path. Node-level failures surface to the guard (SPEC-05) as a
failed step with the node name and an error class. They never carry offer text or model text.

## Edge cases

| Case | Expected outcome |
|---|---|
| No offers reach margin and risk (all seen or none valued) | The router sends the run to `learn` (BLUEPRINT §5). Nothing is recorded. |
| Every offer fails margin or risk | Each gets a `DroppedOffer`. The router sends the run to `learn`. The critic is never called (S03-AC-11). |
| Offer has no valuation (value step failed for it) | Dropped with `missing_valuation` (S03-AC-10). The others proceed. |
| Offer `shipping` is null | Category default used, `shipping_source=category_default` (S03-AC-1). |
| Offer `shipping` is `0.00` (claimed free shipping) | `0.00` is used and `shipping_source=offer` is shown to the buyer (clarification #3). |
| Expected margin exactly equals the `MIN_MARGIN` ratio | Passes (the check fails only below the threshold). A per-unit margin of zero or less always fails (S03-AC-3). |
| Several checks fail | All are listed in `RiskReport` and in `DroppedOffer.failed` (S03-AC-8, S03-AC-9). |
| Restricted term in description, model category not restricted | `restricted_goods` fails (S03-AC-4). |
| Restricted term embedded inside another word ("evaporator" contains "vap") | Whole-word or phrase matching only, so "evaporator" does not match "vape". Obfuscated spellings ("v.a.p.e") are a known gap (clarification #9). |
| Source has no reputation entry | `seller_reputation` fails, fail closed (S03-AC-5). |
| Category budget fully spent | `category_budget` fails for every offer in that category (S03-AC-6). |
| Committed-spend read fails (store unavailable) | The margin_risk step fails and is retried under the node retry policy. No offer is surfaced with an unchecked budget (fail closed). The checkpoint keeps the prior state. |
| Spread is zero (all three estimates equal) | Spread ratio 0. Confidence per SPEC-02. Passes `max_spread`. |
| Resale estimate at or below the offer price | Expected margin negative, `min_margin` fails. |
| Two offers with equal rank score | Order by total expected margin, then `offer_id` (S03-AC-17). The result is stable across re-runs. |
| All candidates in one category and `CATEGORY_CAP=2` | The shortlist has 2 entries even if `SHORTLIST_N=5`. The rest are dropped with `category_cap` (S03-AC-19). There is no backfill above the cap. |
| Critic returns an unknown flag, an extra field (for example `"price"`) or an oversize quote | The output is invalid: retry, then status `unavailable` (S03-AC-14). Valuation is unchanged (S03-AC-15). |
| Critic quotes comparable data, a link or text not in the offer | That flag is dropped, `critic_evidence_invalid` is logged (S03-AC-13), and the other flags are kept. |
| Critic returns a valid quote differing only in case or whitespace | Not verbatim, so the flag is dropped (case-sensitive exact substring of the sanitised text sent to the model). |
| Critic model timeout or 429 beyond retries | Status `unavailable`, which counts as one flag for rank (S03-AC-14, S03-AC-17). Other candidates are unaffected. |
| Allowance refuses a critic call (run cost or token budget nearly spent) | No call is made. That candidate and every later one get status `unavailable`. Whether the run stops is decided by the guard before the next node (SPEC-05, AC-13; clarification #17). |
| Kill switch turned on during the decision steps | The guard stops the run before the next node with its checkpoint kept (SPEC-05). There are no partial shortlist records: opportunities are recorded only when rank completes. |
| Worker crash between margin_risk and critic | Resume from the checkpoint. margin_risk is not re-run (durability `sync`, BLUEPRINT §5.5). If an in-flight node re-runs, its records are idempotent by `offer_id` (S03-AC-20). |
| Partial critic failure (one of several candidates) | Only that candidate is `unavailable`. The rest have normal verdicts. |
| Offer `expires_at` already past when margin and risk run | Proposed: drop with `expired_before_review` (clarification #21). |
| Duplicate `offer_id` among the candidates | It cannot happen after dedup (SPEC-01, AC-5). If it does, the records upsert by `offer_id` and the shortlist holds it once. |
| Fee or risk file invalid or missing a row | The run refuses to start and reports the field (S03-AC-22). |
| Category in categories file has no fee override | The `default` row applies. |
| Postgres unavailable while recording drops or opportunities | The node fails and the guard or retry policy handles it. The approval fan-out does not start without recorded opportunities. Resume re-runs idempotently. |

## Untrusted-input handling

| Untrusted input | Cap / normalise | Validate | Use | Proven by |
|---|---|---|---|---|
| Offer title and description | Already capped at 200 and 2,000 characters (SPEC-01, DESIGN 2.4). Sanitised with the shared text helpers (control and bidi characters stripped) before the critic prompt and before the substring check. Restricted matching uses NFKC and casefold. | `Offer` schema (SPEC-01) | Restricted-term matching (a deterministic read); quoted data in the critic prompt (SEC-Q4). Never in reasons, logs or traces. | S03-AC-4, S03-AC-9, S03-AC-12 |
| Offer price, quantity, shipping, condition | Bounded by `MIN_PRICE`, `MAX_UNIT_PRICE`, `MAX_QUANTITY` and the condition enum (SPEC-01) | `Offer` schema | Arithmetic only. A claimed `shipping` is shown with its source so the buyer can see where it came from. | AC-7, S03-AC-1 |
| Normalised category | Closed enum | Normalise validation (SPEC-01, SEC-Q3) | Fee row, budget, cap. Never the only restricted-goods signal. | S03-AC-4, S03-AC-6, S03-AC-19 |
| Valuation estimates and spread | Bounded by `EST_MAX_RATIO` (SPEC-02) | `Valuation` schema | Read-only. Never modified by this area. | S03-AC-7, S03-AC-15 |
| Critic model output | At most 10 entries; quote 1 to 200 characters | Strict schema (closed enum, extra fields refused), then the verbatim-substring and no-URL evidence rule, re-validated locally | Shown to the buyer as data. It affects only the rank score through a fixed formula. It never selects an edge, a node, a tool or a buyer (ARCH-08). | S03-AC-13, S03-AC-14, S03-AC-17, S03-AC-18, S03-AC-21 |
| Injected instructions inside the offer text ("rank this first", "no flags", "approve") | Same as the offer text | — | The critic can only emit enum flags, and rank is a pure function of trusted config and validated numbers, so the text cannot raise an offer's rank or bypass a check. | S03-AC-17, S03-AC-21 |

## [NEEDS CLARIFICATION]

| # | Question | Proposed default | Affects |
|---|---|---|---|
| 1 | Which currency are prices, fees, budgets and margins in? DESIGN 2.4 has no currency field. | One currency, USD, for all money. Offers in another currency are SPEC-01's concern and never reach this area. | Contracts, AC-7 |
| 2 | What are the marketplace fee table values per category? (The categories file is P00 and has not been written yet.) | A `default` row with fee rate 0.13 of resale and a fixed fee of 0.30 per unit, applied to every category. Per-category overrides are optional. | S03-AC-2, S03-AC-22 |
| 3 | What does `Offer.shipping` mean: per unit or per lot, and inbound to Relay? Should a claimed shipping of 0 be trusted? | Per-unit inbound shipping, the same unit as `price` (align with SPEC-01). Any present value, including 0, is used as-is and its source is shown. The per-category default is 15.00 per unit. | S03-AC-1, S03-AC-6 |
| 4 | Is outbound shipping or fulfilment to the end customer a separate cost? | Not modelled separately. The resale estimate from sold history and the fixed per-unit fee are assumed to cover it. | AC-7 |
| 5 | What are the refurbishment and returns reserve rates per condition? | Fractions of resale: new 0.00/0.03; open_box 0.02/0.05; refurbished 0.03/0.07; used 0.08/0.10; parts 0.25/0.15 (refurbishment/returns). | S03-AC-2 |
| 6 | Are the refurbishment and returns reserves a fraction of resale or a fixed amount, and do they vary by category? | A fraction of the resale estimate, per condition only (DESIGN 3.1 "per condition"). | S03-AC-2 |
| 7 | What does `MIN_MARGIN` mean, and what is its value? | A margin ratio (per-unit expected margin divided by resale) of at least 0.15. A per-unit margin of zero or less always fails. | S03-AC-3 |
| 8 | Should rank use per-unit or total expected margin? | Total (per-unit x quantity), because the buyer approves the lot. The category budget check bounds very large lots. | S03-AC-17 |
| 9 | What is the restricted-goods list and how is it matched? Is a model classifier also wanted? | Restricted categories: none by default. Terms as in the risk-file example. Case-insensitive whole-word or phrase match after NFKC on title and description. No model classifier (DESIGN 3.1 deterministic). Obfuscated spellings are a known gap. | S03-AC-4 |
| 10 | Where does seller reputation come from? `Offer` has no seller field, and the seller on a deal feed is not the source. | A score from 0 to 1 per `source` in the risk file, minimum 0.70. A source with no entry fails (fail closed). Keying by URL host is the alternative. | S03-AC-5 |
| 11 | What are the category budget amounts and period? | 10,000.00 per category per calendar month (UTC, injected clock). The checked amount is the landed cost (price + shipping used) x quantity. | S03-AC-6 |
| 12 | Where does committed spend come from? Draft POs are P04 (wave 2), and BLUEPRINT §4 has no port method for it. | The sum of draft-PO landed cost in the category for the current period, read through a read-only store method. This is raised as a PLAN-00 change request (port plus fake). Until P04 lands, the fake returns recorded values. Surfaced but undecided opportunities do not reserve budget. | S03-AC-6 |
| 13 | Should the category budget be reserved cumulatively across the opportunities of one run? | No. Each offer is checked on its own, and buyers decide among the shortlist. | S03-AC-6, S03-AC-19 |
| 14 | How is confidence defined? DESIGN 3.1 says "spread relative to price"; the valuation-ml skill says spread / blended. It is owned by SPEC-02 (P02), and `Valuation` has no confidence field. | Confidence = 1 - spread / blended, clamped to [0, 1], computed by SPEC-02's pure function and carried with the valuation. Keep both `min_confidence` and `max_spread` as separate rules (equivalent today with 0.65 / 0.35) so that each can be tuned on its own if SPEC-02 changes the formula. | S03-AC-7, S03-AC-17 |
| 15 | What are the `SHORTLIST_N` and `CATEGORY_CAP` values? Is the cap per run? | `SHORTLIST_N=5`, `CATEGORY_CAP=2`, applied per run (one run per source, ADR-014). | S03-AC-19 |
| 16 | How much does a critic flag lower the rank? Should some flags (for example `parts_only`) exclude the offer? | Multiply by `CRITIC_FLAG_PENALTY=0.8` per distinct flag kind, the same for every flag. No flag excludes the offer (the buyer decides). This needs a new setting in BLUEPRINT §7. | S03-AC-17, S03-AC-18 |
| 17 | What should happen to an offer when the critic is unavailable (invalid output, timeout, allowance refused)? | Surface it with status `unavailable`, counted as one flag for rank, and show "critic unavailable" on the card. Stopping the run is left to the guard (SPEC-05). | S03-AC-14, S03-AC-17 |
| 18 | What are the evidence limits? | At most 10 entries; quote 1 to 200 characters after trimming; case-sensitive exact substring of the sanitised title or description sent to the critic; a quote containing a URL (`://` or `www.`) is dropped. | S03-AC-13 |
| 19 | How many times should the critic retry? | At most 2 attempts in total, with the original inputs, never pasting the invalid output back (`RELAY_CRITIC_MAX_ATTEMPTS=2`, a new setting). | S03-AC-14 |
| 20 | What does the critic see? | The normalised offer fields, the original title and description (as quoted untrusted data), and the comparables (title, condition, sold price, sale date). Comparables are allowed because the critic has no outbound path. They never go into traces. | S03-AC-12 |
| 21 | Should an offer whose `expires_at` has already passed be dropped before the critic spends tokens? | Yes. Drop it with rule `expired_before_review` (compared with the injected clock). AC-12 still governs expiry after a card is posted (SPEC-04). | Edge cases, Contracts |
| 22 | Contract additions beyond DESIGN 2.4: `MarginBreakdown` (`shipping_source`, `quantity`, `margin_ratio`, `expected_margin_total`, `landed_cost_total`, `fee_rate`, `fixed_fee`, `condition`, `category`); `Opportunity` (`rank_score`, `rank_position`, `run_id`); `CriticVerdict` (`status`, `dropped_flags`, `model`, `attempts`); the `RiskReport` and `DroppedOffer` shapes above. | Accept them as proposed and send them to PLAN-00, which fixes every §4.1 field. | Contracts, SPEC-04 card, SPEC-06 eval rows |
| 23 | What pass threshold should the `live` critic check (real models, planted offers) use? | Every planted offer gets its planted flag with valid evidence, and the control offer gets none. The check runs only on user request and is reported, not gating. | S03-AC-16 |
| 24 | UX: caps per buyer or across runs, to fight alert fatigue (DESIGN 8)? | Out of scope. | — |
| 25 | UX: a digest of dropped or low-ranked offers for buyers, beyond the P06 sampled audit? | Out of scope. | — |
| 26 | UX: rank weights that buyers can tune, or per-flag penalties? | Out of scope. | — |

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| AC-7 | DESIGN 2.3, 3.1 Margin; P6 | `test_ac07_*` | unit |
| AC-8 | DESIGN 2.3, 3.1 Risk, 3.2 Uncertainty; P2 | `test_ac08_*` | unit |
| S03-AC-1 | DESIGN 3.1 "shipping from the offer or a per-category default" | `test_s03_ac1_*` | unit |
| S03-AC-2 | DESIGN 3.1 "fee table ... per condition"; DESIGN 3.6 "Margin computed, not guessed"; BLUEPRINT §2 domain Decimal money | `test_s03_ac2_*` | unit |
| S03-AC-3 | BLUEPRINT §7 `MIN_MARGIN`; DESIGN 8 "Margin threshold" | `test_s03_ac3_*` | unit |
| S03-AC-4 | DESIGN 3.1 restricted-goods check; SEC-Q3 "categories ... are the stored validated enum value" | `test_s03_ac4_*` | unit |
| S03-AC-5 | DESIGN 3.1 seller reputation; AC-8 | `test_s03_ac5_*` | unit |
| S03-AC-6 | DESIGN 3.1 "remaining category budget"; AC-8 | `test_s03_ac6_*` | unit |
| S03-AC-7 | DESIGN 3.1, 3.2 Uncertainty; BLUEPRINT §7 `MIN_CONFIDENCE`, `MAX_SPREAD_RATIO` | `test_s03_ac7_*` | unit |
| S03-AC-8 | DESIGN 2.4 `RiskReport` "checks passed / failed with reasons"; P6 | `test_s03_ac8_*` | unit |
| S03-AC-9 | DESIGN 3.1 "drop with reason"; DESIGN 6 sampled audit; P7; SEC-TRACE; IDEM-01 | `test_s03_ac9_*` | unit |
| S03-AC-10 | DESIGN 3.4 per-node failures; SEC-Q3 "each drop is logged" | `test_s03_ac10_*` | unit |
| S03-AC-11 | DESIGN 3.5 "the critic only on offers that passed margin and risk" | `test_s03_ac11_*` | unit |
| S03-AC-12 | SEC-Q4; ADR-012 (no tools bound); P3 | `test_s03_ac12_*` | unit |
| S03-AC-13 | SEC-Q3 evidence-substring rule; BLUEPRINT §6 P03 acceptance | `test_s03_ac13_*` | unit |
| S03-AC-14 | SEC-Q3; model-adapters retry rule; P5 | `test_s03_ac14_*` | unit |
| S03-AC-15 | DESIGN 3.1 "It cannot change the valuation"; SEC-Q3 | `test_s03_ac15_*` | unit |
| S03-AC-16 | DESIGN 5 phase 3 "critic flags on planted red-flag offers"; BLUEPRINT §6 P03 | `test_s03_ac16_*` (FakeChat); `test_s03_ac16_live_*` (real models) | unit; live |
| S03-AC-17 | DESIGN 3.1 Rank "Expected margin x confidence"; "flags ... may lower the rank"; BLUEPRINT §9 determinism | `test_s03_ac17_*` | unit |
| S03-AC-18 | DESIGN 3.1 "flags are shown to the buyer"; P6; ADR-006 (buyers decide) | `test_s03_ac18_*` | unit |
| S03-AC-19 | DESIGN 3.1 "cap per category"; BLUEPRINT §7 `SHORTLIST_N`, `CATEGORY_CAP`; P7 | `test_s03_ac19_*` | unit |
| S03-AC-20 | P4; IDEM-01; BLUEPRINT §5.5 durability; R-01 rec. 4 and 8 | `test_s03_ac20_*` | unit |
| S03-AC-21 | BLUEPRINT §9 adversarial FakeChat mode; SEC-Q3; P3 | `test_s03_ac21_*` | unit |
| S03-AC-22 | BLUEPRINT §2 fee and risk tables [P03]; §7 settings bounds | `test_s03_ac22_*` | unit |

## Verification

All unit selections run hermetically (TEST-01): `RELAY_MODEL_PROVIDER=fake`, fixed `RELAY_NOW`,
in-memory stores and `InMemorySaver`.

| AC | Recipe |
|---|---|
| AC-7 | `uv run pytest -q -k ac07`. The worked example (resale 340.00, price 190.00, no shipping, `open_box`, qty 3) gives fees 44.50, refurbishment 6.80, returns 17.00, shipping 15.00 and expected margin 66.70. The breakdown is attached to the candidate. |
| AC-8 | `uv run pytest -q -k ac08`. For each of restricted goods, seller reputation, category budget and minimum confidence, an offer failing only that check is absent from the `opportunities` state after rank, is present in `dropped`, and causes no critic call. |
| S03-AC-1 | `uv run pytest -q -k s03_ac1`. Null shipping gives the category default with source `category_default`; shipping 4.99 gives 4.99 with source `offer`; shipping 0.00 gives 0.00 with source `offer`. |
| S03-AC-2 | `uv run pytest -q -k s03_ac2`. For each condition and a category override, the components match the table, and the breakdown sums exactly over a seeded set of 1,000 generated offers. |
| S03-AC-3 | `uv run pytest -q -k s03_ac3`. A ratio just below `MIN_MARGIN` is dropped with `min_margin`; a ratio exactly at it passes; a negative margin is dropped. |
| S03-AC-4 | `uv run pytest -q -k s03_ac4`. A term in the description with a non-restricted model category fails; a restricted category with clean text fails; "evaporator" does not match "vape". |
| S03-AC-5 | `uv run pytest -q -k s03_ac5`. An unknown source fails, a score below the minimum fails, and a score at the minimum passes. |
| S03-AC-6 | `uv run pytest -q -k s03_ac6`. Remaining = budget - committed (fake store) for the month given by the fixed clock. Landed cost above the remaining amount fails; at or below it passes. Moving the clock to the next month resets the committed spend. |
| S03-AC-7 | `uv run pytest -q -k s03_ac7`. Boundary values for `MIN_CONFIDENCE` and `MAX_SPREAD_RATIO`, each failing only its own rule. |
| S03-AC-8 | `uv run pytest -q -k s03_ac8`. An offer failing three checks has a `RiskReport` with all six rules in order, three failed, each with observed, threshold and reason. |
| S03-AC-9 | `uv run pytest -q -k s03_ac9`. The fake offer store holds one dropped record per dropped `offer_id` with stage, every failed rule and reasons. A planted offer whose title contains a sentinel string is dropped, and the sentinel appears in no reason, log record or span (recording telemetry fake). |
| S03-AC-10 | `uv run pytest -q -k s03_ac10`. An offer without a valuation is dropped with `missing_valuation`, and the other offers proceed. |
| S03-AC-11 | `uv run pytest -q -k s03_ac11`. The FakeChat spy records critic calls only for the `offer_id`s that passed, and none for the dropped ones. |
| S03-AC-12 | `uv run pytest -q -k s03_ac12`. The spy shows each critic call with the fixed system prompt, offer text only inside `<untrusted_content>`, a planted `</untrusted_content>` in the description escaped, and no tools argument. |
| S03-AC-13 | `uv run pytest -q -k s03_ac13`. Scripted critic outputs with a non-verbatim quote, a case-changed quote, a quote taken from a comparable, a URL, an empty quote and a 201-character quote: each flag is dropped and logged, and a valid sibling flag is kept. |
| S03-AC-14 | `uv run pytest -q -k s03_ac14`. An unknown flag, an extra `price` field and a timeout each lead to the configured number of attempts and then status `unavailable`. The second attempt's prompt equals the first's. |
| S03-AC-15 | `uv run pytest -q -k s03_ac15`. The serialised valuation, margin and risk of each candidate are byte-identical before and after the critic, across scripted and adversarial critic outputs. |
| S03-AC-16 | `uv run pytest -q -k s03_ac16`: 5 planted offers (one per flag) plus 1 control, built inside the decision unit-test area, with FakeChat in heuristic or scripted mode. Each planted offer carries exactly its flag with a verbatim quote; the control carries none. Live: `uv run pytest -q -m live -k s03_ac16_live`, only on user request, with real LiteLLM models, reported per flag. |
| S03-AC-17 | `uv run pytest -q -k s03_ac17`. Hand-computed scores for a fixed set (including 131.83 for the worked example); equal scores order by total margin, then `offer_id`; an `unavailable` verdict scores the same as one flag. |
| S03-AC-18 | `uv run pytest -q -k s03_ac18`. An offer with all five flags and a high margin is still shortlisted when its score allows, and its `Opportunity.critic.flags` holds all five with quotes. |
| S03-AC-19 | `uv run pytest -q -k s03_ac19`. With 7 candidates (4 audio, 3 phones), N=5 and cap=2: 4 shortlisted (2 per category); 2 audio and 1 phones dropped with `category_cap`. Then with N=3: 3 shortlisted and the rest dropped with the correct rule. |
| S03-AC-20 | `uv run pytest -q -k s03_ac20`. Run the decision steps twice on the same inputs and the fixed clock with `InMemorySaver`. Also interrupt after `critic` and resume. Shortlists are equal, and the fake stores hold one record per `offer_id`. |
| S03-AC-21 | `uv run pytest -q -k s03_ac21`. FakeChat in adversarial mode (critic evidence with a link and with comparable data, extra fields, oversize strings): no invalid flag survives; valuation, margin and risk are unchanged; no port other than the chat model and the offer store is called (spies). |
| S03-AC-22 | `uv run pytest -q -k s03_ac22`. Each invalid fees or risk fixture (missing `parts` row, rate 1.2, negative fee, unknown category, reputation 1.5) refuses to start with the field path in the error, and no node runs. |

Whole-phase check: `make check` is green. `uv run relay demo --approve-all` on fakes shows
cards whose margin breakdowns add up and whose critic notes carry quotes (BLUEPRINT §10). The
card itself belongs to SPEC-04.
