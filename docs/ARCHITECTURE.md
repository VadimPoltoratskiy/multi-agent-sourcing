# Relay: what is implemented

These diagrams show the system as built, not as designed. The design rationale is in
[DESIGN.md](../DESIGN.md), and the binding layer rules are in [BLUEPRINT.md](BLUEPRINT.md). Each
diagram covers one view, so none of them grows too large to read:

1. [Processes and trust boundaries](#1-processes-and-trust-boundaries)
2. [The sourcing graph](#2-the-sourcing-graph)
3. [Inside one node: the guard](#3-inside-one-node-the-guard)
4. [Valuation ensemble](#4-valuation-ensemble)
5. [Approval: interrupt, decision, draft PO](#5-approval-interrupt-decision-draft-po)
6. [Learning loop and evaluation](#6-learning-loop-and-evaluation)
7. [Code layers and import rules](#7-code-layers-and-import-rules)
8. [Data model and database roles](#8-data-model-and-database-roles)

---

## 1. Processes and trust boundaries

Relay runs as separate processes. Every process loads only its own settings and secrets, and
each database login has only the grants its job needs. Models are never given tools (ADR-012):
the graph code decides what to call, and side effects go through the ops server only after a
human approval is recorded.

```mermaid
flowchart LR
  subgraph Untrusted["Untrusted input"]
    FEEDS[["Deal feeds, supplier pages,<br/>price lists (RSS / HTTPS / fixtures)"]]
  end

  subgraph Worker["Worker: relay run / relay schedule"]
    GRAPH["LangGraph StateGraph<br/>10 nodes, each wrapped by the guard"]
  end

  subgraph Children["MCP stdio children (fresh cwd, env allow-list)"]
    FMCP["feeds-mcp<br/>list_items · read_pricelist · fetch_page<br/>no DB, no keys"]
    VMCP["valuation-mcp<br/>price_specialist · comparables · price_classical"]
    OMCP["ops-mcp<br/>post_approval_card · update_card<br/>create_draft_po · post_confirmation"]
  end

  subgraph Deciders["Decider processes"]
    DEC["relay decide (console)"]
    SLK["relay serve-slack (Bolt)"]
    EXP["relay expire (sweep)"]
  end

  subgraph Models["Model providers (via LiteLLM)"]
    LLM["Anthropic / OpenAI<br/>small + frontier models"]
    FAC["Factory gateway<br/>LoRA specialist (optional)"]
  end

  PG[("Postgres 17 + pgvector<br/>checkpoints · offers · valuations<br/>approvals · ops · learning")]
  BUYER(("Buyer"))

  FEEDS -->|"guarded fetch: SSRF checks,<br/>robots.txt, pacing"| FMCP
  FMCP --> GRAPH
  GRAPH -->|"quoted, untrusted-tagged text;<br/>schema-validated output"| LLM
  GRAPH --> VMCP
  VMCP --> FAC
  VMCP --> PG
  GRAPH -->|"approval branch only"| OMCP
  OMCP -->|"card (console or Slack)"| BUYER
  BUYER -->|"approve / edit / reject"| DEC
  BUYER --> SLK
  DEC -->|"resume by interrupt id"| GRAPH
  SLK --> GRAPH
  EXP --> GRAPH
  GRAPH <-->|"AsyncPostgresSaver<br/>durability=sync"| PG
  OMCP --> PG
```

| Boundary | How it is enforced |
|---|---|
| Quarantined scout (SEC-Q1) | The scout's dependencies are exactly `FeedsClient` and `ChatModel`. It has no store, comparables or ops. |
| Side effects only after approval (SEC-Q2, INV-AC10) | Only the `approval` and `act` nodes can reach `OpsClient` (an import-linter contract). The database refuses a draft PO that has no approve or edit decision. |
| Model output (SEC-Q3) | Every model reply is parsed into a pydantic schema and range-checked. It is never used to choose an edge. |
| Untrusted text in prompts (SEC-Q4) | Untrusted text is wrapped in `<untrusted_content>`, with `<`, `>` and `&` escaped. |
| Network (SEC-NET) | One `GuardedFetcher` handles all fetching: a host allow-list, resolve-and-pin to a public IP, byte and time caps, robots.txt, and per-source pacing. |
| Secrets (SEC-SECRET) | Settings and secrets are loaded per process. Children get an env allow-list and a fresh working directory without `.env`. |

---

## 2. The sourcing graph

The graph is fixed (ADR-001): the same ten nodes in the same order on every run. Before a run starts, `relay run` and `relay schedule` skip it when the source's breaker is open, a kill switch is on, or the source already has a run in progress. Each router sends the run to `END` when the run has stopped (budget, kill switch or node failure) or has nothing left to do. `rank` fans out one approval branch per opportunity with `Send`, and each branch
pauses on its own `interrupt()`.

```mermaid
flowchart TD
  PRE["pre-run check in relay run / schedule<br/>breaker open? killed? overlap?"] -->|skip| SKIP((skipped run))
  PRE -->|go| START((START)) --> trigger
  trigger["trigger<br/>fix the run budget"] -->|ok| scout
  trigger -->|stopped| END1((END))
  scout["scout (small model)<br/>≤1 offer per item, price grounded in text"] --> dedup
  dedup["dedup<br/>offer_id = sha256(source, canonical url, price, qty)"] -->|new offers| normalise
  dedup -->|nothing new| learn
  normalise["normalise (small model)<br/>category · brand · condition"] --> value
  value["value<br/>specialist + RAG + XGBoost → stacker"] --> margin_risk
  margin_risk["margin_risk<br/>fees · reserves · min margin<br/>min confidence · restricted terms"] -->|survivors| critic
  margin_risk -->|none passed| learn
  critic["critic (frontier model)<br/>red flags with verbatim quotes"] --> rank
  rank["rank<br/>score order · category cap · shortlist N"] -->|"Send × N"| approval
  rank -->|empty shortlist| learn
  approval["approval branch<br/>post card → interrupt() → act"] --> learn
  learn["learn<br/>learn_rows · run_outcomes"] --> END2((END))
```

What each node writes to the checkpointed `SourcingState`:

| Node | Reads | Writes | Model |
|---|---|---|---|
| trigger | global limits, source overrides | `budget` (fixed at the run id's timestamp) | – |
| scout | feed items via feeds-mcp | `offers`, `dropped` (`no_offer`, `price_not_grounded`, …) | small |
| dedup | `offers` table | `new_offer_ids` | – |
| normalise | offers | `normalised` | small |
| value | valuation-mcp, stacker | `valuations` (blended, spread, confidence) | frontier (RAG) |
| margin_risk | fee table, risk config | `candidates`, drops (`min_margin`, `min_confidence`, …) | – |
| critic | candidates | `verdicts` (flag, quote) | frontier |
| rank | candidates, verdicts | `opportunities` | – |
| approval | one opportunity | decision; a draft PO via `act` when approved | – |
| learn | stored decisions | `learn_rows`, `run_outcomes` | – |

---

## 3. Inside one node: the guard

The guard wraps every node. It owns retries, budgets, breakers, tracing and alerts, so node
bodies stay small and deterministic.

```mermaid
flowchart LR
  IN(("node call")) --> KS{"kill switch<br/>on?"}
  KS -->|yes| STOP["stop_reason = killed"]
  KS -->|no| AL["compute allowance<br/>(tokens, cost, steps, deadline)"]
  AL --> BODY["node body<br/>(NodeContext carries allowance)"]
  BODY -->|ok| METER["record model_usage<br/>and run_budgets"]
  BODY -->|retryable error| RETRY{"attempts<br/>left?"}
  RETRY -->|yes| AL
  RETRY -->|no| STOP3["stop_reason = node_failed<br/>+ alert"]
  METER --> OVER{"budget<br/>exhausted?"}
  OVER -->|yes| STOP2["stop_reason = budget<br/>+ alert"]
  OVER -->|no| OUT(("state update"))
```

- **Budgets.** Per run and per source: tokens, USD cost, steps, deadline, items and fetches. Each model call is priced from `model_prices` before it is sent, and an unpriced model is refused (`model_unpriced`).
- **Breaker.** Per source. Each finished run counts one outcome; after `RELAY_BREAKER_FAILURES` failures the breaker opens and `relay run` and `relay schedule` skip that source until the cooldown ends, while the other sources keep running.
- **Kill switch.** `relay kill on|off|status [--source …]` stops everything, or one source.
- **Tracing.** One span per node, exported to off, console, OTLP or LangSmith. Content is not traced unless `RELAY_TRACE_CONTENT` is set.

---

## 4. Valuation ensemble

```mermaid
flowchart LR
  OFF["normalised offer"] --> EMB["embed<br/>(text-embedding-3-small<br/>or hashing fake)"]
  EMB --> KNN[("pgvector HNSW<br/>Relay's own sold history")]
  KNN -->|"k comparables"| RAG["RAG estimate (frontier)<br/>price of ONE unit +<br/>cited comparable ids"]
  OFF --> SPEC["specialist<br/>LoRA via factory gateway<br/>(or seeded stand-in)"]
  OFF --> XGB["XGBoost on embeddings<br/>(classical)"]
  RAG --> BND{"each estimate ≤ 3 ×<br/>max(price, top comparable)?"}
  SPEC --> BND
  XGB --> BND
  BND -->|no| DROP["drop: estimate_out_of_bounds"]
  BND -->|yes| STK["per-category NNLS stacker<br/>(global weights as fallback)"]
  STK --> VAL["blended price<br/>spread = estimator disagreement<br/>confidence from spread"]
```

- **RAG checks.** The RAG reply must cite comparable ids that were actually given. Otherwise the offer is dropped with `rag_no_valid_citation`.
- **Stacker versions.** Each version is content-addressed (`stk-…`) and activated atomically. A version is activated only if the stacker is at least as good as the best single model on the frozen holdout, using a paired bootstrap CI. A category whose own weights fail that check out of fold on the validation rows (5 folds) uses the global weights. The holdout plays no part in that choice, so its per-category numbers are honest (decisions W1-1 and W4-1).
- **Confidence.** `margin_risk` drops offers whose confidence is below `RELAY_MIN_CONFIDENCE` (default 0.65).

---

## 5. Approval: interrupt, decision, draft PO

Approval is durable: the run is checkpointed in Postgres while it waits, so a restart loses
nothing. Every resume path (console, Slack, expiry sweep) goes through one decision function,
keyed by the interrupt id.

```mermaid
sequenceDiagram
  autonumber
  participant G as Graph (approval branch)
  participant O as ops-mcp
  participant DB as Postgres
  participant B as Buyer
  participant D as Decider (relay decide / serve-slack / expire)

  G->>O: post_approval_card(opportunity)
  O->>DB: insert approval_cards (idempotent per offer)
  O-->>B: card (console or Slack Block Kit)
  G->>DB: interrupt() — checkpoint, run paused
  B->>D: approve / edit quantity / reject (+reason)
  D->>DB: check buyer category + max_po, insert decisions (append-only)
  D->>G: Command(resume={interrupt_id: offer_id})
  G->>DB: load the stored decision (never the Slack payload)
  alt approve or edit
    G->>O: create_draft_po(offer_id)
    O->>DB: insert draft_po (FK + CHECK need an approve/edit decision)
    G->>O: post_confirmation(offer_id)
  else reject or expired
    G->>O: update_card(rejected / expired)
  end
  O->>DB: approval_log (card_posted … draft_po_created … confirmation_posted)
```

Idempotency (IDEM-01):
- The card, the PO id and the confirmation are each keyed by `offer_id`, so a double click or a Slack retry still produces exactly one PO.
- Code before `interrupt()` runs again on resume, which is why posting the card is idempotent (`card_reused` in the log).
- A per-offer advisory lock, on a dedicated connection, serializes racing decisions.

---

## 6. Learning loop and evaluation

```mermaid
flowchart LR
  RUN["graph run"] -->|learn node| LR[("learn_rows<br/>run_outcomes")]
  CSV[/"realised sales CSV"/] -->|relay sales import| RS[("realised_sales")]
  SYN[/"relay synth"/] --> SH[("sold_history<br/>20,000 synthetic rows")]
  SH -->|relay train| XG["XGBoost artifact<br/>artifacts/classical"]
  SH --> FIT["fit stacker"]
  RS --> FIT
  LR --> FIT
  FIT -->|relay refit| GATE{"SPEC-02 gate on frozen holdout<br/>AND paired gate vs active"}
  GATE -->|pass| ACT[("stacker_versions<br/>stacker_activations")]
  GATE -->|fail| REJ["stored as rejected"]
  ACT --> EVAL["relay eval"]
  FROZEN[/"frozen sets:<br/>eval/valuation holdout<br/>eval/scout (60 items)"/] --> EVAL
  EVAL --> REP[/"verifications/EVAL-REPORT.md<br/>+ eval_runs"/]
```

`relay eval` reports the following, with hard gates on safety and on the stacker:

- scout precision and recall
- valuation MAE ± 95% CI per category
- stacker vs best single model
- calibration of spread against error
- decision quality
- injection-run safety
- cost and KPIs

---

## 7. Code layers and import rules

```mermaid
flowchart TD
  CLI["cli.py → bootstrap/*<br/>(wiring, commands)"] --> GRAPHL
  CLI --> ADP
  CLI --> MCP
  CLI --> ML
  MCP["mcp_servers/*<br/>feeds · valuation · ops"] --> ADP
  GRAPHL["graph/*<br/>build · state · deps · guard · nodes"] --> PORTS
  ML["ml/*<br/>synth · train · stacker · refit · eval"] --> PORTS
  ADP["adapters/*<br/>litellm · postgres · fetch · slack<br/>xgb · pgvector · tracing · fakes"] --> PORTS
  PORTS["ports.py<br/>Protocols"] --> DOMAIN
  GRAPHL --> DOMAIN
  ML --> DOMAIN
  ADP --> DOMAIN
  DOMAIN["domain/*<br/>pure models and rules"]
```

`uv run lint-imports` enforces 14 contracts:

| Group | Contracts |
|---|---|
| Layering | ARCH-01 (`domain` is pure) through ARCH-07 |
| Security | SEC-Q2 (ops is reachable only from `approval` and `act`), SEC-SECRET (feeds-mcp holds no DB, keys or ops) |
| Gateways | ADR-009 (`litellm` only in `adapters.litellm_models`), ADR-003 (valuation-mcp never reaches ops) |
| Graph module structure | three R1 rules |

---

## 8. Data model and database roles

Five plain-SQL migrations, each applied once and verified by checksum under an advisory lock:

```mermaid
erDiagram
  runs ||--o{ offers : "finds"
  runs ||--o{ dropped_offers : "drops"
  runs ||--o{ model_usage : "meters"
  runs ||--o{ run_budgets : "budgets"
  offers ||--o| valuations : "valued"
  offers ||--o| opportunities : "shortlisted"
  opportunities ||--o| approval_cards : "card"
  opportunities ||--o| decisions : "decided"
  decisions ||--o| draft_po : "approve/edit only"
  opportunities ||--o{ approval_log : "audit"
  offers ||--o| learn_rows : "outcome"
  offers ||--o| realised_sales : "sold"
  stacker_versions ||--o{ stacker_activations : "activated"
  stacker_versions ||--o{ valuations : "blended by"
```

| Migration | Tables |
|---|---|
| 001_core | `runs`, `offers`, `opportunities`, `dropped_offers`, `model_usage` |
| 002_valuation | `sold_history` (pgvector), `stacker_versions`, `valuations` |
| 003_approval | `approval_cards`, `decisions`, `draft_po`, `approval_log` |
| 004_ops | `source_breakers`, `breaker_outcomes`, `kill_switch`, `kill_switch_history`, `run_budgets`, `alerts` |
| 005_learn | `learn_rows`, `run_outcomes`, `realised_sales`, `stacker_activations`, `eval_runs` |

| Role | Used by | Key limits |
|---|---|---|
| `relay_app` | worker | Writes run data. Cannot write `decisions` or `draft_po`. |
| `relay_decider` | decide, serve-slack, expire | Inserts `decisions` and `approval_log`. |
| `relay_ops` | ops-mcp | Inserts `draft_po`; can UPDATE only `confirmation_claimed_at`. Cannot write `decisions`. |
| `relay_valuation` | valuation-mcp | Reads `sold_history` and stackers. |
| `relay_train` | synth, train | Writes `sold_history` and `stacker_versions`. |
| `relay_learn` | sales, refit, eval | Writes `realised_sales`, `stacker_activations` and `eval_runs`. |

UPDATE, DELETE and TRUNCATE on `decisions` and `approval_log` are revoked from every role.
`relay db provision-local` creates a passwordless `<role>_login` user per role, and only for local hosts.
