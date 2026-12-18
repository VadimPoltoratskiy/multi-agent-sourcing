# Deploying Relay sourcing on Modal

Status: deployment notes. Nothing here has been verified by a deployment in this build (section
11). Modal facts are limited to the ones cited with a `https://modal.com/docs/` link; anything
else is worded "not verified; check before deploying". Placeholders such as `<proxy-token-id>`
stand for real values that belong in Modal secrets, never in this repository.

Sources of truth in this repository: `docs/BLUEPRINT.md` section 8, `specs/SPEC-06-learn.md`
(Deployment notes), `plans/PLAN-SPEC-06.md` (P06-T10), `plans/CROSS-PLAN-DECISIONS.md` (R4, G2-2),
`docs/adr/` (ADR-010, ADR-011, ADR-015).

## 1. Process map

Every top-level `relay` command is one container function. Each loads the secret-free
`PolicySettings` (everything except `relay db`), plus its own settings class and database role
(`plans/PLAN-00-foundation.md` Appendix A3, A9):

| Command | Modal function | Settings class | Database role |
|---|---|---|---|
| `relay run --source <id>` | one per source, scheduled | `WorkerSettings` | `relay_app` |
| `relay schedule --once` | periodic resume scan and due sources | `WorkerSettings` | `relay_app` |
| `relay expire` | separately scheduled function | `SlackSettings` (decider credentials) | `relay_decider` |
| `serve-slack` (HTTP mode) | public web function | `SlackSettings` | `relay_decider` |
| `relay refit` | monthly, never from `relay schedule` | `LearnSettings` | `relay_learn` |
| `relay eval`, `relay sales` | on demand | `LearnSettings` | `relay_learn` |
| `relay synth`, `relay train` | on demand | `TrainSettings` | `relay_train` |
| feeds-mcp, valuation-mcp, ops-mcp | one web function each (section 5) | `FeedsSettings`, `ValuationSettings`, `OpsSettings` | none, `relay_valuation`, `relay_ops` |

The MCP children receive their credentials through `ChildSecrets`, loaded per child kind by
`load_child_secrets(kind)`; a child never sees a field its kind does not forward (CROSS-PLAN R4).

Deployment rule (CROSS-PLAN R4): the worker functions (`relay run` and `relay schedule --once`)
are deployed with no RELAY_DECIDER_DATABASE_URL and no RELAY_OPS_DATABASE_URL in their secrets.
Only `relay expire`, `serve-slack` and the ops-mcp function get the decider and ops credentials.
Credentials per function (CROSS-PLAN P8, R4):

| Function | Database credentials in its secrets |
|---|---|
| `relay run`, `relay schedule --once` | `RELAY_DATABASE_URL` only |
| ops-mcp | `RELAY_OPS_DATABASE_URL` only |
| `relay expire`, `serve-slack` | `RELAY_DECIDER_DATABASE_URL`, plus `RELAY_OPS_DATABASE_URL` only to hand to their own ops-mcp child |
| `relay refit`, `relay eval`, `relay sales` | `RELAY_LEARN_DATABASE_URL` only |
| valuation-mcp | `RELAY_VALUATION_DATABASE_URL` and the factory proxy secrets only |
| feeds-mcp | none |

