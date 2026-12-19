# Relay: multi-agent inventory sourcing

Relay finds resale opportunities in deal feeds and supplier price lists, values them with a model
ensemble, checks margin and risk, and asks a human buyer to approve each purchase. **Nothing is
bought without an approval**: an approved offer becomes a *draft* purchase order, and nothing is
sent to a supplier.

The pipeline is a fixed [LangGraph](https://langchain-ai.github.io/langgraph/) graph. Models do
narrow jobs inside it (extract an offer, normalise it, estimate a price, flag red flags) and
never choose what happens next. Runs are checkpointed in Postgres, so a run waiting for approval
survives a restart.

> "Relay" is the stand-in reseller from [DESIGN.md](DESIGN.md). See also
> [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for detailed diagrams of what is built, and
> [docs/BLUEPRINT.md](docs/BLUEPRINT.md) for the binding architecture.

```mermaid
flowchart LR
  F[["deal feeds ·<br/>price lists"]] --> S["scout<br/>(small model)"]
  S --> D["dedup"] --> N["normalise<br/>(small model)"]
  N --> V["value<br/>specialist · RAG · XGBoost<br/>→ stacker"]
  V --> M["margin & risk"] --> C["critic<br/>(frontier model)"]
  C --> R["rank"] --> A{{"approval card<br/>⏸ waits for a buyer"}}
  A -->|approve / edit| PO[("draft PO")]
  A -->|reject / expire| X["closed"]
  PO --> L["learn"]
  X --> L
```

---

## Contents

- [Status](#status)
- [Quick start (offline, no keys)](#quick-start-offline-no-keys)
- [Local Postgres](#local-postgres)
- [Running with real models](#running-with-real-models)
- [Approving and rejecting offers](#approving-and-rejecting-offers)
- [Command reference](#command-reference)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Safety model](#safety-model)
- [Project layout](#project-layout)
- [Testing](#testing)
- [How it was built](#how-it-was-built)
- [Known limitations and next steps](#known-limitations-and-next-steps)
- [License](#license)

---

## Status

The plan's phases 0–6 are implemented, reviewed and committed:

| Phase | Area | What it delivers |
|---|---|---|
| P00 | Foundation | Settings, domain models, ports, the fixed graph, Postgres checkpointer, migrations runner, fakes, CLI |
| P01 | Scout | feeds-mcp, guarded fetcher (SSRF, robots.txt, pacing), quarantined scout, dedup, normalise |
| P02 | Valuation | valuation-mcp, pgvector comparables, XGBoost, RAG estimate, NNLS stacker with versioning, synthetic sold history |
| P03 | Decision | Margin and fee model, risk rules (27 restricted terms), critic, rank and shortlist |
| P04 | Approval | ops-mcp, console and Slack cards, durable interrupt, single resume path, draft PO, expiry sweep |
| P05 | Ops | Guard: budgets, retries, per-source breakers, kill switch, alerts, OpenTelemetry/LangSmith tracing, ops report |
| P06 | Learning | Learn node, realised-sales import, `relay refit`, frozen eval sets, `relay eval`, end-to-end suite |

**Real integrations:**

| Integration | State |
|---|---|
| Anthropic and OpenAI through LiteLLM | Verified by live tests |
| DealNews RSS | Verified by live tests |
| Slack app | Built, but not tested live |
| LangSmith export | Built, but not tested live |
| LoRA specialist through the factory gateway | Built, but not tested live |
| Modal deployment | Documented only, in [docs/deploy-modal.md](docs/deploy-modal.md) |

---

## Quick start (offline, no keys)

Requirements: Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --locked                  # exact pins with hashes from uv.lock
make check                        # ruff, mypy, import contracts, ~1,400 hermetic unit tests
uv run relay demo --approve-all   # one offline run with fake models
```

The demo reads the fixture feed `feed:demo-deals` (20 items, including planted prompt-injection and
red-flag pages). It prints approval cards to the console, approves every opportunity through the
real decision path, and ends with a line like:

```
demo run=run:feed:demo-deals:… opportunities=2 approved=2 draft_pos=2 status=completed
```

`--approve-all` refuses to run with real models, since auto-approving real output would defeat
the point.

---

## Local Postgres

Integration tests, `relay run` and durable approvals need Postgres 17 with pgvector. The compose
file binds it to `127.0.0.1:55432` with trust auth, for local use only.

```bash
docker compose up -d --wait        # pgvector/pgvector:1.0.0-pg17 (pinned by digest)
make integration                   # migrate + provision local logins + integration tests
make e2e                           # migrate, synth, train, demo, then the end-to-end suite
```

The Makefile defaults every role URL to a passwordless local login user
(`postgresql://relay_<role>_login@127.0.0.1:55432/relay`), so local runs exercise the real
per-role grants. URLs already set in your environment take precedence. To do the same by hand:

```bash
export RELAY_ADMIN_DATABASE_URL=postgresql://relay@127.0.0.1:55432/relay
uv run relay db migrate            # applies migrations/001..005 (checksummed, advisory-locked)
uv run relay db provision-local    # <role>_login users; refuses non-local hosts
```

---

## Running with real models

1. Copy `.env.example` to `.env` (gitignored) and fill in only what you need. **Every key needs the
   `RELAY_` prefix.** Relay ignores `ANTHROPIC_API_KEY` and reads only `RELAY_ANTHROPIC_API_KEY`.

   ```bash
   RELAY_MODEL_PROVIDER=litellm                       # default: fake
   RELAY_ANTHROPIC_API_KEY=...
   RELAY_OPENAI_API_KEY=...                           # needed for real embeddings
   RELAY_SMALL_MODEL=anthropic/claude-haiku-5-5       # default
   RELAY_FRONTIER_MODEL=anthropic/claude-sonnet-5-5   # default
   ```

2. **Prices.** Relay refuses a model call it cannot price (`model_unpriced`). The built-in table
   covers the two Anthropic defaults and `text-embedding-3-small`. To use other models, set
   `RELAY_MODEL_PRICES` to a JSON object on one line. It *replaces* the whole table, so keep the
   defaults in it:

   ```bash
   RELAY_MODEL_PRICES='{"anthropic/claude-haiku-5-5": {"input_per_mtok": "0.10", "output_per_mtok": "0.50"}, "anthropic/claude-sonnet-5-5": {"input_per_mtok": "2.00", "output_per_mtok": "10.00"}, "text-embedding-3-small": {"input_per_mtok": "0.02", "output_per_mtok": "0.00"}, "openai/gpt-5.4-mini": {"input_per_mtok": "0.75", "output_per_mtok": "4.50"}, "openai/gpt-5.6": {"input_per_mtok": "5.00", "output_per_mtok": "30.00"}}'
   ```

3. **Build the valuation data with real embeddings.** Valuation refuses comparables embedded with
   a different model than the one in use.

   ```bash
   RELAY_MODEL_PROVIDER=litellm uv run relay synth --replace   # 20,000 rows, ~$0.01 of embeddings
   RELAY_MODEL_PROVIDER=litellm uv run relay train             # Sonnet RAG on a 300-row sample, ~$1–3, cap $10
   ```

4. **Run a source.**

   ```bash
   RELAY_MODEL_PROVIDER=litellm uv run relay run --source feed:demo-deals
   # run=… status=awaiting_approval tokens=…/200000 cost=0.05/1.00 steps=8/40
   ```

A run on the 20-item demo feed costs about **$0.01–0.05**, and each run is capped by
`RELAY_RUN_MAX_COST_USD` (default $1.00).

> `relay demo` always uses the built-in fake valuation stack, even with `--postgres`. Use
> `relay run` to exercise pgvector, XGBoost and your trained stacker.

The **specialist** (the LoRA model from the factory project) stays a seeded stand-in until you set
`RELAY_SPECIALIST_PROVIDER=factory` and the gateway settings. After switching, run `relay train`
and `relay refit` so the stacker learns the real specialist's weight.

---

## Approving and rejecting offers

A run that finds opportunities pauses with one card per opportunity. With
`RELAY_SLACK_MODE=console` (the default) the card prints to the terminal:

```
APPROVAL CARD
Bose QuietComfort headphones, lot of 10
feed:demo-deals · new · audio · expires …
$80.00 × 10 = $800.00 (landed $840.00)
…
Actions: Approve | Edit quantity | Reject (offer aa4cf9bf7ffb)
```

Decide with the full offer id and a buyer from `config/buyers.yaml`. A buyer can decide only in
their categories and up to their `max_po`.

```bash
uv run relay decide --offer <offer_id> --buyer b-anna --action approve
uv run relay decide --offer <offer_id> --buyer b-anna --action edit --quantity 5
uv run relay decide --offer <offer_id> --buyer b-anna --action reject --reason "margin too thin"
```

What happens next:
- **Approve** resumes the paused run, which creates exactly one draft PO and posts a confirmation.
- **Reject** needs a reason. A reject without one is refused and logged as `decision_refused`.
- **Unanswered cards** expire through `relay expire`.

Every step lands in the append-only `approval_log`.

For Slack, create the app from `config/slack-manifest.yaml`, set `RELAY_SLACK_MODE=socket`, the bot
and app tokens and `RELAY_SLACK_CHANNEL`, put real Slack user ids in `config/buyers.local.yaml`
(gitignored, selected with `RELAY_BUYERS_FILE`), and run `uv run relay serve-slack`.

---

## Command reference

| Command | What it does |
|---|---|
| `relay db migrate` | Apply SQL migrations 001–005 (needs `RELAY_ADMIN_DATABASE_URL`) |
| `relay db provision-local` | Create passwordless `<role>_login` users on a local host |
| `relay db reset-seen --source <id> [--dry-run]` | Forget a source's seen offers that never reached a buyer, so the next run surfaces them again. Offers with approval or learning history stay seen. Refused while the source has a run in progress. |
| `relay demo [--approve-all] [--postgres]` | Offline run of `feed:demo-deals`. `--approve-all` approves every card (fake models only). |
| `relay run --source <id>` | One run of one source (worker mode, real stack) |
| `relay schedule [--once]` | Run every enabled source on its schedule, with concurrency and overlap control |
| `relay decide --offer … --buyer … --action approve\|edit\|reject` | Record a buyer decision and resume the run |
| `relay serve-slack` | Slack Bolt app: card buttons become decisions |
| `relay expire [--dry-run \| --report]` | Expire overdue cards and close their branches |
| `relay kill on\|off\|status [--source <id>] [--reason …]` | Global or per-source kill switch |
| `relay ops-report [--since 7d]` | Runs, stops, budgets, breakers and alerts over a window |
| `relay synth [--replace]` | Generate and embed 20,000 synthetic sold-history rows |
| `relay train [--sample N]` | Train XGBoost, fit and gate the stacker, activate it if it passes |
| `relay sales import <file> [--replace]` / `relay sales synth` | Import realised sales (strict CSV) or generate synthetic ones |
| `relay refit [--dry-run] [--list] [--activate <id> --reason … [--force]]` | Refit the stacker with realised sales; gated activation and rollback |
| `relay eval [--since …] [--until …] [--sections …]` | Write `verifications/EVAL-REPORT.md` and an `eval_runs` row |

---

## Configuration

Settings come from the environment and `.env`, always with the `RELAY_` prefix.
`.env.example` lists all 97 keys, with every secret left empty. The most useful ones:

| Setting | Default | Meaning |
|---|---|---|
| `RELAY_MODEL_PROVIDER` | `fake` | `fake` or `litellm` |
| `RELAY_SPECIALIST_PROVIDER` | `fake` | `fake` or `factory` (LoRA gateway) |
| `RELAY_SMALL_MODEL` / `RELAY_FRONTIER_MODEL` | Haiku 5.5 / Sonnet 5.5 | Scout and normalise / RAG and critic |
| `RELAY_MODEL_PRICES` | Anthropic defaults | JSON price table; unpriced models are refused |
| `RELAY_SLACK_MODE` | `console` | `console` or `socket` (Slack) |
| `RELAY_TRACING` / `RELAY_TRACE_CONTENT` | `off` / `false` | `off`, `console`, `otlp` or `langsmith`; content stays out of traces by default |
| `RELAY_RUN_MAX_COST_USD` | `1.00` | Hard cost cap per run |
| `RELAY_MAX_ITEMS_PER_RUN` | `50` | Feed items read per run |
| `RELAY_MIN_CONFIDENCE` | `0.65` | Valuation confidence below this is dropped |
| `RELAY_BREAKER_FAILURES` / `RELAY_BREAKER_COOLDOWN_S` | `3` / `1800` | Per-source circuit breaker |
| `RELAY_EVAL_MAX_COST_USD` / `RELAY_TRAIN_MAX_COST_USD` | `2.00` / `10` | Caps for offline commands |

The YAML files in `config/`:

| File | Contents |
|---|---|
| `sources.yaml` | Feeds and price lists, with hosts, pacing and schedules |
| `categories.yaml` | The category list |
| `fees.yaml` | The fee table |
| `risk.yaml` | Restricted terms and risk rules |
| `buyers.yaml` | Buyers, with their categories and `max_po` |
| `slack-manifest.yaml` | The Slack app manifest |

---

## How it works

The short version, per stage. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has diagrams for each.

1. **trigger** fixes the run's budget. Before the graph starts, `relay run` and `relay schedule` skip a
   source whose breaker is open, that is killed, or that is already running.
2. **scout** reads feed items through feeds-mcp. The small model extracts at most one offer per
   item. The price must appear in the item text (unit price, or unit price × quantity), and lots
   are priced per unit.
3. **dedup** drops offers already seen: `offer_id = sha256(source, canonical url, price, quantity)`.
4. **normalise** assigns a category, brand and condition with the small model.
5. **value** runs three estimators:
   - the specialist (LoRA via the factory gateway, or a stand-in);
   - a RAG estimate from the frontier model over pgvector comparables from Relay's own sold
     history, which must cite them;
   - XGBoost on embeddings.

   Estimates beyond 3 × max(offer price, top comparable) are dropped. A per-category NNLS stacker
   blends the rest, and their spread becomes the confidence.
6. **margin_risk** applies fees, shipping, refurbishment and returns reserves, minimum margin,
   minimum confidence, and restricted terms.
7. **critic** looks for red flags (parts only, region locked, bundle, model mismatch, unclear
   refurbishment grade). Every flag must quote the listing verbatim.
8. **rank** orders by expected margin, with per-category caps and a shortlist size.
9. **approval** fans out one branch per opportunity. Each branch posts a card and pauses on a
   durable `interrupt()`. A decision resumes it, and approve or edit creates a draft PO through
   ops-mcp.
10. **learn** stores outcomes for `relay refit` and `relay eval`.

Every node runs inside the **guard**, which handles the kill switch, budget allowance, retries,
the metered model ledger, tracing spans and alerts.

---

## Safety model

| Risk | Defence |
|---|---|
| Prompt injection in feed text | Text is quoted inside `<untrusted_content>` with escaping. Models get no tools. Every reply is schema-validated. The scout has no store, ops or comparables access (SEC-Q1). |
| Unapproved purchases | Only the `approval` and `act` nodes can reach ops-mcp (an import-linter contract). The database refuses a draft PO without an approve or edit decision. An end-to-end anti-join test proves "no PO without an approval" (INV-AC10). |
| Double clicks and retries | The card, PO and confirmation are keyed by `offer_id`, and a per-offer advisory lock serializes racing decisions. One approval gives exactly one PO. |
| SSRF and abusive fetching | Host allow-list, DNS resolve-and-pin to a public IP, byte and time caps, robots.txt and per-source pacing. Pacing is applied right before the request leaves. |
| Leaked secrets | Settings are loaded per process. MCP children get an env allow-list and a working directory without `.env`. Content stays out of traces by default. A log and table scan for secrets is part of the end-to-end suite. |
| Runaway spend | Every call is priced before it is sent, with per-run, per-source and per-command caps, circuit breakers and a kill switch. |
| Database misuse | Six least-privilege roles, `decisions` and `approval_log` append-only for every role, and parameterised SQL only. |

---

## Project layout

```
src/relay_sourcing/
  domain/        pure models and rules: ids, scout rules, valuation, margin, risk, rank, budget, breaker, approval
  ports.py       Protocols every adapter and fake implements
  graph/         build.py (fixed graph), state, deps, guard, nodes/ (10 nodes + act)
  adapters/      litellm_models, factory_specialist, fetch, mcp_* clients, pgvector_comparables,
                 xgb_pricer, slack_app/cards, console_slack, tracing, alerts, postgres/*, fakes
  mcp_servers/   feeds.py, valuation.py, ops.py (stdio children)
  ml/            synth history, XGBoost training, stacker fit, refit, eval sets, metrics, report
  bootstrap/     CLI commands and wiring (wire_*.py), process settings and secrets
  config.py      per-process settings classes
migrations/      001_core … 005_learn (plain SQL)
config/          sources, categories, fees, risk, buyers, Slack manifest
fixtures/feeds/  frozen demo feed snapshots incl. injection and red-flag pages
eval/            frozen valuation holdout definition, 60-item scout set, decision snapshots
tests/           unit/ (hermetic) · integration/ · e2e/ · eval/ · live/ (opt-in, real APIs)
docs/            ARCHITECTURE, BLUEPRINT, constitution, ADR-001..015, research R-01..05,
                 deploy-modal, INSIGHTS
specs/ plans/ verifications/   the spec-driven development record (see below)
```

Import rules are enforced by `uv run lint-imports` through 14 contracts: `domain` is pure, only
`bootstrap` wires adapters, `litellm` lives only in one adapter, and ops is reachable only from
the approval nodes.

---

## Testing

| Suite | Command | Count | Needs |
|---|---|---|---|
| Unit (hermetic: no sockets, no `litellm`) | `make check` | ~1,430 | nothing |
| Integration and end-to-end | `make integration` / `make e2e` | ~126 | local Postgres |
| Eval (frozen sets) | `uv run pytest -m eval tests/eval` | 2 | nothing, about 3 min |
| Live (real APIs, costs money) | `uv run pytest -m live tests/live` | 11 | keys in `.env` |

What the live tests cover:
- the LiteLLM structured call (Anthropic and OpenAI);
- a scout run on the real DealNews feed;
- the critic on planted red flags, and a lot not being read as a bundle;
- the RAG estimate pricing one unit of a lot;
- the planted-injection run through the full graph (Anthropic and OpenAI);
- Slack, LangSmith and the factory gateway, which skip themselves without credentials.

A full live run costs well under $1. The OpenAI injection leg also needs
`RELAY_LIVE_OPENAI_SMALL_MODEL` and `RELAY_LIVE_OPENAI_FRONTIER_MODEL`, plus their prices.

Frozen data changes only with explicit approval (constitution P8):
- `fixtures/feeds/**`
- `eval/valuation/holdout-v1.json`
- `eval/scout/**`
- the metric definitions

---

## How it was built

Relay was built with a spec-driven, multi-agent flow. Every stage left a document behind:

| Stage | Output |
|---|---|
| Research | [docs/research/](docs/research/): LangGraph, MCP, LiteLLM/vLLM, Slack, data/ML/tracing |
| Architecture | [docs/BLUEPRINT.md](docs/BLUEPRINT.md), [docs/constitution.md](docs/constitution.md), [docs/adr/](docs/adr/) |
| Specs | [specs/](specs/): EARS acceptance criteria per area, plus clarifications |
| Plans | [plans/](plans/): one plan per phase, plus cross-plan decisions |
| Verification | [verifications/](verifications/): plan checks, architecture reviews, security reviews, eval report |
| Lessons | [docs/INSIGHTS.md](docs/INSIGHTS.md) |

The agent roles and skills are in `.claude/` (`agents/`, `skills/`, `commands/implement.md`).

---

## Known limitations and next steps

- **The specialist is a stand-in** until the LoRA adapter is deployed behind the factory gateway.
  This is also the main reason confidence often falls just under 0.65 on lots: the three
  estimators disagree.
- **Slack, LangSmith and the factory gateway** are built and unit-tested, but not yet verified
  live.
- **Modal deployment** is documented, not deployed.
- **Small training samples.** With the default 300-row live sample, every category uses the global
  stacker weights.
- **Optional improvements:**
  - choose fallback categories on the validation slice rather than the holdout;
  - add hyphenated restricted-term variants;
  - log which estimator broke the valuation bound.

---

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
