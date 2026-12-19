# SPEC-02: Valuation ensemble (specialist, RAG comparables, classical, stacker)
Status: approved
Area: valuation
Phases: P02
Owns: AC-6, S02-AC-1..S02-AC-32   Depends on: PLAN-00 (shared contracts BLUEPRINT §4.1, ports §4 incl. `StackerStore.list_versions` / `activate`, fakes, migration runner, settings §7), SPEC-01 (AC-5, the `NormalisedOffer` incl. `release_year`), SPEC-05 (AC-13, guard, `Usage.refused` conversion, node retry and resume), SPEC-06 (calls `StackerStore` for refit and rollback; owns `stacker_activations`), ADR-004, ADR-007, ADR-008, ADR-009, ADR-010, ADR-012, ADR-013, ADR-014, ADR-015

## Context

Consumers of this area's outputs: SPEC-03 (blended and confidence for AC-7, AC-8 and rank),
SPEC-04 (estimates and comparables on the approval card, P6), SPEC-06 (stacker fit, versioning,
`list_versions` and `activate` reused by the monthly refit and rollback; valuation metrics in the
eval report; the synthetic generator reused for synthetic realised prices).

Step 5 of the sourcing graph (DESIGN §3.1) turns each new, normalised offer into a resale
estimate with evidence and uncertainty. DESIGN §3.2 fixes the shape: three estimators (the
pricing LoRA specialist, a frontier model reasoning over 5 comparables retrieved from Relay's own
sold history, and an XGBoost classical pricer), combined by a per-category non-negative stacker
whose weights are learned and versioned (ADR-004), with the spread of the three estimates as
uncertainty. Comparables come only from Relay's own sold history, which for this project is
synthetic and seeded (ADR-007), stored in the same Postgres with pgvector (ADR-008). The private
sold history must never reach the scout (DESIGN §2.5, §3.3).

The specialist is the user's adapter factory, reached through its gateway `POST /v1/predict`
with `domain_id=pricing` and Modal proxy auth (ADR-015, superseding the vLLM part of ADR-009).
The gateway fixes the adapter and decoding, builds its own prompt from five capped fields,
validates the number and, when the adapter is unavailable (cold starts take 138-403 s), diverts
to its own fallback. Only an answer from the adapter itself counts as a specialist estimate; a
gateway input rejection of one offer's request drops only that offer, while engine and
infrastructure failures are outages (ADR-015 as amended, CLARIFICATIONS D5).
The adapter was trained on crawl-time (about 2023) Amazon Appliances list prices, not Relay's
resale prices; the stacker learns the specialist's weight per category from Relay's own history,
so a domain mismatch shows up as a low weight rather than a bad blend (ADR-015).

DESIGN §5 phase 2 and BLUEPRINT §6 (P02) set the acceptance bar: AC-6; MAE ± 95% CI per
category on a frozen holdout; the stacker at least as good as the best single model; estimate
bounds (SEC-Q3). DESIGN §6 adds calibration (does a larger spread mean a larger error?).

This spec covers: the synthetic sold history, the frozen holdout definition, comparables search,
the three estimators (including the factory-gateway specialist), the stacker (fit, versioning,
listing, activation, apply), spread and confidence, estimate bounds, the `valuation-mcp` server,
the value node, the valuation metrics, and the `relay synth` and `relay train` commands
(BLUEPRINT §2.1).

## Goals / Non-goals

**Goals**
- G1. Every new offer that reaches the value node gets a `Valuation` with all three estimates,
  the blended estimate, spread, confidence, the comparables and the `stacker_version` used
  (AC-6, P6), or is recorded as dropped with a reason; an estimator outage stops the run
  resumably instead of dropping offers (ADR-015, CLARIFICATIONS X15); a gateway input rejection
  drops only that offer as `specialist_rejected` (S02-AC-32, D5).
- G2. Every model and gateway output in this area is validated, range-checked and bounded before
  use (SEC-Q3); a compromised model cannot inflate an estimate past the bound or cite sold items
  it was not given; a gateway fallback is never mistaken for a specialist estimate.
- G3. The stacker is fitted per category on data none of the estimators trained on, versioned,
  listed and activated atomically, and measured against each single model on a holdout frozen
  before training (ADR-004, P8, CLARIFICATIONS X13).
- G4. Synthesis, training, fitting and evaluation are deterministic for a given seed.
- G5. All of it runs hermetically with fakes (default `RELAY_MODEL_PROVIDER=fake`,
  `RELAY_SPECIALIST_PROVIDER=fake`); real Anthropic/OpenAI models via LiteLLM (default provider
  Anthropic, CLARIFICATIONS U2) and the real factory gateway are opt-in behind settings and
  exercised only by `live` tests on user request (ADR-009, ADR-015).

**Non-goals**
- Training, fine-tuning or serving the pricing adapter, and any direct vLLM access or LoRA
  serving in this repo: the adapter factory owns them (ADR-015).
- The monthly refit schedule, realised-sale feedback, the activation history table and the full
  eval report: SPEC-06 (BLUEPRINT P06). This spec provides the fit, versioning, listing,
  activation and metrics they reuse.
- Margin, risk thresholds and ranking: SPEC-03 (AC-7, AC-8). This spec computes spread and
  confidence; SPEC-03 applies `RELAY_MIN_CONFIDENCE` (`MAX_SPREAD_RATIO` is removed,
  CLARIFICATIONS X3).
- Importing a real sold history; the pet project uses a synthetic one (ADR-007).
- Exposing `valuation-mcp` to buyers' own assistants: a deployment concern for the P06 deploy
  notes. Locally it is a stdio child of the worker (ADR-010).