Secrets are attached per function with `secrets=[modal.Secret.from_name(...)]`; the keys arrive as
environment variables (https://modal.com/docs/guide/secrets).

## 2. Schedules

- Per-source runs: `relay run --source <id>` as one function per source with
  `schedule=modal.Period(...)` or `modal.Cron("...", timezone="UTC")`. Schedules activate on
  `modal deploy`, cannot be paused (remove and redeploy), and redeploying resets a `Period`
  (https://modal.com/docs/guide/cron).
- Function timeouts are capped at 24 h, so the long-running `relay schedule` loop becomes a
  periodic `relay schedule --once`, which also runs the resume scan of unfinished runs
  (https://modal.com/docs/guide/timeouts). A run's deadline covers only the automated segment.
- `relay expire` runs as a separately scheduled function on a cron every 5 minutes. The scheduler
  function runs with `RELAY_EXPIRE_SWEEP_S=0`, so it never spawns the expiry sweep and never
  loads a child credential (CROSS-PLAN R4; `plans/PLAN-00-foundation.md` Q11). The sweep also
  re-runs approval branches that failed after their decision (CROSS-PLAN R2), so `relay expire`
  must stay scheduled even when no card is due to expire.
- The monthly refit: `modal.Cron("0 3 1 * *", timezone="UTC")` running `relay refit`. Never from
  `relay schedule` (SPEC-06 non-goals).
- Overlap is handled by the application's own overlap skip (SPEC-05), because Modal's overlap
  behaviour is not verified; check before deploying.

## 3. Scale to zero and cold starts

Workers and MCP servers idle to zero: set `min_containers=0` and tune `scaledown_window`. The old
`keep_warm` and `container_idle_timeout` names were removed in modal 1.4.0
(https://modal.com/docs/guide/scale, https://modal.com/docs/reference/changelog). Containers boot
in about one second and stay warm after global scope and `modal.enter` have run
(https://modal.com/docs/guide/cold-start). The run deadline covers only the automated segment, so
a cold start eats into it but a paused approval does not (`docs/BLUEPRINT.md` section 5.3).

## 4. Pricing specialist (adapter-factory gateway)

The pricing specialist is served by the adapter factory behind its gateway: `POST /v1/predict`
with `domain_id=pricing`, protected by Modal proxy authentication (`Modal-Key` and `Modal-Secret`
headers, https://modal.com/docs/guide/webhook-proxy-auth). Relay deploys no vLLM, no LoRA adapter
and no GPU (ADR-015; `specs/SPEC-06-learn.md` G8).

- The gateway URL and the proxy key and secret are secrets of the valuation-mcp function only
  (`secrets=[...]` on that function); run locally they pass through `ChildSecrets`.
- Redirects are followed same-origin only. Factory cold starts of 138 to 403 seconds exceed
  `NODE_TIMEOUT_S`: bounded retries, then the outage policy (the run stops with its checkpoint and
  resumes later).
- A gateway input rejection or a validator divert drops only that offer as `specialist_rejected`
  (CLARIFICATIONS D5, D20). The gateway's own fallback value is never used.
- Adapter versioning, decoding and the factory's fallback are the factory's responsibility and
  are referenced, not restated.

## 5. MCP servers: one container each

One `@modal.asgi_app(requires_proxy_auth=True)` function per MCP server
(https://modal.com/docs/guide/webhooks, https://modal.com/docs/guide/webhook-proxy-auth). The
Modal proxy headers sit in front of an app-level MCP bearer token, with a distinct token and scope
per server (`docs/research/R-02-mcp.md` section 3): `feeds:read` for feeds-mcp, `valuation:read`
for valuation-mcp, `ops:write` for ops-mcp.

- feeds-mcp holds no secrets and no database.
- ops-mcp is reachable only by the worker and the resuming processes (`serve-slack`, `decide`,
  `expire`; CLARIFICATIONS D14). The worker holds the Slack bot token only in socket or HTTP mode
  (CLARIFICATIONS X18).
- The local `relay schedule` sweep child and its credentials are governed by PLAN-00 Q11 (cited,
  not restated). In deployment that child does not exist: `RELAY_EXPIRE_SWEEP_S=0` (section 2).
- `relay decide` is a local console tool and is never run against the deployed database: decisions
  in deployment come only through Slack HTTP mode (section 7).
- A streamable-HTTP MCP transport with bearer tokens is documented here only; it is not
  implemented (non-goal, ADR-010 deploy option). Modal's private container-to-container
  networking is not verified; the design uses proxy authentication instead.

## 6. valuation-mcp external exposure caveat

valuation-mcp reads the private sold history. Exposing it to buyers' own assistants (ADR-003)
needs per-client tokens, a read-only scope and rate limits, and accepts that every caller can read
comparables. It is off by default; do not expose it without those controls.

## 7. Slack HTTP mode

`serve-slack` runs as a public `@modal.asgi_app()` without proxy authentication, because Slack
cannot send Modal headers (web functions are public by default,
https://modal.com/docs/guide/webhooks). Bolt's signing secret verification stays on: every request
is checked against the Slack signing secret before any handler runs (ADR-011, SEC-SL). Socket Mode
does not fit scale to zero, so HTTP mode is the deployed mode.

## 8. Tracing to LangSmith

LangSmith receives only the allow-listed OTel spans, through its OTel endpoint. LangGraph
auto-tracing is on only with `TRACE_CONTENT=true` and the LangSmith client's input and output
masking hook (CLARIFICATIONS X6, D16; SEC-TRACE); otherwise it is off in every mode.
`LANGSMITH_API_KEY` is a worker secret. No function's secrets or image environment sets
`LANGSMITH_TRACING`, `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING_V2` or `LANGCHAIN_TRACING`: these
variables are never set in a deployment, because Relay sets them itself from `RELAY_TRACING` and
`RELAY_TRACE_CONTENT` (`plans/PLAN-SPEC-05.md` T6).

## 9. Postgres with pgvector outside Modal

Postgres with the pgvector extension is hosted outside Modal. The per-role connection URLs are
Modal secrets: `RELAY_DATABASE_URL` for the worker, `RELAY_DECIDER_DATABASE_URL` for the decider
functions only, `RELAY_OPS_DATABASE_URL` for ops-mcp, `RELAY_LEARN_DATABASE_URL` for refit, eval
and sales. When the database allow-lists IP addresses, static outbound IPs come from `modal.Proxy`
on a Team or Enterprise plan (https://modal.com/docs/guide/proxy-ips). Checkpoint tables grow with
every run; prune them with `aprune` (`docs/research/R-01-langgraph.md` section 4).

## 10. Kill switch and rollback

- Kill switches: `relay kill on|off [--source <id>] --reason <text>` stops runs globally or per
  source (`docs/BLUEPRINT.md` section 7, DESIGN section 7).
- Rollback of the stacker: `relay refit --activate <version> --reason <text>` re-activates a
  previous version (or `v0-equal`) and appends an activation record.
- Approvals decided while a kill switch is on are never turned into purchase orders. They are kept
  and listed as orphaned by `relay expire --report` (CLARIFICATIONS X8, `specs/SPEC-06-learn.md`
  S06-AC-38).

## 11. Verification status

This document is not verified by a deployment in this build (constitution P8). The Modal facts
cited above come from the official documentation read at plan time (2026-12-17). Not verified; check
before deploying:

- schedule overlap behaviour and the minimum cron granularity;
- whether `modal run` ignores schedules;
- billing while a function is scaled to zero;
- private container-to-container networking;
- digest-pinned `Image.from_registry`;
- the syntax for attaching a `modal.Proxy` to a function;
- `Image.debian_slim` on Python 3.13;
- whether `Image.uv_sync` honours `ignore`.

The design does not depend on any of these: overlap is skipped by the application itself and
proxy authentication replaces private networking.
