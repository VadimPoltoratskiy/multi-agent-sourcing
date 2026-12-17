# SPEC-02: Valuation ensemble (specialist, RAG comparables, classical, stacker)
Status: draft
Area: valuation
Phases: P02
Owns: AC-6, S02-AC-1..S02-AC-24   Depends on: PLAN-00 (shared contracts BLUEPRINT §4.1, ports §4, fakes, migration runner), SPEC-01 (AC-5, the normalised offer), SPEC-05 (AC-13, guard and stop reasons), ADR-004, ADR-007, ADR-008, ADR-009, ADR-010, ADR-012

## Context

Consumers of this area's outputs: SPEC-03 (blended, spread and confidence for AC-7, AC-8 and
rank), SPEC-04 (estimates and comparables on the approval card, P6), SPEC-06 (stacker fit and
versioning reused by the monthly refit; valuation metrics in the eval report; the synthetic
generator reused for synthetic realised prices, SPEC-06 clarification 2).

Step 5 of the sourcing graph (DESIGN §3.1) turns each new, normalised offer into a resale
estimate with evidence and uncertainty. DESIGN §3.2 fixes the shape: three estimators (the
pricing LoRA specialist served by vLLM, a frontier model reasoning over 5 comparables retrieved
from Relay's own sold history, and an XGBoost classical pricer), combined by a per-category
non-negative stacker whose weights are learned and versioned (ADR-004), with the spread of the
three estimates as uncertainty. Comparables come only from Relay's own sold history, which for
this project is synthetic and seeded (ADR-007), stored in the same Postgres with pgvector
(ADR-008). The private sold history must never reach the scout (DESIGN §2.5, §3.3).

DESIGN §5 phase 2 and BLUEPRINT §6 (P02) set the acceptance bar: AC-6; MAE ± 95% CI per
category on a frozen holdout; the stacker at least as good as the best single model; estimate
bounds (SEC-Q3). DESIGN §6 adds calibration (does a larger spread mean a larger error?).

This spec covers: the synthetic sold history, the frozen holdout definition, comparables search,
the three estimators, the stacker (fit, versioning, apply), spread and confidence, estimate
bounds, the `valuation-mcp` server, the value node, the valuation metrics, and the `relay synth`
and `relay train` commands (BLUEPRINT §2.1).

## Goals / Non-goals

**Goals**
- G1. Every new offer that reaches the value node gets a `Valuation` with all three estimates,
  the blended estimate, spread, confidence, the comparables and the `stacker_version` used
  (AC-6, P6), or is recorded as dropped with a reason.
- G2. Every model output in this area is validated, range-checked and bounded before use
  (SEC-Q3, SEC-Q4); a compromised model cannot inflate an estimate past the bound or cite
  sold items it was not given.
- G3. The stacker is fitted per category on data none of the estimators trained on, versioned,
  and measured against each single model on a holdout frozen before training (ADR-004, P8).
- G4. Synthesis, training, fitting and evaluation are deterministic for a given seed.
- G5. All of it runs hermetically with fakes (default `RELAY_MODEL_PROVIDER=fake`,
  `RELAY_SPECIALIST_PROVIDER=fake`); real OpenAI/Anthropic via LiteLLM and the real vLLM LoRA
  specialist are opt-in behind settings (ADR-009).

**Non-goals**
- Training or fine-tuning the pricing LoRA adapter; it comes from the separate multi-domain
  fine-tuning design (DESIGN §3.2 "Specialist").
- The monthly refit schedule, realised-sale feedback and the full eval report: SPEC-06
  (BLUEPRINT P06). This spec provides the fit, versioning and metrics they reuse.
- Margin, risk thresholds and ranking: SPEC-03 (AC-7, AC-8). This spec computes spread and
  confidence; SPEC-03 applies `RELAY_MIN_CONFIDENCE` / `RELAY_MAX_SPREAD_RATIO`.
- Importing a real sold history; the pet project uses a synthetic one (ADR-007).
- Exposing `valuation-mcp` to buyers' own assistants: a deployment concern for the P06 deploy
  notes (BLUEPRINT review resolution, security #20). Locally it is a stdio child of the worker
  (ADR-010).
- Valuations with fewer than three estimates ("degraded" blends): AC-6 requires all three
  (see clarification 14).
- Hyperparameter search against the holdout.

## Actors and data provenance

| Input / actor | Origin | Trust | Handling |
|---|---|---|---|
| Normalised offer (title, category, brand, condition, summary, details) | normalise node (SPEC-01), derived from feed text through the scout and normalise models | untrusted | Re-validated at every boundary (value node, each `valuation-mcp` tool handler): caps, category in the closed enum, condition enum. Placed in model prompts only per SEC-Q4. Never selects a tool, edge or SQL fragment. |
| Offer price, quantity, `offer_id` | `Offer` in run state (SPEC-01, schema-validated) | untrusted | Used only for estimate bounds and as keys; price is not shown to the estimators (clarification 18). |
| Synth seed, synth size, category list, holdout definition | `RELAY_SEED`, settings, closed category list (P00), frozen holdout definition (P02) | trusted | Read by `relay synth` / `relay train` from config; holdout definition content-hashed and stamped on outputs. |
| Sold history rows and their embeddings | `sold_history` table (synthetic, ADR-007) | trusted-private | Read only by `valuation-mcp` (DB role `relay_valuation`, read-only) and by `relay train`. Never sent to the scout. Prices never written to traces or logs (SEC-TRACE). |
| Comparables returned for an offer | `valuation-mcp` `comparables` tool | trusted-private | Sent to the frontier model (third-party provider) inside the RAG prompt, to the run state and the card (SPEC-04). |
| Stacker weights and versions | `stacker_versions` table | trusted-private | Read by the value node through the stacker store; written only by `relay train` (and SPEC-06 refit). |
| Classical model artifact | produced by `relay train` in the gitignored artifacts area | trusted-private | Loaded by `valuation-mcp` only from the local trusted location, never from a URL or a model output; never a pickle. |
| Specialist output (vLLM LoRA or fake) | `price_specialist` | untrusted | Must be a decimal price matching the numeric pattern; range-checked and bounded (S02-AC-7, S02-AC-10). |
| Frontier-model RAG output (price + cited ids) | `RELAY_FRONTIER_MODEL` via the chat-model port | untrusted | Schema-validated with extra fields forbidden; cited ids filtered to the given set; price bounded (S02-AC-8..10). |
| Embedding vectors | `RELAY_EMBED_MODEL` via the embedder port (or the hashing fake) | untrusted | Width must equal `RELAY_EMBED_DIMS` and the sold-history index width; values finite (S02-AC-6). |
| `valuation-mcp` tool arguments | any MCP client (today only the worker) | untrusted | Validated inside each handler; structured errors without internals (S02-AC-20). |
| Budget allowance | run budget (SPEC-05) | trusted-private | Checked before each model call (S02-AC-18). |
| Clock | injected `now` (`RELAY_NOW` in tests) | trusted | Comparables cutoff and `valued_at`; never read directly. |

## Acceptance criteria (EARS)

| ID | Criterion |
|---|---|
| AC-6 | The system shall value each new offer with the specialist adapter, RAG comparables and the classical model, and combine them with the current stacker weights. |
| S02-AC-1 | When `relay synth` runs, the system shall generate the synthetic sold history from the seed and size in the frozen holdout definition, covering every category in the closed category list, such that two runs with the same seed and size produce byte-identical rows and the same content hash. |
| S02-AC-2 | The system shall assign each sold-history row to the train, validation or holdout slice only by its sale date against the split dates of the frozen holdout definition, train the classical pricer only on train rows, fit the stacker only on validation rows and use holdout rows only for evaluation. |
| S02-AC-3 | If the holdout definition is missing or fails validation, then `relay train` shall refuse to run and exit non-zero; otherwise the system shall stamp the definition's sha256 on every stacker version and every valuation metrics report it produces. |
| S02-AC-4 | When an offer is valued, the system shall retrieve `RELAY_COMPARABLES_K` comparables (default 5) from the sold history ordered by cosine similarity of embeddings, restricted to the offer's category and to items sold before the valuation time, applying the fallback of clarification 12 when the category has fewer than k rows. |
| S02-AC-5 | When estimates are produced for a sold-history row during stacker fitting or holdout evaluation, the system shall draw that row's comparables only from rows sold strictly before its sale date and never include the row itself. |
| S02-AC-6 | If an embedding's width differs from `RELAY_EMBED_DIMS`, or the configured embedding model or width differs from the one recorded for the sold-history index, then the system shall refuse the comparables search (and `valuation-mcp` shall refuse to start on a mismatch it detects at startup) without returning results. |
| S02-AC-7 | Where `RELAY_SPECIALIST_PROVIDER=vllm`, the system shall obtain the specialist estimate from the adapter `RELAY_VLLM_ADAPTER` at `RELAY_VLLM_API_BASE` and accept only a decimal price of at most 6 integer digits and 2 decimals; where it is `fake` (the default), the system shall obtain it from the deterministic fake specialist. |
| S02-AC-8 | If the frontier model's valuation output cites a comparable id that was not among the comparables given to it, then the system shall remove that id from the cited set and log the removal with `offer_id` and reason, so that the stored cited set is always a subset of the given comparable ids. |
| S02-AC-9 | If the frontier model's valuation output fails schema validation (extra fields, missing or non-numeric price, more cited ids than comparables given), then the system shall retry at most once with the original inputs and, if it fails again, not value that offer and record it as dropped with reason `rag_invalid`. |
| S02-AC-10 | If any of the specialist, RAG or classical estimates is not greater than 0 or exceeds `RELAY_EST_MAX_RATIO` × max(offer price, highest comparable sold price), then the system shall not value that offer and shall record it as dropped with reason `estimate_out_of_bounds`, naming the estimator and the bound. |
| S02-AC-11 | When all three estimates for an offer are valid, the system shall compute the blended estimate as the weighted sum of the three using the active stacker version's weights for the offer's category (that version's global weights when the category has none), with weights non-negative and summing to 1, so that the blended estimate lies between the minimum and maximum of the three. |
| S02-AC-12 | When a valuation is produced, the system shall attach spread = max − min of the three estimates and a confidence in [0, 1] computed from spread relative to the blended estimate, where a larger spread relative to the blended estimate never yields a higher confidence. |
| S02-AC-13 | When the stacker is fitted, the system shall fit non-negative, intercept-free weights over the three estimates per category on validation rows, normalise them to sum 1, use the global fit for every category with fewer than `RELAY_STACKER_MIN_N` validation rows, and use equal weights (1/3 each) when a fit yields all-zero weights. |
| S02-AC-14 | When a stacker fit completes, the system shall store it as a stacker version whose id is derived from its content, with per-category weights, per-category row counts and fallback markers, the holdout metrics, the holdout definition hash, the sold-history content hash and the classical model version, and shall keep every earlier version retrievable. |
| S02-AC-15 | The system shall record on every `Valuation`, and on its persisted valuation row, the `stacker_version` whose weights produced its blended estimate. |
| S02-AC-16 | If the value node runs again for an offer it already valued (a resumed or retried node), then the system shall hold exactly one valuation row for that `offer_id`, equal to the valuation in the run's state after the node completes. |
| S02-AC-17 | If one offer's valuation fails (invalid or out-of-bounds output, no comparables, an estimator timeout after retries), then the system shall record that offer as dropped at stage `value` with a reason code from the Contracts list and continue valuing the other offers of the run. |
| S02-AC-18 | When the value node completes, the system shall report in its state update the usage (tokens, cost, model) of every specialist, RAG and embedding call it caused; if a call's worst-case cost exceeds the remaining run allowance, then the system shall not make that call. |
| S02-AC-19 | While the fake chat model runs in adversarial mode, the system shall produce no valuation that contains an unvalidated field, a cited id outside the given comparables, or an estimate outside the S02-AC-10 bounds. |
| S02-AC-20 | The `valuation-mcp` server shall expose exactly the tools `price_specialist`, `comparables` and `price_classical`, perform no writes, validate every argument inside the handler and return invalid or failed calls as a structured error with a code and no stack trace, SQL, file path, setting value or secret. |
| S02-AC-21 | When the valuation evaluation runs, the system shall report for each category and overall, and for each of specialist, RAG, classical and stacker, the holdout row count, MAE and its 95% bootstrap confidence interval computed with the seeded method of the frozen holdout definition, flagging categories below the definition's minimum n. |
| S02-AC-22 | When the valuation evaluation runs, the system shall compare the stacker with the best single model per category and overall by a paired bootstrap of per-item absolute-error differences, and report the gate as passed only where the upper bound of the 95% interval of (stacker MAE − best single-model MAE) is at most the tolerance of clarification 8. |
| S02-AC-23 | When the valuation evaluation runs, the system shall report the Spearman rank correlation between spread and absolute error and the mean absolute error per spread decile, per category and overall. |
| S02-AC-24 | When synthesis, classical training, stacker fitting and evaluation run twice with the same seed and the same sold history, the system shall produce identical classical predictions, identical stacker weights and version id, and identical metrics. |

## Diagrams

Value node, per offer (all offers of the run in one node; failures isolated per offer):

```mermaid
flowchart TD
  IN["new normalised offer + offer price"] --> CMP["comparables: top-k by similarity,<br/>same category, sold before now"]
  IN --> SPEC["specialist estimate"]
  IN --> CLS["classical estimate"]
  CMP -- "no rows at all" --> D1["dropped: no_comparables"]
  CMP --> RAG["frontier model: price + cited ids<br/>(offer as untrusted data, comparables as data)"]
  RAG --> VAL{"schema valid?<br/>cited ids within given set?"}
  VAL -- "invalid after 1 retry" --> D2["dropped: rag_invalid / rag_no_valid_citation"]
  VAL -- ok --> B{"all three estimates above 0 and at most<br/>EST_MAX_RATIO x max(price, top comparable)?"}
  SPEC --> B
  CLS --> B
  B -- no --> D3["dropped: estimate_out_of_bounds"]
  B -- yes --> W["active stacker version:<br/>category weights or global fallback"]
  W --> BL["blended, spread, confidence"]
  BL --> OUT["Valuation stamped with stacker_version<br/>-> run state + valuations row (one per offer_id)"]
```

Runtime sequence across the trust boundary (DESIGN §3.3):

```mermaid
sequenceDiagram
  autonumber
  participant G as Value node (graph code)
  participant VM as valuation-mcp (no side effects)
  participant PG as Postgres (sold_history, stacker_versions, valuations)
  participant LLM as Frontier model (LiteLLM or fake)
  participant SP as Specialist (vLLM LoRA or fake)
  G->>VM: comparables(normalised offer, k, sold_before=now)
  VM->>PG: vector search (read-only role)
  VM-->>G: comparables + embedding usage
  G->>VM: price_specialist(normalised offer)
  VM->>SP: canonical summary as quoted data
  SP-->>VM: numeric string
  VM-->>G: price + usage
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
  HD["frozen holdout definition<br/>(seed, size, split dates, metric params)"] --> SY["relay synth<br/>seeded sold history"]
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
  G -- yes --> ACT["store version, activate"]
  G -- no --> KEEP["store version inactive,<br/>keep previous active, exit 1"]
```

Stacker version lifecycle:

```mermaid
stateDiagram-v2
  [*] --> Candidate: relay train (or SPEC-06 refit)
  Candidate --> Active: gate passed (atomic switch)
  Candidate --> Rejected: gate failed
  Active --> Superseded: a newer version activated
  Superseded --> Active: rollback (SPEC-06)
  Rejected --> Active: forced activation (SPEC-06)
```

## Contracts

All money is a decimal string with 2 decimal places in one currency (clarification 19). Field
names of shared contracts are fixed by PLAN-00 (BLUEPRINT §4.1); the examples below list the
information this spec requires. Additions to DESIGN §2.4 are change requests to PLAN-00
(clarification 15).

### Normalised offer (consumed; produced by SPEC-01)

Fields this spec reads. `release_year` is optional and requested from SPEC-01 for the "age"
feature (clarification 17).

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
Required: `sold_id`, `sold_price` (> 0), `sold_at` (DESIGN §2.4: "sold items with price and sale
date"); `title`, `category`, `condition`, `similarity` are proposed (clarification 15).

### Valuation (produced; DESIGN §2.4 plus proposed fields)

```json
{
  "offer_id": "9b2f6c1e4a...e07",
  "specialist": "412.00",
  "rag": "398.50",
  "classical": "405.10",
  "blended": "405.52",
  "spread": "13.50",
  "confidence": "0.9667",
  "comparables": [ { "sold_id": "sh-0004812", "...": "..." } ],
  "rag_cited_ids": ["sh-0004812", "sh-0011207"],
  "stacker_version": "stk-4be1c09a7d22"
}
```
- Required by DESIGN: `offer_id`, `specialist`, `rag`, `classical`, `blended`, `spread`,
  `comparables`, `stacker_version`. Proposed: `confidence`, `rag_cited_ids` (clarification 15).
- Invariants: each estimate > 0 and within the S02-AC-10 bound; min(estimates) <= `blended` <=
  max(estimates); `spread` = max − min >= 0; 0 <= `confidence` <= 1; `rag_cited_ids` ⊆ ids of
  `comparables`, non-empty (clarification 13); `comparables` length 1..k.
- `stacker_version` is either a fitted version id or the built-in `v0-equal` (clarification 10).

### Spread and confidence (consumed by SPEC-03)

- `spread` = max(specialist, rag, classical) − min(specialist, rag, classical) (DESIGN §2.4).
- spread ratio = `spread` / `blended`.
- `confidence` = clamp(1 − spread ratio, 0, 1), a decimal string with 4 decimals (proposed,
  clarification 6; matches SPEC-03 clarification 14). SPEC-03 fails `min_confidence` when
  `confidence` < `RELAY_MIN_CONFIDENCE` and `max_spread` when the spread ratio exceeds
  `RELAY_MAX_SPREAD_RATIO` (AC-8, S03-AC-7, owned by SPEC-03), and ranks by expected margin ×
  `confidence` (DESIGN §3.1).

### Frontier-model RAG exchange

Input, in order: a fixed system prompt stating that the offer is data; the normalised offer
(sanitised, JSON-encoded with `<`, `>`, `&` escaped, inside `<untrusted_content>` delimiters,
SEC-Q4); the k comparables as a JSON list (`sold_id`, `title`, `condition`, `sold_price`,
`sold_at`). Model role: frontier (`RELAY_FRONTIER_MODEL`). No tools (ADR-012).

Output (extra fields forbidden):
```json
{ "price": "401.00", "cited_ids": ["sh-0004812", "sh-0011207"] }
```
- `price`: decimal, > 0, then bounded (S02-AC-10). `cited_ids`: unique strings, at most k items;
  ids outside the given set removed and logged (S02-AC-8).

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
`k`: integer 1..`RELAY_COMPARABLES_K_MAX` (proposed 10). `sold_before` optional (default: now).
`exclude_ids` optional, at most 1 id, used only by training and evaluation (clarification 16).

`price_specialist`
```json
{ "offer": { "...normalised offer...": "" } }
```
→
```json
{ "price": "412.00", "usage": { "input_tokens": 180, "output_tokens": 6, "cost_usd": "0.000000", "model": "hosted_vllm/pricing" } }
```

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
{ "error": { "code": "invalid_input", "field": "k", "message": "k must be between 1 and 10" } }
```
Codes: `invalid_input`, `unavailable` (dependency down or timed out), `model_unavailable`
(classical artifact missing or mismatched, specialist endpoint unconfigured), `budget_refused`.

### Dropped-offer reason codes (stage `value`)

`no_comparables`, `rag_invalid`, `rag_no_valid_citation`, `estimate_out_of_bounds`,
`specialist_unavailable`, `classical_unavailable`, `rag_unavailable`, `budget_refused`. Each
drop log line carries `offer_id`, source, stage, reason code and, for bounds, the estimator name
and the bound; never offer text or comparable prices (SEC-TRACE).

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
`offer_id` (S02-AC-16).

`stacker_versions` row (shape aligned with the fields SPEC-06 requires of this record; SPEC-06
adds its own append-only activation records in migration 005):
```json
{
  "stacker_version": "stk-4be1c09a7d22",
  "status": "active",
  "fitted_at": "2026-12-17T09:00:00Z",
  "data_window": { "from": "2026-05-01", "to": "2026-08-14" },
  "rows": { "validation_slice": 2980, "realised": 0, "per_category": { "phones": 612, "vacuum": 31 } },
  "min_n": 50,
  "fallback_categories": ["vacuum"],
  "weights": {
    "phones": { "specialist": "0.36", "rag": "0.22", "classical": "0.42" },
    "__global__": { "specialist": "0.31", "rag": "0.27", "classical": "0.42" }
  },
  "weights_hash": "sha256:4be1c09a7d22...",
  "holdout_definition_hash": "sha256:5d1e...",
  "sold_history_hash": "sha256:a07c...",
  "classical_model_version": "xgb-71c0e3a2",
  "gate": { "metric": "mae_diff_vs_best_single", "ci95": ["-3.10", "0.42"], "tolerance_ratio": "0.02", "passed": true },
  "metrics": { "...S02-AC-21..23 report...": "" }
}
```
`status` ∈ `candidate`, `active`, `rejected`, `superseded` (same enum as SPEC-06); exactly one
`active` row once any version is activated. A category absent from `weights` uses `__global__`.
Weights are non-negative and sum to 1 per entry. `realised` is 0 for P02 fits (SPEC-06 refits add
realised sales).

### Frozen holdout definition (P8; changes only with user approval)

```json
{
  "definition_id": "valuation-holdout-v1",
  "synth": { "seed": 7, "size": 20000, "anchor_date": "2026-11-30", "months": 24,
             "categories": ["phones", "laptops", "audio", "kitchen", "vacuum", "tv"] },
  "split": { "train_before": "2026-05-01T00:00:00Z",
             "validation_before": "2026-08-15T00:00:00Z",
             "holdout_before": "2026-12-01T00:00:00Z" },
  "metrics": { "mae_ci": { "method": "BCa", "fallback": "percentile", "level": 0.95,
                           "resamples": 9999, "seed": 7, "min_n": 30 },
               "stacker_gate": { "tolerance_ratio": 0.02 } }
}
```
Values are the proposed defaults of clarifications 2, 3, 8 and 25. The categories list must equal
the closed category list (P00).

### CLI (BLUEPRINT §2.1)

`relay synth [--replace]` prints one summary line and one line per category, for example:
```
synth: 20000 rows, 6 categories, 2024-12-01..2026-11-30, seed 7, sha256 1f3c9a...
  phones 4012 | laptops 3488 | audio 3301 | kitchen 3170 | vacuum 2905 | tv 3124
```
`relay train [--sample N]` prints a per-category table (n, MAE and 95% CI for specialist, RAG,
classical, stacker; gate result), the calibration summary, then either
`stacker_version stk-4be1c09a7d22 active` (exit 0) or
`gate failed: <categories>; active version unchanged (<id>)` (exit 1). Flags and exit codes are
proposed (clarification 24).

### Settings (`RELAY_*`)

From BLUEPRINT §7: `SPECIALIST_PROVIDER` (fake|vllm), `VLLM_API_BASE`, `VLLM_ADAPTER`,
`VLLM_API_KEY`, `FRONTIER_MODEL`, `EMBED_MODEL` (text-embedding-3-small), `EMBED_DIMS` (1536),
`EST_MAX_RATIO`, `MIN_CONFIDENCE` / `MAX_SPREAD_RATIO` (applied by SPEC-03), `SEED`, `NOW`.
New, requested from PLAN-00 (clarification 20): `STACKER_MIN_N` (50), `COMPARABLES_K` (5),
`COMPARABLES_K_MAX` (10), `RAG_MAX_TOKENS` (1024), `TRAIN_SAMPLE` (300), `TRAIN_MAX_COST_USD` (10).

## Edge cases

| Case | Expected outcome |
|---|---|
| Empty feed / no new offers | The dedup router sends the run to `learn` (BLUEPRINT §5); the value node is not reached. If reached with an empty list it returns an empty update and makes no model call. |
| Duplicate offer | Never reaches the value node (AC-5, SPEC-01); the specialist, RAG and embedder spies record no call for it. |
| Price drop | New `offer_id` (DESIGN §3.1), valued afresh; its own valuation row. |
| Malformed or discount-only price, oversized page | Handled before this area by the scout (AC-3, AC-4, SPEC-01). |
| Category with fewer than k sold rows | Fallback of clarification 12; each comparable carries its own category. |
| No sold history at all (synth not run) | Every offer dropped with `no_comparables`; `relay train` refuses with a hint to run `relay synth`. |
| Category with no stacker weights in the active version | That version's global weights are used; the valuation records the same `stacker_version`. |
| No fitted stacker version yet | Built-in `v0-equal` weights (clarification 10). |
| All-zero NNLS solution | Equal weights 1/3 (S02-AC-13). |
| Category below `STACKER_MIN_N` validation rows | Global weights, marked `global_fallback` with its n. |
| RAG output invalid JSON or extra fields | One retry with original inputs, then dropped `rag_invalid` (S02-AC-9). |
| RAG cites only foreign ids | Foreign ids removed and logged; empty remaining set handled per clarification 13 (`rag_no_valid_citation`). |
| Estimate absurdly high (injected or compromised model) | Dropped `estimate_out_of_bounds` (S02-AC-10); spread with the other two estimators also lowers confidence. |
| Estimate absurdly low (e.g. 0.01) | Accepted if > 0 (clarification 26); it can only lower margin and confidence, so the offer is not surfaced by SPEC-03. |
| Specialist or frontier model timeout | Retries with backoff per ADR-009; a single offer still failing is dropped `*_unavailable` (S02-AC-17). |
| `valuation-mcp`, Postgres or a provider down for the whole node | Policy of clarification 14 (default: the node fails, the run stops with its checkpoint kept and is resumed per SPEC-05; offers are not dropped). |
| Budget allowance exhausted mid-node | No further model call (S02-AC-18); valuations already completed are returned; remaining offers handled per clarification 14b. |
| Kill switch on, breaker open | The guard skips the node (SPEC-05, AC-2, AC-13); nothing is valued. |
| Worker crash mid-node | On resume the node re-runs; exactly one valuation row per `offer_id` (S02-AC-16). |
| Embedding width or model mismatch | Comparables refused; `valuation-mcp` refuses to start (S02-AC-6). |
| Classical artifact missing or not the one the active stacker was fitted with | `price_classical` returns `model_unavailable`; policy per clarification 21. |
| Holdout definition edited after training | Its hash differs from the one stamped on versions and reports; changing it needs user approval (P8); `relay train` reports the new hash. |
| Holdout category with n < 30 | MAE and CI reported and flagged; not gated (clarification 8). |
| Degenerate bootstrap sample (all errors equal) | Percentile fallback; interval equals the point estimate. |
| `relay synth` re-run, same seed | Idempotent by `sold_id`: no duplicate rows, same hash. |
| `relay synth` with a different seed into a non-empty table | Refused unless `--replace` (clarification 24). |
| Identical refit (same data and seed) | Same content-derived version id; no new row (S02-AC-14, S02-AC-24). |
| Double Slack click, Slack retry, expired offer, unauthorised buyer | Not this area (SPEC-04). |

## Untrusted-input handling

| Untrusted input | Cap / normalise | Validate | How it may be used | Proved by |
|---|---|---|---|---|
| Normalised offer text (title, summary, details, brand) | SPEC-01 caps; re-sanitised (controls, bidi stripped) before every prompt (SEC-Q4) | category in the closed enum, condition enum, extra fields refused at each `valuation-mcp` handler | Quoted data inside `<untrusted_content>` after a fixed system prompt for the frontier model and the specialist (clarification 23); plain text for the embedder; never an edge, tool, SQL fragment or file name | S02-AC-19, S02-AC-20 |
| RAG output | max_tokens `RAG_MAX_TOKENS` | schema with extra fields forbidden; price > 0; cited ids ⊆ given set, ≤ k; bounds | A number and an id list stored as data; never control flow | S02-AC-8, S02-AC-9, S02-AC-10, S02-AC-19 |
| Specialist output | short numeric string | at most 6 integer digits and 2 decimals; bounds | A number | S02-AC-7, S02-AC-10 |
| Embedding vectors | none | width and finiteness | Similarity search parameter only (parameterised, SEC-SQL) | S02-AC-6 |
| `valuation-mcp` arguments | `k` ≤ `COMPARABLES_K_MAX`; text caps | schema per tool | As above; structured errors without internals | S02-AC-20 |
| Offer price | from validated `Offer` | `Offer` schema (SPEC-01) | Bound computation only | S02-AC-10 |

Lethal-trifecta position (DESIGN §3.3): the value node holds private data (comparables) and
untrusted-derived text but has no outbound tool and no ops client (SEC-Q2; import-linter contract
names the value node and `valuation-mcp`). The scout never receives comparables or sold history
(SEC-Q1, proved in SPEC-01).

## [NEEDS CLARIFICATION]

| # | Question | Proposed default | Affects |
|---|---|---|---|
| 1 | vLLM LoRA specialist: base model, adapter name and path, endpoint, API key, and is a GPU available? | Fake specialist (`RELAY_SPECIALIST_PROVIDER=fake`) until provided. When provided: `RELAY_VLLM_ADAPTER=pricing`, private-address endpoint, runtime LoRA loading off; the vLLM path is exercised only by a `live` test. Note: the adapter was trained on other data, so its accuracy on the synthetic history says little. | S02-AC-7, Settings |
| 2 | Synthetic history size, time span and categories? | 20,000 rows over 24 months ending 2026-11-30; categories phones, laptops, audio, kitchen, vacuum, tv (must equal the P00 closed category list); about 2% price outliers; hermetic unit tests use a 600-row seeded set. | S02-AC-1, holdout definition |
| 3 | Split proportions and seed? | Time split about 70/15/15 (train before 2026-05-01, validation before 2026-08-15, holdout before 2026-12-01); seed 7; recorded in the frozen holdout definition. | S02-AC-2, S02-AC-3 |
| 4 | `MIN_N` for a per-category stacker fit? | `RELAY_STACKER_MIN_N=50` validation rows; below it the global fit is used. No shrinkage toward global. | S02-AC-13 |
| 5 | `EST_MAX_RATIO` value? | 3.0 (estimate ≤ 3 × max(offer price, highest comparable sold price)). | S02-AC-10 |
| 6 | Confidence formula, and how `MIN_CONFIDENCE` relates to `MAX_SPREAD_RATIO`? | confidence = clamp(1 − spread/blended, 0, 1), 4-decimal string (same as SPEC-03 clarification 14). Note: with this formula SPEC-03's two rules are equivalent at its proposed defaults (`MIN_CONFIDENCE=0.65`, `MAX_SPREAD_RATIO=0.35`); keep both as SPEC-03 proposes, or redefine confidence (e.g. also using calibration from S02-AC-23) later. | S02-AC-12, SPEC-03 S03-AC-7 |
| 7 | Frontier model id and output budget for RAG? | `RELAY_FRONTIER_MODEL=anthropic/claude-sonnet-5-5` (alternative `openai/gpt-6.2-sol`); `RELAY_RAG_MAX_TOKENS=1024` (Sonnet 5.5 cannot disable thinking); lowest effort setting the provider allows. | S02-AC-9, S02-AC-18 |
| 8 | Tolerance for "stacker ≥ best single model"? | Per category with holdout n ≥ 30, and overall: upper bound of the 95% paired-bootstrap interval of (stacker MAE − best single MAE) ≤ 0.02 × best single MAE. Categories with n < 30 reported and flagged, not gated. The best single model is chosen per category on the holdout (conservative for the stacker). | S02-AC-22 |
| 9 | What happens when a new fit fails the gate? | Stored with status `rejected`; the previous active version stays active; `relay train` exits 1. (SPEC-06 owns forced activation and rollback.) | S02-AC-14, CLI |
| 10 | Which weights apply before any fit exists (fresh install, `relay demo` with fakes)? | A built-in version `v0-equal` (1/3 each, all categories) recorded as `stacker_version`. | S02-AC-11, S02-AC-15 |
| 11 | Stacker version id format? | `stk-` + first 12 hex of sha256 over the canonical JSON of weights, per-category n, `min_n`, holdout definition hash, sold-history hash and classical model version (`fitted_at` excluded). Identical fit → same id, no new row (matches SPEC-06 "hash equals active → no change"). SPEC-06's `sv-0004` examples are illustrative. | S02-AC-14, S02-AC-24 |
| 12 | Comparables fallback when the category has fewer than k rows? | Fill the remaining slots from other categories by similarity (each comparable carries its category); if the whole history has no row sold before the cutoff, drop the offer `no_comparables`. | S02-AC-4 |
| 13 | RAG output whose cited ids are all foreign (empty after filtering)? | Treated as invalid: one retry, then dropped `rag_no_valid_citation`. | S02-AC-8, S02-AC-9 |
| 14 | Failure policy: (a) whole-node outage of `valuation-mcp`, Postgres or a provider; (b) allowance exhausted mid-node. Also: should offers dropped at `value` count as seen by dedup? | (a) The node fails without dropping offers; the run stops with its checkpoint kept and is resumed per SPEC-05, so transient outages never lose offers. Single-offer failures after retries are dropped (S02-AC-17). (b) Completed valuations returned; the node sets the budget stop reason, remaining offers stay unvalued in the checkpoint. Dedup treatment of dropped offers is for SPEC-01 (default: they count as seen, so they are not re-paid). | S02-AC-17, S02-AC-18, SPEC-01, SPEC-05 |
| 15 | Contract additions (PLAN-00 change request): `Valuation.confidence`, `Valuation.rag_cited_ids`; `Comparable` fields beyond id, price and date? | Add both to `Valuation`; `Comparable` = `sold_id`, `title`, `category`, `condition`, `sold_price`, `sold_at`, `similarity`. | Contracts, SPEC-03, SPEC-04 |
| 16 | Port change requests (PLAN-00): the comparables search needs an optional sale-date cutoff and an excluded id (leakage control), and both comparables search and the classical pricer embed text (model calls) but take no allowance and return no usage (BLUEPRINT §4 rule). | Add optional `sold_before` and `exclude_ids` to comparables search; add allowance and usage to both; embed each offer once per value-node call. | S02-AC-5, S02-AC-18 |
| 17 | DESIGN §3.2 lists "age" as a classical feature; the normalised offer has no age field. | Synth generates `release_year`; SPEC-01 adds optional `release_year` to the normalised offer (null when unknown); the classical pricer treats null as missing. If SPEC-01 declines, the feature is dropped (a recorded deviation from DESIGN §3.2). | Classical pricer, SPEC-01 |
| 18 | Do the estimators see the offer's asking price? DESIGN says the frontier model "sees the offer". | No: the specialist and RAG prompts omit the asking price to avoid anchoring on the seller's price; it is used only for bounds (and margin in SPEC-03). | S02-AC-10, RAG contract |
| 19 | Currency? | One currency (USD) for offers, sold history and costs; no conversion. | Contracts |
| 20 | New settings not in BLUEPRINT §7 | Request from PLAN-00: `STACKER_MIN_N=50`, `COMPARABLES_K=5`, `COMPARABLES_K_MAX=10`, `RAG_MAX_TOKENS=1024`, `TRAIN_SAMPLE=300`, `TRAIN_MAX_COST_USD=10`. | Settings |
| 21 | Classical artifact missing, or its version differs from the one the active stacker version was fitted with? | `valuation-mcp` refuses to start and prints a hint to run `relay train`; under clarification 14a the run stops and is resumed later. | S02-AC-20, edge cases |
| 22 | `relay demo` without Postgres (P00 flow) after P02 lands: what backs valuation? | In-memory seeded 600-row history with hashing embeddings, fixed-table classical fake, fake specialist, `v0-equal` stacker. | AC-6 demo path |
| 23 | SEC-Q4 wraps all offer-derived text in `<untrusted_content>`, but the LoRA specialist was trained on a plain canonical-summary prompt. | Apply SEC-Q4 to the specialist too (the canonical summary sits inside the delimiters); its output is a regex-constrained number, so injection impact is bounded anyway. Revisit by BLUEPRINT change if live accuracy suffers. | S02-AC-7, SEC-Q4 |
| 24 | CLI flags and exit codes for `relay synth` / `relay train`? | `relay synth [--replace]` (seed and size from the holdout definition; a different seed into a non-empty table is refused without `--replace`); `relay train [--sample N]`; exit 0 success, 1 gate failed or refused, 2 not implemented (BLUEPRINT §2.1). | CLI |
| 25 | Bootstrap settings? | BCa, 95%, 9,999 resamples, seed 7, percentile fallback on degenerate samples, minimum n 30 for gating; hermetic shape tests may use 999 resamples on the 600-row set. Frozen in the holdout definition. | S02-AC-21, S02-AC-22 |
| 26 | Lower bound on estimates beyond > 0? | None: a low estimate can only suppress an offer. | S02-AC-10 |
| 27 | Should calibration gate anything? | Report only (Spearman and deciles); no gate in P02. SPEC-06 may add one. | S02-AC-23 |
| 28 | Training and evaluation with real models cost money (RAG on every validation and holdout row). | Default `relay train` with fakes. With `RELAY_MODEL_PROVIDER=litellm`, RAG estimates are computed on a seeded sample of `TRAIN_SAMPLE=300` rows per slice and the run stops at `TRAIN_MAX_COST_USD=10`; the live run happens only on user request. | S02-AC-21, S02-AC-22 |
| 29 | Fake estimators (P00 change request): the fake chat model's RAG handler and the fake specialist must have distinct, deterministic error profiles against the synthetic truth, or the hermetic gate is meaningless. | Fake RAG: median of the given comparables' prices with a condition adjustment, citing every given id; fake specialist: seeded function of category, brand and condition with a category-dependent bias; classical is the real XGBoost in train and eval. | S02-AC-21, S02-AC-22, AC-6 |
| 30 | Valuation row on a re-run: first-wins or replace? | Replace (upsert by `offer_id`), so the row always equals the checkpointed state. | S02-AC-16 |
| 31 | UX: show an uncertainty band (for example blended ± spread) on the approval card? | Out of scope. | SPEC-04 |
| 32 | UX: per-category valuation dashboard or drift monitor? | Out of scope (P05 dashboards, SPEC-06 monitoring). | none |
| 33 | UX: expose `valuation-mcp` to buyers' own assistants? | Out of scope; deploy notes in P06. | none |

## Traceability

| AC | Source | Evidence (test pattern) | Marker |
|---|---|---|---|
| AC-6 | DESIGN §2.3, §3.2; ADR-004; P6 | `test_ac06_*` (value node with fakes: three estimates, blend with active weights, valuation fields and comparables present; spies show one call per estimator per offer) | unit |
| S02-AC-1 | ADR-007; BLUEPRINT §9 determinism; P8 | `test_s02_ac1_*` (two generations same seed → same bytes and hash; different seed → different hash; all categories present) | unit |
| S02-AC-2 | DESIGN §3.2 ("validation slice"); R-05 §4, §7 gotcha 6; P8 | `test_s02_ac2_*` (slice assignment by date; training and fitting inputs contain no row of another slice) | unit |
| S02-AC-3 | BLUEPRINT §2 (holdout definition frozen before training), §9 frozen data; P8 | `test_s02_ac3_*` (missing / invalid definition refused; hash on version and report) | unit |
| S02-AC-4 | DESIGN §3.2 ("5 comparables"); ADR-008; SEC-SQL | `test_s02_ac4_*` (in-memory: k, category, cutoff, fallback); `test_s02_ac4_*` integration on pgvector (thin category still returns k rows, cosine order, embedding passed as a parameter) | unit, integration |
| S02-AC-5 | R-05 §4 and gotcha 6 | `test_s02_ac5_*` (training comparables never include self or later sales) | unit |
| S02-AC-6 | ADR-008; ADR-009 | `test_s02_ac6_*` (wrong width or model refused; server start refused) | unit |
| S02-AC-7 | DESIGN §3.2; ADR-009; R-03 §5 | `test_s02_ac7_*` (fake default; pattern rejects non-numeric, > 6 digits, 3 decimals); `test_s02_ac7_live_*` against a real vLLM endpoint | unit, live |
| S02-AC-8 | SEC-Q3; DESIGN §3.2 | `test_s02_ac8_*` (foreign ids removed and logged; stored set ⊆ given) | unit |
| S02-AC-9 | SEC-Q3; ADR-009 | `test_s02_ac9_*` (extra field, missing price, too many ids → one retry → `rag_invalid`) | unit |
| S02-AC-10 | SEC-Q3 (estimate bounds); BLUEPRINT §7 Bounds | `test_s02_ac10_*` (0, negative, just above and at the bound, per estimator) | unit |
| S02-AC-11 | ADR-004; DESIGN §3.2 | `test_s02_ac11_*` (category weights, global fallback, convexity property over seeded random estimates) | unit |
| S02-AC-12 | DESIGN §2.4 (spread), §3.2 ("large spread lowers confidence") | `test_s02_ac12_*` (spread arithmetic; confidence in [0,1]; monotonic in spread ratio) | unit |
| S02-AC-13 | ADR-004; R-05 §4 | `test_s02_ac13_*` (non-negative, sum 1, MIN_N fallback, all-zero → equal) | unit |
| S02-AC-14 | ADR-004; DESIGN §3.2 ("weights are versioned"); IDEM-01 | `test_s02_ac14_*` (content-derived id, fields stored, previous version retrievable, at most one active); `test_s02_ac14_*` integration on `stacker_versions` | unit, integration |
| S02-AC-15 | DESIGN §2.4; ADR-004; SEC-TRACE | `test_s02_ac15_*` (state and persisted row carry the version actually applied, including `v0-equal`) | unit, integration |
| S02-AC-16 | IDEM-01; P4; BLUEPRINT §5.5 | `test_s02_ac16_*` (node run twice → one row; integration upsert on `valuations`) | unit, integration |
| S02-AC-17 | DESIGN §3.4; BLUEPRINT §4.1 `DroppedOffer` | `test_s02_ac17_*` (one failing offer among three → one dropped with code, two valued) | unit |
| S02-AC-18 | P5; BLUEPRINT §4 (Allowance, Usage), §5.3 | `test_s02_ac18_*` (usage summed into update; tiny allowance → spy shows no call) | unit |
| S02-AC-19 | SEC-Q3; BLUEPRINT §9 adversarial fake mode; P3 | `test_s02_ac19_*` (adversarial mode → no invalid valuation persisted or in state) | unit |
| S02-AC-20 | DESIGN §3.3; ADR-003; ADR-010; BLUEPRINT ARCH-05, §8 (`relay_valuation` role) | `test_s02_ac20_*` (in-memory MCP client: tool list exact, invalid args → structured error, no internals; integration: DB role cannot write) | unit, integration |
| S02-AC-21 | DESIGN §5 phase 2, §6; P8 | `test_s02_ac21_*` (report shape on the 600-row seeded set); full holdout run | unit, eval |
| S02-AC-22 | DESIGN §5 phase 2; BLUEPRINT §6 P02 | `test_s02_ac22_*` (gate logic on constructed error vectors; full run passes on seeded synth with fakes) | unit, eval |
| S02-AC-23 | DESIGN §3.2, §6 (calibration) | `test_s02_ac23_*` (Spearman and decile table present and deterministic) | unit, eval |
| S02-AC-24 | BLUEPRINT §9 determinism; R-05 §3 | `test_s02_ac24_*` (two full pipeline runs on the seeded set → equal predictions, weights, id, metrics) | unit |

## Verification

| AC | Recipe |
|---|---|
| AC-6 | `uv run pytest -q -k ac06`; observe one specialist, one RAG and one classical call per new offer and a `Valuation` whose `blended` matches the active weights. `make e2e` then shows each surfaced card with three estimates and comparables. |
| S02-AC-1 | `uv run pytest -q -k s02_ac1_`; then `uv run relay synth --replace` twice against docker Postgres and compare the printed sha256 (equal). |
| S02-AC-2 | `uv run pytest -q -k s02_ac2_`; observe zero overlap between training, fitting and holdout row ids. |
| S02-AC-3 | `uv run pytest -q -k s02_ac3_`; `uv run relay train` prints the definition hash, and the `stacker_versions` row carries it. |
| S02-AC-4 | `uv run pytest -q -k s02_ac4_` and `make integration` (`-m integration -k s02_ac4_`); observe k rows, category and cutoff respected, fallback marked. |
| S02-AC-5 | `uv run pytest -q -k s02_ac5_`; no comparable with `sold_at` ≥ the row's or equal id. |
| S02-AC-6 | `uv run pytest -q -k s02_ac6_`; mismatched width or model yields a refusal and no rows. |
| S02-AC-7 | `uv run pytest -q -k s02_ac7_`; live only on user request: `uv run pytest -q -m live -k s02_ac7_live` with the vLLM settings set. |
| S02-AC-8 | `uv run pytest -q -k s02_ac8_`; stored `rag_cited_ids` ⊆ given ids, a log line per removed id. |
| S02-AC-9 | `uv run pytest -q -k s02_ac9_`; exactly two chat calls, then a `rag_invalid` drop. |
| S02-AC-10 | `uv run pytest -q -k s02_ac10_`; drops carry the estimator name and bound. |
| S02-AC-11 | `uv run pytest -q -k s02_ac11_`; blended within [min, max] for every generated case. |
| S02-AC-12 | `uv run pytest -q -k s02_ac12_`. |
| S02-AC-13 | `uv run pytest -q -k s02_ac13_`. |
| S02-AC-14 | `uv run pytest -q -k s02_ac14_`; after two `relay train` runs on different data, both versions are listed and exactly one is `active`. |
| S02-AC-15 | `uv run pytest -q -k s02_ac15_`; every `valuations` row has a non-null `stacker_version` present in `stacker_versions` or equal to `v0-equal`. |
| S02-AC-16 | `uv run pytest -q -k s02_ac16_`; integration: one row per `offer_id` after a forced node re-run. |
| S02-AC-17 | `uv run pytest -q -k s02_ac17_`. |
| S02-AC-18 | `uv run pytest -q -k s02_ac18_`. |
| S02-AC-19 | `uv run pytest -q -k s02_ac19_`. |
| S02-AC-20 | `uv run pytest -q -k s02_ac20_`; integration: a write attempt as `relay_valuation` fails. |
| S02-AC-21 | `uv run pytest -q -k s02_ac21_`; full: `uv run pytest -q -m eval -k s02_ac21_`, and `uv run relay train` prints n, MAE and 95% CI per category and model. |
| S02-AC-22 | `uv run pytest -q -k s02_ac22_`; full: `uv run pytest -q -m eval -k s02_ac22_` and `uv run relay train` exits 0 with the gate passed on the seeded synthetic history with fakes. |
| S02-AC-23 | `uv run pytest -q -k s02_ac23_`; `relay train` prints Spearman and the decile table. |
| S02-AC-24 | `uv run pytest -q -k s02_ac24_`; two `relay train` runs on the same synth print the same version id and metrics. |

Constitution coverage: P1 (no valuation output selects an edge or tool: S02-AC-19, S02-AC-20;
topology test in P00), P3 (offer text quoted, outputs validated: S02-AC-8..10, S02-AC-19; scout
isolation from sold history proved by SPEC-01 under SEC-Q1), P4 (S02-AC-14, S02-AC-16), P5
(S02-AC-18), P6 (AC-6, S02-AC-15: evidence fields on every valuation), P8 (S02-AC-1..3,
S02-AC-21..24: frozen holdout, measured metrics). P2 and P7 are not exercised here (no side
effects; refit loop in SPEC-06).