- Valuations with fewer than three estimates ("degraded" blends): AC-6 requires all three.
- Hyperparameter search against the holdout.
- UX (out of scope by Gate 1): an uncertainty band on the approval card, a per-category
  valuation dashboard or drift monitor, a gateway warm-up step.

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| Normalised offer (title, category, brand, condition, summary, details, release_year) | normalise node (SPEC-01), derived from feed text through the scout and normalise models | untrusted | Re-validated at every boundary (value node, each `valuation-mcp` tool handler): caps, category in the closed enum, condition enum, `release_year` integer or null. Placed in frontier-model prompts only per SEC-Q4; sent to the factory gateway only as the five sanitised, capped fields of S02-AC-25. Never selects a tool, edge or SQL fragment. |
| Offer price, quantity, `offer_id` | `Offer` in run state (SPEC-01, schema-validated) | untrusted | Used only for estimate bounds and as keys; price is not shown to any estimator (neither the RAG prompt nor the gateway fields). |
| Synth seed, synth size, category list, holdout definition | `RELAY_SEED`, settings, closed category enum (P00 categories file), frozen holdout definition (P02) | trusted | Read by `relay synth` / `relay train` from config; holdout definition content-hashed and stamped on outputs. |
| Sold history rows and their embeddings | `sold_history` table (synthetic, ADR-007) | trusted-private | Read only by `valuation-mcp` (DB role `relay_valuation`, read-only) and by `relay train`. Never sent to the scout or to the factory gateway. Prices never written to traces or logs (SEC-TRACE). |
| Comparables returned for an offer | `valuation-mcp` `comparables` tool | trusted-private | Sent to the frontier model (third-party provider) inside the RAG prompt, to the run state and the card (SPEC-04). Never sent to the factory gateway. |
| Stacker weights and versions | `stacker_versions` table | trusted-private | Read by the value node through the stacker store; written only by `relay train` and by SPEC-06 refit and rollback through the same store. |
| Classical model artifact | produced by `relay train` in the gitignored artifacts area | trusted-private | Loaded by `valuation-mcp` only from the local trusted location, never from a URL or a model output; never a pickle. |
| Factory gateway URL | `RELAY_FACTORY_GATEWAY_URL` setting | trusted | The only origin the specialist call and the proxy credentials go to (S02-AC-29). |
| Factory proxy key and secret | `RELAY_FACTORY_PROXY_KEY`, `RELAY_FACTORY_PROXY_SECRET` (SecretStr) | trusted | Held only by `valuation-mcp` settings, passed through its explicit child env allow-list; sent only as the Modal proxy headers to the configured origin; never in logs, traces, errors or tool results (SEC-SECRET). |
| Factory gateway response (`result_kind`, `value`, `reason_code`, ...) | adapter-factory gateway (or the fake specialist) | untrusted | Strict schema; only `result_kind == "adapter"` with a whole-dollar value in range is an estimate; a gateway input rejection drops only that offer as `specialist_rejected` (S02-AC-32); every other outcome is unavailable (S02-AC-26). Then bounded (S02-AC-10). |
| Frontier-model RAG output (price + cited ids) | `RELAY_FRONTIER_MODEL` via the chat-model port | untrusted | Schema-validated with extra fields forbidden; cited ids filtered to the given set; price bounded (S02-AC-8..10). |
| Embedding vectors | `RELAY_EMBED_MODEL` via the embedder port (or the hashing fake) | untrusted | Width must equal `RELAY_EMBED_DIMS` and the sold-history index width; values finite (S02-AC-6). |
| `valuation-mcp` tool arguments | any MCP client (today only the worker) | untrusted | Validated inside each handler; structured errors without internals (S02-AC-20). |
| Budget allowance | run budget (SPEC-05) | trusted-private | Checked before each model call (S02-AC-18). |
| Activation actor and reason | OS user of `relay train` / `relay refit` (SPEC-06) | trusted | Stamped on the activated version (S02-AC-30). |
| Clock | injected `now` (`RELAY_NOW` in tests) | trusted | Comparables cutoff, `valued_at`, `fitted_at`, `activated_at`; never read directly. |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| AC-6 | The system shall value each new offer with the specialist adapter, RAG comparables and the classical model, and combine them with the current stacker weights. |
| S02-AC-1 | When `relay synth` runs, the system shall generate the synthetic sold history from the seed and size in the frozen holdout definition, covering every category of the closed category enum except `other`, such that two runs with the same seed and size produce byte-identical rows and the same content hash. |
| S02-AC-2 | The system shall assign each sold-history row to the train, validation or holdout slice only by its sale date against the split dates of the frozen holdout definition, train the classical pricer only on train rows, fit the stacker only on validation rows and use holdout rows only for evaluation. |
| S02-AC-3 | If the holdout definition is missing or fails validation (including a category list that differs from the closed category enum without `other`), then `relay train` shall refuse to run and exit 1; otherwise the system shall stamp the definition's sha256 on every stacker version and every valuation metrics report it produces. |
| S02-AC-4 | When an offer is valued, the system shall retrieve `RELAY_COMPARABLES_K` comparables (default 5) from the sold history ordered by cosine similarity of embeddings, restricted to the offer's category and to items sold before the valuation time; when that category has fewer than k such rows, the system shall fill the remaining slots from other categories by similarity, each comparable carrying its own category. |
| S02-AC-5 | When estimates are produced for a sold-history row during stacker fitting or holdout evaluation, the system shall draw that row's comparables only from rows sold strictly before its sale date and never include the row itself. |
| S02-AC-6 | If an embedding's width differs from `RELAY_EMBED_DIMS`, or the configured embedding model or width differs from the one recorded for the sold-history index, then the system shall refuse the comparables search (and `valuation-mcp` shall refuse to start on a mismatch it detects at startup) without returning results. |
| S02-AC-7 | Where `RELAY_SPECIALIST_PROVIDER=factory`, the system shall obtain the specialist estimate only from the adapter-factory gateway as specified by S02-AC-25..S02-AC-29; where it is `fake` (the default), the system shall obtain it from the deterministic fake specialist and make no network call. |
| S02-AC-8 | If the frontier model's valuation output cites a comparable id that was not among the comparables given to it, then the system shall remove that id from the cited set and log the removal with `offer_id` and reason, so that the stored cited set is always a subset of the given comparable ids. |
| S02-AC-9 | If the frontier model's valuation output fails schema validation (extra fields, missing or non-numeric price, more cited ids than comparables given) or has no cited id left after S02-AC-8, then the system shall retry at most once with the original inputs and, if it fails again, not value that offer and record it as dropped with reason `rag_invalid` (or `rag_no_valid_citation` when only the citation check failed). |
| S02-AC-10 | If any of the specialist, RAG or classical estimates is not greater than 0 or exceeds `RELAY_EST_MAX_RATIO` × max(offer price, highest comparable sold price), then the system shall not value that offer and shall record it as dropped with reason `estimate_out_of_bounds`, naming the estimator and the bound. |
| S02-AC-11 | When all three estimates for an offer are valid, the system shall compute the blended estimate as the weighted sum of the three using the active stacker version's weights for the offer's category (that version's global weights when the category has none), with weights non-negative and summing to 1, so that the blended estimate lies between the minimum and maximum of the three. |
| S02-AC-12 | When a valuation is produced, the system shall attach spread = max − min of the three estimates and confidence = clamp(1 − spread / blended, 0, 1) as a decimal string with 4 decimals, so that a larger spread relative to the blended estimate never yields a higher confidence. |
| S02-AC-13 | When the stacker is fitted, the system shall fit non-negative, intercept-free weights over the three estimates per category on validation rows, normalise them to sum 1, use the global fit for every category with fewer than `RELAY_STACKER_MIN_N` validation rows, and use equal weights (1/3 each) when a fit yields all-zero weights. |
| S02-AC-14 | When a stacker fit completes, the system shall store it as a stacker version with status `fitted` whose id is derived from its content, with per-category weights, per-category row counts and fallback markers, the holdout metrics, the holdout definition hash, the sold-history content hash and the classical model version, and shall keep every earlier version retrievable; a fit whose id is already stored shall add no row. |
| S02-AC-15 | The system shall record on every `Valuation`, and on its persisted valuation row, the `stacker_version` whose weights produced its blended estimate. |
| S02-AC-16 | If the value node runs again for an offer it already valued (a resumed or retried node), then the system shall hold exactly one valuation row for that `offer_id`, equal to the valuation in the run's state after the node completes. |
| S02-AC-17 | If one offer's valuation fails on its content (invalid or out-of-bounds estimator output, no comparables, no valid citation), then the system shall record that offer as dropped at stage `value` with a reason code from the Contracts list and continue valuing the other offers of the run. |
| S02-AC-18 | When the value node completes, the system shall report in its state update the usage (tokens, cost, model) of every specialist, RAG and embedding call it caused; if a call's worst-case cost or tokens exceed the remaining run allowance, then the system shall not make that call or any later model call in the node, shall return the valuations already completed with its usage marked `refused` (`tokens` or `cost`), and shall leave the remaining offers unvalued and not dropped. |
| S02-AC-19 | While the fake chat model runs in adversarial mode, the system shall produce no valuation that contains an unvalidated field, a cited id outside the given comparables, or an estimate outside the S02-AC-10 bounds. |
| S02-AC-20 | The `valuation-mcp` server shall expose exactly the tools `price_specialist`, `comparables` and `price_classical`, perform no writes, validate every argument inside the handler and return invalid or failed calls as a structured error with a code and no stack trace, SQL, file path, setting value or secret. |
| S02-AC-21 | When the valuation evaluation runs, the system shall report for each category and overall, and for each of specialist, RAG, classical and stacker, the holdout row count, MAE and its 95% bootstrap confidence interval computed with the seeded method of the frozen holdout definition, flagging categories below the definition's minimum n. |
| S02-AC-22 | When the valuation evaluation runs, the system shall compare the stacker with the best single model (chosen per category on the holdout) per category with holdout n at least the definition's minimum n and overall, by a paired bootstrap of per-item absolute-error differences, and report the gate as passed only where the upper bound of the 95% interval of (stacker MAE − best single-model MAE) is at most the definition's `tolerance_ratio` × best single-model MAE; categories below the minimum n shall be reported and flagged, not gated. |
| S02-AC-23 | When the valuation evaluation runs, the system shall report the Spearman rank correlation between spread and absolute error and the mean absolute error per spread decile, per category and overall. |
| S02-AC-24 | When synthesis, classical training, stacker fitting and evaluation run twice with the same seed and the same sold history, the system shall produce identical classical predictions, identical stacker weights and version id, and identical metrics. |
| S02-AC-25 | Where `RELAY_SPECIALIST_PROVIDER=factory`, when a specialist estimate is requested, the system shall send one `POST /v1/predict` to `RELAY_FACTORY_GATEWAY_URL` whose body holds only `domain_id` `pricing` and a `fields` object with exactly `title`, `category`, `brand`, `description` and `details`, each sanitised and truncated to 200, 120, 60, 300 and 300 characters, carrying the proxy key and secret as the Modal proxy headers, and no model, adapter, decoding, comparable or price key. |
| S02-AC-26 | When the gateway returns a response that validates against the gateway response schema with `domain_id` `pricing`, `contract_version` 1, `result_kind` `adapter` and a whole-dollar `value` between 1 and 99999, the system shall use that value as the specialist estimate (a decimal string ending `.00`); any other outcome except an input rejection or a validator divert (S02-AC-32), namely a fallback `result_kind`, a non-whole or out-of-range value, a response schema failure, an HTTP error status that is not an input rejection, a connection failure or a timeout, shall count as specialist unavailable (an engine or infrastructure reason) and its value shall never be used. |
| S02-AC-27 | If the specialist is unavailable (an engine or infrastructure reason; never an input rejection, S02-AC-32), then the system shall retry the same request with backoff up to `RELAY_FACTORY_MAX_ATTEMPTS` attempts in total, each bounded by `RELAY_FACTORY_TIMEOUT_S`, and, if it is still unavailable, return the `unavailable` error from `price_specialist` with the last closed `reason_code` (or `transport`) and no estimate, never substituting the gateway's fallback value or the fake specialist. |
| S02-AC-28 | If an estimator, the embedder, the comparables search, `valuation-mcp` or Postgres is unavailable for an engine or infrastructure reason after its bounded retries, then the value node shall fail the step without recording a drop for any offer not yet valued, so that the run keeps its last checkpoint and is retried and resumed per SPEC-05; valuation rows already upserted in the failed attempt shall be replaced on the re-run (S02-AC-16). |
| S02-AC-29 | If the gateway answers with a redirect, then the system shall follow it only when the target has the same origin as `RELAY_FACTORY_GATEWAY_URL` and otherwise treat the call as unavailable, so that the proxy key and secret are never sent to another origin; the key and secret shall never appear in logs, traces, error messages or tool results. |
| S02-AC-30 | When a stored stacker version is activated (by `relay train` after its gate passes, or by SPEC-06 through `activate(version, actor, reason)`), the system shall, in one transaction, make it the only `active` version, mark the previously active version `superseded`, and stamp the actor, reason and injected-clock time on it; if the version is unknown, then the system shall change nothing and report an error; listing versions shall return every stored version, including `v0-equal`, with its status. |
| S02-AC-31 | If `RELAY_SPECIALIST_PROVIDER=factory` and any of `RELAY_FACTORY_GATEWAY_URL`, `RELAY_FACTORY_PROXY_KEY` or `RELAY_FACTORY_PROXY_SECRET` is unset, then `valuation-mcp` shall refuse to start with an error naming the missing setting and no setting value. |
| S02-AC-32 | If the gateway rejects the specialist request for one offer as an input rejection (its request-schema or field validation refused that offer's fields: HTTP 413 with error code `body_too_large`, or HTTP 422 with error code `invalid_request` or `unknown_field`) or returns a validator divert for it (a non-`adapter` `result_kind` whose `diverted_by` is one of the gateway's validator reasons, e.g. `out_of_bounds`, `parse_error`, `truncated`; engine reasons such as `engine_unavailable` or `engine_misconfigured` are not validator diverts), then the system shall not retry that request, shall not value that offer, shall record it as dropped at stage `value` with reason `specialist_rejected` and the gateway's error code as detail, and shall continue valuing the other offers of the run, never using a gateway fallback value. |

## Diagrams

Value node, per offer (all offers of the run in one node; content failures isolated per offer,
outages fail the node):

```mermaid
flowchart TD
  IN["new normalised offer + offer price"] --> CMP["comparables: top-k by similarity,<br/>same category (filled from others), sold before now"]
  IN --> SPEC["specialist estimate<br/>(factory gateway or fake)"]
  IN --> CLS["classical estimate"]
  CMP -- "no row sold before now" --> D1["dropped: no_comparables"]
  CMP --> RAG["frontier model: price + cited ids<br/>(offer as untrusted data, comparables as data)"]
  RAG --> VAL{"schema valid?<br/>cited ids within given set?"}
  VAL -- "invalid after 1 retry" --> D2["dropped: rag_invalid / rag_no_valid_citation"]
  VAL -- ok --> B{"all three estimates above 0 and at most<br/>EST_MAX_RATIO x max(price, top comparable)?"}
  SPEC --> B
  CLS --> B
  B -- no --> D3["dropped: estimate_out_of_bounds"]
  SPEC -- "gateway input rejection (413 / 422)" --> D4["dropped: specialist_rejected<br/>(no retry)"]
  B -- yes --> W["active stacker version:<br/>category weights or global fallback"]
  W --> BL["blended, spread, confidence"]
  BL --> OUT["Valuation stamped with stacker_version<br/>-> run state + valuations row (one per offer_id)"]
  SPEC -- "unavailable after retries" --> OUTAGE["node fails: no drop,<br/>checkpoint kept, resumed per SPEC-05"]
  CMP -- "unavailable after retries" --> OUTAGE
  RAG -- "unavailable after retries" --> OUTAGE
  CLS -- "unavailable after retries" --> OUTAGE
```

Specialist call through the factory gateway (ADR-015):

```mermaid
flowchart TD
  S["price_specialist(offer)"] --> F["sanitise + cap 5 fields<br/>title 200, category 120, brand 60,<br/>description 300, details 300"]
  F --> P["POST /v1/predict, domain_id=pricing<br/>Modal proxy headers"]
  P --> R{"response"}
  R -- "redirect, other origin" --> U["unavailable"]
  R -- "redirect, same origin" --> P
  R -- "413, or 422 invalid_request / unknown_field" --> REJ["error: rejected<br/>-> offer dropped specialist_rejected, no retry"]
  R -- "other HTTP error, timeout, schema fail" --> U
  R -- "result_kind != adapter" --> U
  R -- "adapter, whole dollar 1..99999" --> OK["estimate value.00"]
  U --> A{"attempts < FACTORY_MAX_ATTEMPTS?"}
  A -- yes --> BK["backoff"] --> P
  A -- no --> E["error: unavailable (reason_code)<br/>-> value node outage policy"]
```

Runtime sequence across the trust boundary (DESIGN §3.3):

```mermaid
sequenceDiagram
  autonumber
  participant G as Value node (graph code)
  participant VM as valuation-mcp (no side effects)
  participant PG as Postgres (sold_history, stacker_versions, valuations)
  participant LLM as Frontier model (LiteLLM or fake)
  participant FG as Factory gateway (or fake specialist)
  G->>VM: comparables(normalised offer, k, sold_before=now)
  VM->>PG: vector search (read-only role)
  VM-->>G: comparables + embedding usage
  G->>VM: price_specialist(normalised offer)
  VM->>FG: POST /v1/predict {domain_id: pricing, 5 capped fields}
  FG-->>VM: result_kind, value, reason_code
  VM-->>G: price (adapter only) + usage, or error rejected / unavailable
  G->>VM: price_classical(normalised offer)
  VM-->>G: price + classical model version + usage
  G->>LLM: fixed system prompt, offer in untrusted_content, comparables
  LLM-->>G: price + cited ids (validated, filtered, bounded)
  G->>PG: active stacker version (read)
  G->>G: blend, spread, confidence
  G->>PG: record valuation (upsert by offer_id)
```

Offline pipeline (`relay synth`, `relay train`):

```mermaid
flowchart LR
  HD["frozen holdout definition<br/>(seed, size, categories, split dates, metric params)"] --> SY["relay synth<br/>seeded sold history"]
  SY --> SH[("sold_history")]
  SH --> SPL{"split by sale date"}
  SPL -- train --> XT["train classical pricer"]
  SPL -- validation --> EV["three estimates per row<br/>(comparables sold strictly earlier, self excluded)"]
  XT --> EV
  EV --> FIT["fit stacker per category<br/>global fallback below MIN_N"]
  SPL -- holdout --> EH["three estimates + blend per holdout row"]
  FIT --> EH
  EH --> MET["MAE +/- 95% CI, paired gate, calibration"]
  MET --> G{"gate passed?"}
  G -- yes --> ACT["store version (fitted), activate atomically"]
  G -- no --> KEEP["store version rejected,<br/>keep previous active, exit 1"]
```

Stacker version lifecycle (status enum shared with SPEC-06):

```mermaid
stateDiagram-v2
  [*] --> Active: v0-equal (built in, migration 002)
  [*] --> Fitted: relay train (or SPEC-06 refit), new content id
  Fitted --> Active: gate passed (atomic activate)
  Fitted --> Rejected: gate failed
  Active --> Superseded: another version activated
  Superseded --> Active: rollback (SPEC-06)
  Rejected --> Active: forced activation (SPEC-06)
  note right of Active: exactly one active version at any time
```

## Contracts

All money is a decimal string with 2 decimal places in USD; no conversion. Field names of shared
contracts are fixed by PLAN-00 (BLUEPRINT §4.1, which already includes `NormalisedOffer.release_year`,
`Valuation.confidence` and `Valuation.rag_cited_ids`); the examples below list the information
this spec requires.

### Normalised offer (consumed; produced by SPEC-01)

Fields this spec reads. `category` is one of the closed enum in the P00 categories file
(SPEC-01 C5, CLARIFICATIONS X1). `release_year` is an integer or null (CLARIFICATIONS X14): SPEC-01
extracts it when stated; synth generates it; the classical pricer treats null as missing. SPEC-01
caps: `title` 200, `brand` 60 (`unknown` when absent), `summary` 300, `details` 1,000.

```json
{
  "offer_id": "9b2f6c1e4a...e07",
  "title": "Apple iPhone 15 128GB Blue",
  "category": "phones",
  "brand": "Apple",
  "condition": "used",
  "summary": "Unlocked iPhone 15, 128GB, blue, light scratches on the frame.",
  "details": "Battery health 91%. Charger not included.",
  "release_year": 2023
}
```

### Categories

The synthetic history and the frozen holdout definition cover the 14 categories of the closed
enum except `other`: `phones`, `laptops_computers`, `tablets_ereaders`, `tv_video`, `audio`,
`cameras`, `gaming`, `wearables`, `computer_parts_accessories`, `smart_home`,
`home_appliances`, `kitchen`, `home_furnishings`, `tools_outdoor`. An offer in `other` gets
comparables from all categories by similarity (S02-AC-4 fill) and the active version's global
weights (S02-AC-11). Any category with fewer than `STACKER_MIN_N` validation rows uses the
global weights (S02-AC-13).

### Comparable

```json
{
  "sold_id": "sh-0004812",
  "title": "Apple iPhone 15 128GB Black",
  "category": "phones",
  "condition": "used",
  "sold_price": "389.00",
  "sold_at": "2026-10-02T14:11:00Z",
  "similarity": 0.91
}
```
All fields required; `sold_price` > 0; `similarity` in [-1, 1].

### Valuation (produced; DESIGN §2.4 plus BLUEPRINT §4.1 additions)

```json
{
  "offer_id": "9b2f6c1e4a...e07",
  "specialist": "412.00",
  "rag": "398.50",
  "classical": "405.10",
  "blended": "406.13",
  "spread": "13.50",
  "confidence": "0.9668",
  "comparables": [ { "sold_id": "sh-0004812", "...": "..." } ],
  "rag_cited_ids": ["sh-0004812", "sh-0011207"],
  "stacker_version": "stk-4be1c09a7d22"
}
```
- Required: all fields above.
- Invariants: each estimate > 0 and within the S02-AC-10 bound; `specialist` is a whole-dollar
  amount when the provider is `factory`; min(estimates) <= `blended` <= max(estimates);
  `spread` = max − min >= 0; 0 <= `confidence` <= 1; `rag_cited_ids` ⊆ ids of `comparables`,
  non-empty; `comparables` length 1..k.
- `stacker_version` is either a fitted version id or the built-in `v0-equal`.

### Spread and confidence (consumed by SPEC-03)

- `spread` = max(specialist, rag, classical) − min(specialist, rag, classical) (DESIGN §2.4).
- `confidence` = clamp(1 − `spread` / `blended`, 0, 1), a decimal string with 4 decimals
  (CLARIFICATIONS X3). SPEC-03 fails `min_confidence` when `confidence` <
  `RELAY_MIN_CONFIDENCE` (0.65) and ranks by expected margin × `confidence` (DESIGN §3.1). There
  is no separate spread-ratio rule.

### Frontier-model RAG exchange

Input, in order: a fixed system prompt stating that the offer is data; the normalised offer
without its price (sanitised, JSON-encoded with `<`, `>`, `&` escaped, inside
`<untrusted_content>` delimiters, SEC-Q4); the k comparables as a JSON list (`sold_id`, `title`,
`condition`, `sold_price`, `sold_at`). Model role: frontier (`RELAY_FRONTIER_MODEL`, default
`anthropic/claude-sonnet-5-5`), `RELAY_RAG_MAX_TOKENS` (1024), lowest effort setting the provider
allows. No tools (ADR-012).

Output (extra fields forbidden):
```json
{ "price": "401.00", "cited_ids": ["sh-0004812", "sh-0011207"] }
```
- `price`: decimal, > 0, then bounded (S02-AC-10). `cited_ids`: unique strings, at most k items;
  ids outside the given set removed and logged (S02-AC-8); empty after filtering counts as
  invalid (S02-AC-9).

### Factory gateway exchange (ADR-015; factory pricing contract version 1)

Request (built inside `valuation-mcp`; no other body key is allowed; the gateway rejects keys
such as `model`, `temperature` or `max_tokens` at any depth):
```json
{ "domain_id": "pricing",
  "fields": { "title": "Apple iPhone 15 128GB Blue",
              "category": "phones",
              "brand": "Apple",
              "description": "Unlocked iPhone 15, 128GB, blue, light scratches on the frame.",
              "details": "Condition: used. Released: 2023. Battery health 91%. Charger not included." } }
```
Field mapping (CLARIFICATIONS D4): `title` ← title; `category` ← the category enum value;
`brand` ← brand; `description` ← summary; `details` ← "Condition: <condition>." plus
"Released: <release_year>." when known, then details. Each value is sanitised by the shared
untrusted-text sanitiser (controls and bidi overrides stripped) and then truncated to its cap
(200 / 120 / 60 / 300 / 300 characters). SEC-Q4 delimiters are not added: the gateway builds its
own prompt (ADR-015). The request carries no comparable, sold price, offer price or secret in
the body. Headers: the Modal proxy key and secret (`Modal-Key`, `Modal-Secret`).

Response (fields as documented by the factory; validated strictly, CLARIFICATIONS D5):
```json
{ "request_id": "c0f1...", "domain_id": "pricing", "contract_version": 1,
  "result_kind": "adapter", "flagged": false, "value": 412.0,
  "served_name": "pricing-7d7a78f", "adapter_revision": "<40-hex>",
  "reason_code": "ok", "diverted_by": null, "fallback_kind": null,
  "overridden_by": null, "passage_ids": [] }
```
- Accepted as an estimate only when `domain_id` is `pricing`, `contract_version` is 1,
  `result_kind` is `adapter` and `value` is a whole number in [1, 99999] (the contract's output
  pattern and range). The estimate is `value` as a 2-decimal string (`"412.00"`).
- Any other `result_kind` (a gateway fallback such as its XGBoost) means unavailable; its
  `value` is discarded. `reason_code` (closed vocabulary) is logged with `offer_id`.
- Input rejection vs outage (ADR-015 as amended, CLARIFICATIONS D5): an **input rejection** is the
  gateway refusing this offer's request in its request-schema or field validation, i.e. HTTP 413
  (`body_too_large`) or HTTP 422 with error code `invalid_request` or `unknown_field` (factory
  gateway error table). It is a property of the offer:
  no retry, `price_specialist` returns error code `rejected` with the gateway error code, and the
  value node drops only that offer as `specialist_rejected` (S02-AC-32). Every other non-estimate
  outcome is an **engine or infrastructure reason** and an outage (S02-AC-26..28): a non-`adapter`
  `result_kind` (whatever its `reason_code`, e.g. `engine_unavailable`, `adapter_not_served`,
  `no_champion`), HTTP 401/403/404/429/5xx, a timeout or connection failure, a cross-origin
  redirect, or a response failing the strict schema below. A gateway fallback value is never
  used in either case.
- The response schema is strict on the documented fields and pinned to `contract_version` 1: an
  unknown or missing field makes the response unavailable. `flagged` is logged only and never
  changes the outcome.
- Redirects: same origin only (S02-AC-29).

### valuation-mcp tools (DESIGN §3.3; no side effects; annotated read-only, closed-world)

`comparables`
```json
{ "offer": { "...normalised offer...": "" }, "k": 5, "sold_before": "2026-12-17T09:00:00Z", "exclude_ids": [] }
```
→
```json
{ "comparables": [ { "sold_id": "sh-0004812", "...": "..." } ],
  "usage": { "input_tokens": 42, "output_tokens": 0, "cost_usd": "0.000001", "model": "text-embedding-3-small" } }
```
`k`: integer 1..`RELAY_COMPARABLES_K_MAX` (10). `sold_before` optional (default: now).
`exclude_ids` optional, at most 1 id, used only by training and evaluation. Each offer is
embedded once per value-node call.

`price_specialist`
```json
{ "offer": { "...normalised offer...": "" } }
```
→
```json
{ "price": "412.00", "usage": { "input_tokens": 0, "output_tokens": 0, "cost_usd": "0", "model": "factory/pricing-7d7a78f" } }
```
With the factory provider the usage reports zero tokens and cost (gateway spend is not metered
by Relay, CLARIFICATIONS D4; the `relay train` and eval report headers note that gateway spend is
outside Relay budgets) and the model as `factory/<served_name>`; with the fake, `fake/specialist`.

`price_classical`
```json
{ "offer": { "...normalised offer...": "" } }
```
→
```json
{ "price": "405.10", "classical_model_version": "xgb-71c0e3a2",
  "usage": { "input_tokens": 42, "output_tokens": 0, "cost_usd": "0.000001", "model": "text-embedding-3-small" } }
```

Error shape (all tools):
```json
{ "error": { "code": "unavailable", "field": null, "message": "specialist unavailable after 3 attempts", "reason_code": "engine_unavailable" } }
```
Codes: `invalid_input` (with `field`), `rejected` (`price_specialist` only: a gateway input
rejection of this offer, no retry; `reason_code` is the gateway error code `invalid_request`,
`unknown_field` (HTTP 422) or `body_too_large` (HTTP 413)), `unavailable` (dependency down, timed out, or a
non-adapter gateway result after retries; `reason_code` is the gateway's closed code or
`transport`), `model_unavailable` (classical artifact missing or mismatched), `budget_refused`.
No stack trace, SQL, file path, setting value, header or secret appears in any error.

### Dropped-offer reason codes (stage `value`)

`no_comparables`, `rag_invalid`, `rag_no_valid_citation`, `estimate_out_of_bounds`,
`specialist_rejected` (S02-AC-32; detail is the gateway error code). Each drop
log line carries `offer_id`, source, stage, reason code and, for bounds, the estimator name and
the bound; never offer text or comparable prices (SEC-TRACE). Unavailability (engine or
infrastructure reasons) and allowance refusals never produce a drop (S02-AC-18, S02-AC-28); a dropped or unvalued offer still counts
as seen by dedup (CLARIFICATIONS X15).

### Postgres rows (migration 002, owned by P02)

`sold_history` row:
```json
{ "sold_id": "sh-0004812", "category": "phones", "brand": "Apple", "model": "iPhone 15 128GB",
  "title": "Apple iPhone 15 128GB Black", "condition": "used", "release_year": 2023,
  "sold_price": "389.00", "sold_at": "2026-10-02T14:11:00Z",
  "embedding": "[1536 floats]", "embed_model": "text-embedding-3-small", "synth_seed": 7 }
```
Vector width 1536, cosine HNSW index, index on (category, sold_at) (ADR-008).

`valuations` row: the `Valuation` fields above plus `run_id` and `valued_at`; primary key
`offer_id`; a re-run replaces the row (upsert, S02-AC-16).

`stacker_versions` row (P02 owns the table and implements every `StackerStore` method, incl.
`list_versions` and `activate(version, actor, reason)`; SPEC-06 calls them and owns the
append-only `stacker_activations` table in migration 005, CLARIFICATIONS X13):
```json
{
  "stacker_version": "stk-4be1c09a7d22",
  "status": "active",
  "fitted_at": "2026-12-17T09:00:00Z",
  "data_window": { "from": "2026-05-01", "to": "2026-08-14" },
  "rows": { "validation_slice": 2980, "realised": 0, "per_category": { "phones": 330, "cameras": 41 } },
  "min_n": 50,
  "fallback_categories": ["cameras"],
  "weights": {
    "phones": { "specialist": "0.36", "rag": "0.22", "classical": "0.42" },
    "__global__": { "specialist": "0.31", "rag": "0.27", "classical": "0.42" }
  },
  "weights_hash": "sha256:4be1c09a7d22...",
  "holdout_definition_hash": "sha256:5d1e...",
  "sold_history_hash": "sha256:a07c...",
  "realised_sales_hash": null,
  "classical_model_version": "xgb-71c0e3a2",
  "gate": { "metric": "mae_diff_vs_best_single", "ci95": ["-3.10", "0.42"], "tolerance_ratio": "0.02", "passed": true },
  "metrics": { "...S02-AC-21..23 report...": "" },
  "activated_at": "2026-12-17T09:00:04Z",
  "activated_by": "os:operator",
  "activation_reason": "relay train: gate passed"
}
```
- `status` ∈ `fitted`, `active`, `rejected`, `superseded` (shared with SPEC-06). Exactly one
  `active` row at all times: migration 002 seeds the built-in `v0-equal` row (1/3 each in
  `__global__`, no per-category weights, null hashes and metrics) as `active`, so a fresh install
  and `relay demo` value with `v0-equal`; `v0-equal` is a valid rollback target for SPEC-06.
- A category absent from `weights` uses `__global__`. Weights are non-negative and sum to 1 per
  entry. `realised` is 0 and `realised_sales_hash` null for P02 fits (SPEC-06 refits add realised
  sales).
- Version id: `stk-` + first 12 hex of sha256 over the canonical JSON of weights, per-category n,
  `min_n`, holdout definition hash, sold-history hash, realised-sales hash and classical model
  version (`fitted_at` and activation fields excluded). Identical fit → same id, no new row.
- `activated_at`, `activated_by`, `activation_reason` hold the latest activation of that version
  in the same transaction as the activation (CLARIFICATIONS D2); null for versions never activated.
  `relay train` activations appear only here; SPEC-06's `stacker_activations` history holds
  refit, rollback, forced and `reconciled` records.

### Frozen holdout definition (P8; changes only with user approval)

```json
{
  "definition_id": "valuation-holdout-v1",
  "synth": { "seed": 7, "size": 20000, "anchor_date": "2026-11-30", "months": 24,
             "outlier_share": 0.02,
             "categories": ["phones", "laptops_computers", "tablets_ereaders", "tv_video", "audio",
                            "cameras", "gaming", "wearables", "computer_parts_accessories",
                            "smart_home", "home_appliances", "kitchen", "home_furnishings",
                            "tools_outdoor"] },
  "split": { "train_before": "2026-05-01T00:00:00Z",
             "validation_before": "2026-08-15T00:00:00Z",
             "holdout_before": "2026-12-01T00:00:00Z" },
  "metrics": { "mae_ci": { "method": "BCa", "fallback": "percentile", "level": 0.95,
                           "resamples": 9999, "seed": 7, "min_n": 30 },
               "stacker_gate": { "tolerance_ratio": 0.02 } }
}
```
The time split is about 70/15/15. The categories list must equal the closed enum without
`other`. Hermetic unit tests use a 600-row seeded set (and may use 999 resamples for shape
tests); in that set every category has fewer than `STACKER_MIN_N` validation rows, so it
exercises the global fallback.

### CLI (BLUEPRINT §2.1)

`relay synth [--replace]` takes seed and size from the holdout definition and prints one summary
line and one line per category, for example (counts illustrative):
```
synth: 20000 rows, 14 categories, 2024-12-01..2026-11-30, seed 7, sha256 1f3c9a...
  phones 2210 | laptops_computers 1980 | tablets_ereaders 1240 | tv_video 1610 | audio 1720
  cameras 1050 | gaming 1490 | wearables 1130 | computer_parts_accessories 1560 | smart_home 1180
  home_appliances 1420 | kitchen 1350 | home_furnishings 1030 | tools_outdoor 1030
```
A re-run with the same seed is idempotent by `sold_id`; a different seed into a non-empty table
is refused without `--replace`.

`relay train [--sample N]` prints a per-category table (n, MAE and 95% CI for specialist, RAG,
classical, stacker; gate result), the calibration summary, then either
`stacker_version stk-4be1c09a7d22 active` (exit 0) or
`gate failed: <categories>; active version unchanged (<id>)` (exit 1). With
`RELAY_MODEL_PROVIDER=litellm`, RAG estimates are computed on a seeded sample of `TRAIN_SAMPLE`
(300) rows per slice (`--sample` overrides) and the run stops at `TRAIN_MAX_COST_USD` (10); with
`RELAY_SPECIALIST_PROVIDER=factory`, specialist estimates are taken on the same seeded sample
(CLARIFICATIONS D4); live training runs only on user request. Exit codes (BLUEPRINT §2.1, CLARIFICATIONS X9): 0 success,
1 gate failed or refused (missing or invalid holdout definition, no sold history), 2 usage
error, 4 not implemented yet.

### Settings (`RELAY_*`)

From BLUEPRINT §7: `MODEL_PROVIDER` (fake|litellm), `FRONTIER_MODEL`
(`anthropic/claude-sonnet-5-5`), `EMBED_MODEL` (`text-embedding-3-small`), `EMBED_DIMS` (1536),
`SPECIALIST_PROVIDER` (fake|factory), `FACTORY_GATEWAY_URL`, `FACTORY_PROXY_KEY`,
`FACTORY_PROXY_SECRET` (SecretStr; `valuation-mcp` only), `OPENAI_API_KEY` (embeddings),
`ANTHROPIC_API_KEY`, `EST_MAX_RATIO` (3.0), `MIN_CONFIDENCE` (applied by SPEC-03), `SEED`, `NOW`.
Spec-added, accepted into §7 through PLAN-00 (CLARIFICATIONS X20): `STACKER_MIN_N` (50),
`COMPARABLES_K` (5), `COMPARABLES_K_MAX` (10), `RAG_MAX_TOKENS` (1024), `TRAIN_SAMPLE` (300),
`TRAIN_MAX_COST_USD` (10). Specialist (BLUEPRINT §7, CLARIFICATIONS D4): `FACTORY_TIMEOUT_S` (20),
`FACTORY_MAX_ATTEMPTS` (3); backoff between attempts 2 s then 4 s, no jitter (worst case about
66 s per node attempt, under `NODE_TIMEOUT_S` 120). Cold starts longer than that are absorbed by
SPEC-05's node retries and resume scan; a warm-up step is out of scope.

## Edge cases

| Case | Expected outcome |
|---|---|
| Empty feed / no new offers | The dedup router sends the run to `learn` (BLUEPRINT §5); the value node is not reached. If reached with an empty list it returns an empty update and makes no model call. |
| Duplicate offer | Never reaches the value node (AC-5, SPEC-01); the specialist, RAG and embedder spies record no call for it. |
| Price drop | New `offer_id` (DESIGN §3.1), valued afresh; its own valuation row. |
| Malformed or discount-only price, oversized page | Handled before this area by the scout (AC-3, AC-4, SPEC-01). |
| Category with fewer than k sold rows | Remaining slots filled from other categories by similarity; each comparable carries its own category (S02-AC-4). |
| Offer in category `other` | Comparables from all categories by similarity; global weights. |
| No sold history at all (synth not run) | Every offer dropped with `no_comparables`; `relay train` refuses (exit 1) with a hint to run `relay synth`. |
| Category with no stacker weights in the active version | That version's global weights are used; the valuation records the same `stacker_version`. |
| No fitted stacker version yet | The seeded `v0-equal` row is active (1/3 each). |
| All-zero NNLS solution | Equal weights 1/3 (S02-AC-13). |
| Category below `STACKER_MIN_N` validation rows | Global weights, marked in `fallback_categories` with its n. |
| RAG output invalid JSON or extra fields | One retry with original inputs, then dropped `rag_invalid` (S02-AC-9). |
| RAG cites only foreign ids | Foreign ids removed and logged; empty set → one retry, then dropped `rag_no_valid_citation`. |
| Estimate absurdly high (injected or compromised model) | Dropped `estimate_out_of_bounds` (S02-AC-10); spread with the other two estimators also lowers confidence. |
| Estimate absurdly low (e.g. 0.01) | Accepted if > 0; it can only lower margin and confidence, so the offer is not surfaced by SPEC-03. |
| Gateway cold start (138-403 s; requests divert with `engine_unavailable`) | Non-adapter result → retries with backoff (S02-AC-27) → still unavailable → node fails, no drop (S02-AC-28); SPEC-05 node retries and the resume scan retry later, by which time the adapter is usually warm (CLARIFICATIONS D4). |
| Gateway returns its XGBoost fallback (`result_kind` not `adapter`) | Never used as the specialist estimate; treated as unavailable (S02-AC-26). |
| Gateway value not whole-dollar, out of [1, 99999], or response with unknown or missing fields | Unavailable (S02-AC-26, CLARIFICATIONS D5). |
| Gateway redirects to another origin (e.g. a Modal 303) | Not followed; proxy headers not sent; unavailable (S02-AC-29). |
| Gateway rejects one offer's request (413 `body_too_large`, 422 `invalid_request` / `unknown_field`) | No retry; that offer dropped `specialist_rejected` with the gateway code as detail; the other offers are valued; the run continues (S02-AC-32, ADR-015 as amended, CLARIFICATIONS D5). |
| Gateway diverts the same offer on a validator reason (`result_kind` `fallback` or `needs_review`, `diverted_by` e.g. `out_of_bounds`) | Validator divert: no retry; that offer dropped `specialist_rejected` with the validator reason as detail; the run continues (S02-AC-32, CLARIFICATIONS D20). Engine-reason diverts remain outages (S02-AC-27). |
| Factory settings missing with `SPECIALIST_PROVIDER=factory` | `valuation-mcp` refuses to start naming the setting (S02-AC-31); the run's node fails and is resumed per SPEC-05. |
| Frontier model or embedder timeout, 429 | LiteLLM retries with backoff per ADR-009; still failing → node fails, no drop (S02-AC-28). |
| `valuation-mcp` or Postgres down for the whole node | Node fails without dropping offers; the run keeps its checkpoint and is retried and resumed per SPEC-05 (S02-AC-28). |
| Budget allowance exhausted mid-node | No further model call; completed valuations returned with usage `refused`; the guard sets `budget_tokens` / `budget_cost` and the run stops at the next node boundary; remaining offers unvalued, not dropped, and seen by dedup (S02-AC-18, CLARIFICATIONS X4, X15). |
| Kill switch on, breaker open | The guard skips the node (SPEC-05, AC-2, AC-13); nothing is valued. |
| Worker crash mid-node | On resume the node re-runs; exactly one valuation row per `offer_id` (S02-AC-16). |
| Embedding width or model mismatch | Comparables refused; `valuation-mcp` refuses to start (S02-AC-6). |
| Classical artifact missing or not the one the active stacker was fitted with | `valuation-mcp` refuses to start with a hint to run `relay train`; the node fails and the run is resumed later (S02-AC-28). |
| Holdout definition edited after training | Its hash differs from the one stamped on versions and reports; changing it needs user approval (P8); `relay train` reports the new hash. |
| Holdout category with n < 30 | MAE and CI reported and flagged; not gated (S02-AC-22). |
| Degenerate bootstrap sample (all errors equal) | Percentile fallback; interval equals the point estimate. |
| `relay synth` re-run, same seed | Idempotent by `sold_id`: no duplicate rows, same hash. |
| `relay synth` with a different seed into a non-empty table | Refused (exit 1) unless `--replace`. |
| Identical refit (same data and seed) | Same content-derived version id; no new row (S02-AC-14, S02-AC-24). |
| Activation of an unknown version | Error, nothing changes (S02-AC-30). |
| Activation while a value node is running | Atomic switch; each valuation records the version whose weights it actually used (S02-AC-15, S02-AC-30). |
| Double Slack click, Slack retry, expired offer, unauthorised buyer | Not this area (SPEC-04). |

## Untrusted-input handling

| Untrusted input | Cap / normalise | Validate | How it may be used | Proved by |
|---|---|---|---|---|
| Normalised offer text (title, summary, details, brand) | SPEC-01 caps; re-sanitised (controls, bidi stripped) before every prompt or gateway request | category in the closed enum, condition enum, `release_year` integer or null, extra fields refused at each `valuation-mcp` handler | Frontier model: quoted data inside `<untrusted_content>` after a fixed system prompt (SEC-Q4). Factory gateway: five sanitised fields truncated to 200/120/60/300/300, no delimiters (the gateway builds its own prompt, ADR-015). Embedder: plain text. Never an edge, tool, SQL fragment or file name | S02-AC-19, S02-AC-20, S02-AC-25 |
| RAG output | max_tokens `RAG_MAX_TOKENS` | schema with extra fields forbidden; price > 0; cited ids ⊆ given set, ≤ k, non-empty; bounds | A number and an id list stored as data; never control flow | S02-AC-8, S02-AC-9, S02-AC-10, S02-AC-19 |
| Factory gateway response | response size bounded by the HTTP client; timeout `FACTORY_TIMEOUT_S` | strict response schema; `domain_id`, `contract_version`, `result_kind == "adapter"`; whole-dollar value in [1, 99999]; then bounds | A number; `reason_code` (or the 413/422 error code of an input rejection) logged as a closed code; nothing else is used | S02-AC-10, S02-AC-26, S02-AC-27, S02-AC-32 |
| Gateway redirect `Location` | same-origin check | origin equals the configured gateway origin | Followed only when same origin; never carries credentials elsewhere | S02-AC-29 |
| Embedding vectors | none | width and finiteness | Similarity search parameter only (parameterised, SEC-SQL) | S02-AC-6 |
| `valuation-mcp` arguments | `k` ≤ `COMPARABLES_K_MAX`; text caps | schema per tool | As above; structured errors without internals | S02-AC-20 |
| Offer price | from validated `Offer` | `Offer` schema (SPEC-01) | Bound computation only; never sent to an estimator | S02-AC-10, S02-AC-25 |

Lethal-trifecta position (DESIGN §3.3): the value node holds private data (comparables) and
untrusted-derived text but has no outbound tool and no ops client (SEC-Q2; the import-linter
contract names the value node and `valuation-mcp`). The only outbound calls are the model
providers (LiteLLM) and the factory gateway, made by `valuation-mcp` or the chat-model port, not
chosen by any model; the gateway request carries only the five offer-derived fields, never
comparables, sold prices or secrets in the body (S02-AC-25). The scout never receives
comparables or sold history (SEC-Q1, proved in SPEC-01).

## [NEEDS CLARIFICATION]

Items 1-33 were answered at Gate 1 (`specs/CLARIFICATIONS.md` Part A, Part B, ADR-015); items
34-37 were accepted in CLARIFICATIONS Part D (D2, D4, D5) and item 38 in D20; all are folded
into the sections above.

None.

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| AC-6 | DESIGN §2.3, §3.2; ADR-004; ADR-015; P6 | `test_ac06_*` (value node with fakes: three estimates, blend with active weights, valuation fields and comparables present; spies show one call per estimator per offer) | unit |
| S02-AC-1 | ADR-007; CLARIFICATIONS X1; BLUEPRINT §9 determinism; P8 | `test_s02_ac1_*` (two generations same seed → same bytes and hash; different seed → different hash; all 14 categories present, no `other`) | unit |
| S02-AC-2 | DESIGN §3.2 ("validation slice"); R-05 §4, §7 gotcha 6; P8 | `test_s02_ac2_*` (slice assignment by date; training and fitting inputs contain no row of another slice) | unit |
| S02-AC-3 | BLUEPRINT §2 (holdout definition frozen before training), §9 frozen data; P8 | `test_s02_ac3_*` (missing / invalid definition and category mismatch refused, exit 1; hash on version and report) | unit |
| S02-AC-4 | DESIGN §3.2 ("5 comparables"); ADR-008; SEC-SQL | `test_s02_ac4_*` (in-memory: k, category, cutoff, fill from other categories); `test_s02_ac4_*` integration on pgvector (thin category still returns k rows, cosine order, embedding passed as a parameter) | unit, integration |
| S02-AC-5 | R-05 §4 and gotcha 6 | `test_s02_ac5_*` (training comparables never include self or later sales) | unit |
| S02-AC-6 | ADR-008; ADR-009 | `test_s02_ac6_*` (wrong width or model refused; server start refused) | unit |
| S02-AC-7 | DESIGN §3.2; ADR-015; BLUEPRINT §4 `PriceSpecialist` | `test_s02_ac7_*` (fake default makes no network call; factory provider routes through the gateway adapter); `test_s02_ac7_live_*` one offer against the real gateway | unit, live |
| S02-AC-8 | SEC-Q3; DESIGN §3.2 | `test_s02_ac8_*` (foreign ids removed and logged; stored set ⊆ given) | unit |
| S02-AC-9 | SEC-Q3; ADR-009 | `test_s02_ac9_*` (extra field, missing price, too many ids, only foreign ids → one retry → `rag_invalid` / `rag_no_valid_citation`) | unit |
| S02-AC-10 | SEC-Q3 (estimate bounds); BLUEPRINT §7 Bounds | `test_s02_ac10_*` (0, negative, just above and at the bound, per estimator) | unit |
| S02-AC-11 | ADR-004; DESIGN §3.2 | `test_s02_ac11_*` (category weights, global fallback, convexity property over seeded random estimates) | unit |
| S02-AC-12 | DESIGN §2.4 (spread), §3.2 ("large spread lowers confidence"); CLARIFICATIONS X3 | `test_s02_ac12_*` (spread arithmetic; confidence formula, 4 decimals, in [0,1]; monotonic in spread ratio) | unit |
| S02-AC-13 | ADR-004; R-05 §4 | `test_s02_ac13_*` (non-negative, sum 1, MIN_N fallback, all-zero → equal) | unit |
| S02-AC-14 | ADR-004; DESIGN §3.2 ("weights are versioned"); IDEM-01 | `test_s02_ac14_*` (content-derived id, fields stored, status `fitted`, previous version retrievable, identical fit adds no row); `test_s02_ac14_*` integration on `stacker_versions` | unit, integration |
| S02-AC-15 | DESIGN §2.4; ADR-004; SEC-TRACE | `test_s02_ac15_*` (state and persisted row carry the version actually applied, including `v0-equal`) | unit, integration |
| S02-AC-16 | IDEM-01; P4; BLUEPRINT §5.5 | `test_s02_ac16_*` (node run twice → one row equal to state; integration upsert on `valuations`) | unit, integration |
| S02-AC-17 | DESIGN §3.4; BLUEPRINT §4.1 `DroppedOffer` | `test_s02_ac17_*` (one offer failing on content among three → one dropped with code, two valued) | unit |
| S02-AC-18 | P5; BLUEPRINT §4 (Allowance, Usage), §5.3; CLARIFICATIONS X4; SPEC-05 S05-AC-13 | `test_s02_ac18_*` (usage summed into update; tiny allowance → spy shows no further call, usage `refused`, remaining offers neither valued nor dropped) | unit |
| S02-AC-19 | SEC-Q3; BLUEPRINT §9 adversarial fake mode; P3 | `test_s02_ac19_*` (adversarial mode → no invalid valuation persisted or in state) | unit |
| S02-AC-20 | DESIGN §3.3; ADR-003; ADR-010; BLUEPRINT ARCH-05, §8 (`relay_valuation` role) | `test_s02_ac20_*` (in-memory MCP client: tool list exact, invalid args → structured error, no internals; integration: DB role cannot write) | unit, integration |
| S02-AC-21 | DESIGN §5 phase 2, §6; P8 | `test_s02_ac21_*` (report shape on the 600-row seeded set); full holdout run | unit, eval |
| S02-AC-22 | DESIGN §5 phase 2; BLUEPRINT §6 P02 | `test_s02_ac22_*` (gate logic on constructed error vectors, min-n flagging; full run passes on seeded synth with fakes) | unit, eval |
| S02-AC-23 | DESIGN §3.2, §6 (calibration) | `test_s02_ac23_*` (Spearman and decile table present and deterministic) | unit, eval |
| S02-AC-24 | BLUEPRINT §9 determinism; R-05 §3 | `test_s02_ac24_*` (two full pipeline runs on the seeded set → equal predictions, weights, id, metrics) | unit |
| S02-AC-25 | ADR-015; factory pricing contract v1 (input fields and caps); SEC-Q3; SEC-SECRET | `test_s02_ac25_*` (fake HTTP transport records one request: path, `domain_id`, exactly five field keys, caps applied, sanitised, proxy headers present, no price/comparable/model keys) | unit |
| S02-AC-26 | ADR-015 ("only `result_kind == adapter` counts"); factory pricing contract v1 (output pattern, 1..99999); SEC-Q3 | `test_s02_ac26_*` (adapter response accepted as `.00`; each fallback kind, 129.5, 0, 100000, string value, missing field, unknown field, wrong `domain_id` or `contract_version`, 5xx, timeout → unavailable; 413 and 422 are not unavailable but `rejected`, S02-AC-32) | unit |
| S02-AC-27 | ADR-015 (bounded retries, cold start) | `test_s02_ac27_*` (scripted transport: fallback then adapter → estimate on attempt 2; always fallback → exactly `FACTORY_MAX_ATTEMPTS` requests, `unavailable` with `reason_code`; fake clock for backoff) | unit |
| S02-AC-28 | ADR-015 (outage policy); CLARIFICATIONS X15; SPEC-05 S05-AC-17, S05-AC-19 | `test_s02_ac28_*` (specialist, RAG, embedder, classical and store outages each fail the node with no drop recorded; re-run after recovery values every offer once) | unit |
| S02-AC-29 | ADR-015 (same-origin redirects, Modal 303 insight); SEC-SECRET; SEC-TRACE | `test_s02_ac29_*` (303 to another origin not followed, no second request carries the headers; same-origin redirect followed; captured logs, errors and tool results contain neither key nor secret) | unit |
| S02-AC-30 | ADR-004; CLARIFICATIONS X13; IDEM-01 | `test_s02_ac30_*` (activate → one active, previous superseded, actor/reason/time stamped; unknown id → error, no change; list includes `v0-equal`); integration: concurrent activations leave exactly one active row | unit, integration |
| S02-AC-31 | ADR-015 settings; SEC-SECRET; BLUEPRINT §8 | `test_s02_ac31_*` (each missing factory setting → start refused, message names the setting, contains no value) | unit |
| S02-AC-32 | ADR-015 (amended: input rejections drop the offer); CLARIFICATIONS D5; factory gateway error table (413 `body_too_large`, 422 `invalid_request` / `unknown_field`); SEC-Q3; X15 | `test_s02_ac32_*` (scripted transport: 422 `invalid_request`, 422 `unknown_field` and 413 for one of three offers → exactly one request for that offer, one drop `specialist_rejected` with the gateway code as detail, two offers valued, node succeeds; no fallback value used) | unit |

## Verification

| AC | Recipe |
|---|---|
| AC-6 | `uv run pytest -q -k ac06`; observe one specialist, one RAG and one classical call per new offer and a `Valuation` whose `blended` matches the active weights. `make e2e` then shows each surfaced card with three estimates and comparables. |
| S02-AC-1 | `uv run pytest -q -k s02_ac1_`; then `uv run relay synth --replace` twice against docker Postgres and compare the printed sha256 (equal) and the 14 category lines. |
| S02-AC-2 | `uv run pytest -q -k s02_ac2_`; observe zero overlap between training, fitting and holdout row ids. |
| S02-AC-3 | `uv run pytest -q -k s02_ac3_`; `uv run relay train` prints the definition hash, and the `stacker_versions` row carries it. |
| S02-AC-4 | `uv run pytest -q -k s02_ac4_` and `make integration` (`-m integration -k s02_ac4_`); observe k rows, category and cutoff respected, fill rows carry their own category. |
| S02-AC-5 | `uv run pytest -q -k s02_ac5_`; no comparable with `sold_at` ≥ the row's or equal id. |
| S02-AC-6 | `uv run pytest -q -k s02_ac6_`; mismatched width or model yields a refusal and no rows. |
| S02-AC-7 | `uv run pytest -q -k s02_ac7_`; live only on user request: `uv run pytest -q -m live -k s02_ac7_live` with `RELAY_SPECIALIST_PROVIDER=factory` and the factory settings set; observe a `result_kind` `adapter` estimate or an `unavailable` error, never a fallback value. |
| S02-AC-8 | `uv run pytest -q -k s02_ac8_`; stored `rag_cited_ids` ⊆ given ids, a log line per removed id. |
| S02-AC-9 | `uv run pytest -q -k s02_ac9_`; exactly two chat calls, then a `rag_invalid` or `rag_no_valid_citation` drop. |
| S02-AC-10 | `uv run pytest -q -k s02_ac10_`; drops carry the estimator name and bound. |
| S02-AC-11 | `uv run pytest -q -k s02_ac11_`; blended within [min, max] for every generated case. |
| S02-AC-12 | `uv run pytest -q -k s02_ac12_`; spread 13.50 and blended 406.13 give confidence `0.9668`. |
| S02-AC-13 | `uv run pytest -q -k s02_ac13_`. |
| S02-AC-14 | `uv run pytest -q -k s02_ac14_`; after two `relay train` runs on different data, both versions are listed and exactly one is `active`. |
| S02-AC-15 | `uv run pytest -q -k s02_ac15_`; every `valuations` row has a non-null `stacker_version` present in `stacker_versions`. |
| S02-AC-16 | `uv run pytest -q -k s02_ac16_`; integration: one row per `offer_id` after a forced node re-run. |
| S02-AC-17 | `uv run pytest -q -k s02_ac17_`. |
| S02-AC-18 | `uv run pytest -q -k s02_ac18_`; the update's usage has `refused` set and the guard (SPEC-05 fake) then stops the run with `budget_cost`. |
| S02-AC-19 | `uv run pytest -q -k s02_ac19_`. |
| S02-AC-20 | `uv run pytest -q -k s02_ac20_`; integration: a write attempt as `relay_valuation` fails. |
| S02-AC-21 | `uv run pytest -q -k s02_ac21_`; full: `uv run pytest -q -m eval -k s02_ac21_`, and `uv run relay train` prints n, MAE and 95% CI per category and model. |
| S02-AC-22 | `uv run pytest -q -k s02_ac22_`; full: `uv run pytest -q -m eval -k s02_ac22_` and `uv run relay train` exits 0 with the gate passed on the seeded synthetic history with fakes. |
| S02-AC-23 | `uv run pytest -q -k s02_ac23_`; `relay train` prints Spearman and the decile table. |
| S02-AC-24 | `uv run pytest -q -k s02_ac24_`; two `relay train` runs on the same synth print the same version id and metrics. |
| S02-AC-25 | `uv run pytest -q -k s02_ac25_`; the recorded request body has exactly `domain_id` and `fields` with five keys within caps. |
| S02-AC-26 | `uv run pytest -q -k s02_ac26_`; only the `adapter` case yields a price. |
| S02-AC-27 | `uv run pytest -q -k s02_ac27_`; request count equals `RELAY_FACTORY_MAX_ATTEMPTS` on persistent fallback. |
| S02-AC-28 | `uv run pytest -q -k s02_ac28_`; no `dropped` entry at stage `value` after an outage; the re-run values all offers. |
| S02-AC-29 | `uv run pytest -q -k s02_ac29_`; the cross-origin target receives no request; the secret string is absent from captured output. |
| S02-AC-30 | `uv run pytest -q -k s02_ac30_` and `make integration` (`-m integration -k s02_ac30_`); exactly one `active` row after any sequence of activations. |
| S02-AC-31 | `uv run pytest -q -k s02_ac31_`. |
| S02-AC-32 | `uv run pytest -q -k s02_ac32_`; the rejected offer has one `dropped` entry at stage `value` with reason `specialist_rejected`, the gateway saw one request for it, and the run's other offers have valuation rows. |

Constitution coverage: P1 (no valuation or gateway output selects an edge or tool: S02-AC-19,
S02-AC-20, S02-AC-26; topology test in P00), P3 (offer text quoted or capped, outputs validated:
S02-AC-8..10, S02-AC-19, S02-AC-25, S02-AC-26, S02-AC-32; scout isolation from sold history proved by
SPEC-01 under SEC-Q1), P4 (S02-AC-14, S02-AC-16, S02-AC-28, S02-AC-30), P5 (S02-AC-18; gateway
spend outside Relay budgets per CLARIFICATIONS D4), P6 (AC-6, S02-AC-15: evidence fields on every
valuation), P8 (S02-AC-1..3, S02-AC-21..24: frozen holdout, measured metrics). P2 and P7 are not
exercised here (no side effects; refit loop in SPEC-06).

## Amendment W1-1 (user decision, 2026-12-18)

The stacker gate is two-level. **Overall** (all holdout rows): the version is rejected unless the
upper bound of the 95% paired-bootstrap CI of (stacker MAE − best single-model MAE) is ≤
`0.02 ×` best single-model MAE. **Per category**: a category whose own fitted weights fail the same
check on its holdout rows (n ≥ 30), or that has holdout n < 30 or fewer than `STACKER_MIN_N` fit
rows, uses the **global** weights in that version; it is listed in `fallback_categories` with the
reason (`gate_failed`, `holdout_small`, `fit_small`). A version that passes the overall gate is
activated even when some categories fall back. S02-AC-13 and S02-AC-22 are read with this rule; the
evaluation report shows every category's result and whether it fell back.

## Amendment W4-1 (user decision, 2026-12-19)

The per-category check of Amendment W1-1 is made **out of fold on the stacker's own fit rows**,
not on the holdout. The fit rows (the validation slice, plus realised fit rows in a refit) are
ordered by `item_id` and dealt into 5 folds. Each row's stacker estimate comes from weights fitted
on the other folds, and each category is judged with the same paired check against its best
single model. A category falls back to the **global** weights when:

| Reason | Condition |
|---|---|
| `gate_failed` | The category fails the out-of-fold check. |
| `validation_small` | The category has fewer than 30 fit rows to judge. |
| `fit_small` | The category has fewer than `STACKER_MIN_N` fit rows, so it never had its own weights. |

The **frozen holdout plays no part in choosing fallbacks**. Its report is computed on the pruned
weights and is an honest estimate: a category that kept its own weights may show FAIL there, and
is reported as such. The overall holdout gate is unchanged and stays hard. `holdout_small` is
replaced by `validation_small`.
