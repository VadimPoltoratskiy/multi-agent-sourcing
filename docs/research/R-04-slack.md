# R-04: Slack approval card, interactivity and hermetic testing (Bolt for Python)

Date: 2026-12-17. Scope: DESIGN.md 2.4, 2.5, 3.1 (Human approval, Act), 3.3. Items I could not confirm in an official source are marked **UNVERIFIED**.

## 1. Versions and App vs AsyncApp

| Package | Latest on PyPI (checked 2026-12-17) | Notes |
|---|---|---|
| `slack_bolt` | **1.31.2** (2026-12-16); 1.31.1 (12-09), 1.31.0 (12-04), 1.30.0 (07-15), 1.29.0 (06-30) | `Requires-Dist: slack_sdk<4,>=3.38.0`; `requires_python >=3.7` per metadata; 1.31.0 added Python 3.15 support. |
| `slack_sdk` | **3.52.0** (2026-12-16) | `WebClient`, `AsyncWebClient`, `SignatureVerifier`, `SocketModeClient`. |

- `App` is the sync API and runs listeners on a thread pool. `AsyncApp` (`slack_bolt.async_app`) runs listeners as asyncio tasks. The async Socket Mode handler and async HTTP adapters need `aiohttp` (UNVERIFIED install line; the docs say the default async backend is aiohttp-based, so add `aiohttp` explicitly).
- This project's graph is LangGraph with Postgres checkpoints, which is async-friendly (`ainvoke`, `AsyncPostgresSaver`). Use **`AsyncApp`** so the callback can `await graph.ainvoke(Command(resume=decision), config)` on the same event loop without thread hops. Use `AsyncWebClient` for `chat.update` and `views.open`.
- Import paths:
  - `from slack_bolt.async_app import AsyncApp`
  - `from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler`
  - HTTP: `from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler` (UNVERIFIED path; check when wiring).

## 2. Block Kit for the approval card

Limits confirmed from docs.slack.dev reference pages:

| Element | Limit |
|---|---|
| button `value` | **2000 chars** |
| button `action_id` | 255 chars; button text 75 chars (may truncate near 30); `style` is `primary` or `danger` |
| section `text` | 3000 chars; `fields` max 10 items, 2000 chars each |
| `block_id` | 255 chars |
| modal `title`, `submit`, `close` | 24 chars each |
| modal `private_metadata` | **3000 chars** |
| modal `callback_id` | 255 chars (do not put sensitive data in it) |
| modal `blocks` | max 100 |
| number input | `is_decimal_allowed` is required; `min_value`, `max_value`, `initial_value` are strings |
| message blocks per message | 50 (UNVERIFIED on this fetch; widely documented) |

**Design rule: never put business data in `value`.** Put only the key (`offer_id` plus a card/run id) and read everything else server-side from the `Opportunity` store. This keeps buyer-edited data out of the trust path and avoids the 2000-char cap. The `value` is client-visible and echoed back in the payload, so treat it as untrusted: re-derive `thread_id`/`run_id` from the DB by `offer_id` instead of trusting it.

```python
def approval_blocks(opp, card_id: str) -> list[dict]:
    key = f"{opp.offer.offer_id}"          # short opaque key, not business data
    m, v = opp.margin, opp.valuation
    return [
        {"type": "header", "text": {"type": "plain_text", "text": opp.offer.title[:150]}},
        {"type": "section", "fields": [
            {"type": "mrkdwn", "text": f"*Price*\n{m.price} x {opp.offer.quantity}"},
            {"type": "mrkdwn", "text": f"*Expected margin*\n{m.expected_margin}"},
            {"type": "mrkdwn", "text": f"*Specialist*\n{v.specialist}"},
            {"type": "mrkdwn", "text": f"*RAG*\n{v.rag}"},
            {"type": "mrkdwn", "text": f"*Classical*\n{v.classical}"},
            {"type": "mrkdwn", "text": f"*Blended / spread*\n{v.blended} / {v.spread}"},
        ]},
        {"type": "section", "text": {"type": "mrkdwn",
            "text": "*Comparables*\n" + "\n".join(f"• {c.title}: {c.price} ({c.sold_on})" for c in v.comparables[:5])}},
        {"type": "context", "elements": [{"type": "mrkdwn",
            "text": "Critic flags: " + "; ".join(f.quote[:80] for f in opp.critic.flags) if opp.critic.flags else "No critic flags"}]},
        {"type": "actions", "block_id": f"decide:{card_id}", "elements": [
            {"type": "button", "action_id": "po_approve", "style": "primary", "value": key,
             "text": {"type": "plain_text", "text": "Approve"},
             "confirm": {"title": {"type": "plain_text", "text": "Create draft PO?"},
                         "text": {"type": "mrkdwn", "text": "A draft PO will be created. Nothing is sent to the supplier."},
                         "confirm": {"type": "plain_text", "text": "Approve"},
                         "deny": {"type": "plain_text", "text": "Cancel"}}},
            {"type": "button", "action_id": "po_edit_qty", "value": key,
             "text": {"type": "plain_text", "text": "Edit quantity"}},
            {"type": "button", "action_id": "po_reject", "style": "danger", "value": key,
             "text": {"type": "plain_text", "text": "Reject"}},
        ]},
    ]
```

Post with `chat.postMessage(channel=..., blocks=..., text="Approval needed: <title>")`. `text` is the required notification/accessibility fallback. Persist the returned `channel` and `ts` against the `offer_id`; `chat.update` needs both.

**Modal for reject-with-reason and edit-quantity** (`views.open` needs the `trigger_id` from the click; it expires after **3 seconds** and is single-use, so call `views.open` before slow work, right after `ack()`):

```python
@app.action("po_reject")
async def open_reject(ack, body, client):
    await ack()
    offer_id = body["actions"][0]["value"]
    await client.views_open(trigger_id=body["trigger_id"], view={
        "type": "modal", "callback_id": "reject_modal",
        "title": {"type": "plain_text", "text": "Reject offer"},
        "submit": {"type": "plain_text", "text": "Reject"},
        "close": {"type": "plain_text", "text": "Cancel"},
        # channel + ts so the view_submission can chat.update the card
        "private_metadata": json.dumps({"offer_id": offer_id,
            "channel": body["container"]["channel_id"], "ts": body["container"]["message_ts"]}),
        "blocks": [{"type": "input", "block_id": "reason", "label": {"type": "plain_text", "text": "Reason"},
                    "element": {"type": "plain_text_input", "action_id": "v", "multiline": True, "max_length": 500}}],
    })

# edit modal: input block with element
# {"type": "number_input", "action_id": "v", "is_decimal_allowed": False, "min_value": "1", "max_value": "<offer.quantity>"}
```

`view_submission` payload: values are at `body["view"]["state"]["values"][block_id][action_id]["value"]` (a string for `plain_text_input`; `number_input` also arrives as `value`, UNVERIFIED that it is a string, so cast with `int()` inside `try`). Validate server-side as well: Slack min/max is advisory. To show a field error, `ack(response_action="errors", errors={"qty": "Max 40"})` (UNVERIFIED on the fetched pages; documented in the modals guide and Bolt "view submissions" page). The `view_submission` also needs `ack()` within 3 seconds.

**Replace the card after a decision** with `chat.update` (scope `chat:write`, Tier 3, about 50+/min). Passing `text` without `blocks` strips the old blocks; pass both, with new blocks lacking the `actions` block:

```python
await client.chat_update(channel=ch, ts=ts, text=f"Decision: {action}",
    blocks=[*summary_blocks, {"type": "context", "elements": [{"type": "mrkdwn",
        "text": f":white_check_mark: Approved by <@{slack_user}> at {when}"}]}])
```

Errors to handle: `message_not_found`, `cant_update_message`, `edit_window_closed`. Alternative: `respond(replace_original=True, ...)` via `response_url` (up to 5 uses in 30 minutes), but `chat.update` has no time limit and works from the `view_submission` path, where there is no `response_url` unless you create one.

## 3. Socket Mode vs HTTP

| | Socket Mode | HTTP Request URL |
|---|---|---|
| Transport | App opens WebSocket via `apps.connections.open` using app-level token `xapp-` (SLACK_APP_TOKEN); up to 10 concurrent connections | Slack POSTs to public HTTPS URL |
| Public URL | not needed | required |
| Verification | WebSocket is pre-authenticated; per-request signature checks are not needed. Each message has an `envelope_id` that must be acked (Bolt's handler does this) | Every request must be verified |
| Marketplace | **Not allowed** for public Slack Marketplace apps | Allowed |
| Best for | Local dev, firewalled/internal apps | Production, scaling behind a load balancer |

Docs say Socket Mode suits apps behind a firewall or where exposing an endpoint is a concern, and that you can switch between modes at any time in app settings. For an internal buyer-tool (not distributed) Socket Mode is acceptable in production too; use HTTP if you need standard infra (LB, WAF, replicas without connection fan-out).

**HTTP signature verification** (confirmed on docs.slack.dev): headers `X-Slack-Signature` and `X-Slack-Request-Timestamp`; read the **raw body** before parsing; basestring `v0:{timestamp}:{raw_body}`; HMAC-SHA256 keyed with the signing secret, hex digest, prefix `v0=`; reject if timestamp differs from local time by more than 5 minutes; compare with a constant-time compare. Bolt does all of this automatically via its built-in request-verification middleware (uses `slack_sdk.signature.SignatureVerifier`) whenever `signing_secret` is given; do not disable `request_verification_enabled`. Since 1.29.0 the `SignatureVerifier` is built lazily, so Socket Mode apps can start with no signing secret. 1.29.0 also fixed a security issue: `ssl_check` requests now require signatures.

Recommendation shape: dev = Socket Mode (`SLACK_APP_TOKEN`), prod = HTTP Request URL (signing secret) behind FastAPI, selected by config flag.

## 4. 3-second ack, retries, idempotency

- Every action, command, shortcut, options request and view submission needs `ack()`; Slack registers a timeout after 3 seconds and the user sees an error. Ack first, then do slow work.
- **Lazy listeners** (`app.action(...)(ack=..., lazy=[...])`) exist for FaaS runtimes (AWS Lambda etc.) that freeze after the HTTP response; they require `process_before_response=True`. On a long-running server (our case) they are not needed: call `await ack()` as the first line, then continue in the same handler or spawn a task. Bolt's docs say lazy listeners are Python-only.
- **Retries.** Events API deliveries retry up to 3 times (immediately, +1 min, +5 min) on non-2xx or after 3 s, with headers `X-Slack-Retry-Num` and `X-Slack-Retry-Reason`; reply with `x-slack-no-retry: 1` to stop retries. The fetched docs describe retries only for the Events API. Whether **interactivity** payloads (block_actions, view_submission) are retried is **UNVERIFIED**; assume they can be (timeouts, user double click, Socket Mode redelivery on missing ack). Bolt 1.29.0 started propagating Socket Mode `retry_attempt` and `retry_reason` into `BoltRequest` headers.
- **Idempotency design** (never rely on retry headers alone; a double click is a different request with a different `trigger_id` and no retry header):
  1. A `decisions` table with `PRIMARY KEY (offer_id)` (or `(offer_id, card_id)`), columns `buyer_id, action, quantity, reason, decided_at, slack_action_ts`.
  2. In the handler after `ack()`: `INSERT ... ON CONFLICT DO NOTHING RETURNING *`. If no row returned, this is a duplicate: do nothing (optionally ephemeral "Already decided by X"). Only the winner resumes the graph.
  3. Resume with a deterministic config (`thread_id = f"offer:{offer_id}"`). In LangGraph, resuming a thread that is no longer interrupted is a no-op or error; guard by checking the state first (`aget_state(config).next`) as a second line of defence.
  4. The Act node calls `create_draft_po(offer_id, quantity)`, which upserts by `offer_id` (already in DESIGN 3.1), so even a double resume yields one draft PO.
  5. Optionally also dedupe on Slack's payload identity: for `block_actions` use `body["container"]["message_ts"] + action_ts`; for `view_submission`, `body["view"]["id"]` (UNVERIFIED as a stable dedupe key; the DB constraint is the real guard).
  6. Disable buttons immediately by `chat.update` (remove `actions` block) right after winning the insert; losers see the already-updated card.

## 5. Scopes, manifest, identity mapping

Minimum bot scopes: **`chat:write`** (post to channels the bot is in, `chat.update` its own messages). Add only if needed:
- `chat:write.public` to post in channels without inviting the bot (prefer inviting instead);
- `im:write` to DM a buyer (`conversations.open`);
- `users:read` plus `users:read.email` only if mapping by email; otherwise map by Slack user ID and skip both.
Interactivity itself needs no scope. Socket Mode needs the app-level token with `connections:write` (UNVERIFIED on the fetched page, but this is the standard scope when creating the xapp token). `views.open` needs no extra scope. Adding scopes requires reinstalling the app.

Example manifest (YAML; schema reference https://docs.slack.dev/reference/app-manifest; field placement partly illustrative from the docs example, verify by importing it into a dev workspace):

```yaml
display_information:
  name: Sourcing Approvals
  description: Buyer approval cards for agent-found inventory opportunities
features:
  bot_user:
    display_name: sourcing-bot
    always_online: false
oauth_config:
  scopes:
    bot:
      - chat:write
settings:
  interactivity:
    is_enabled: true
    # request_url: https://sourcing.example.com/slack/events   # HTTP mode only; omit for Socket Mode
  socket_mode_enabled: true      # set false in production HTTP mode and add request_url
  org_deploy_enabled: false
  token_rotation_enabled: false
```

No `event_subscriptions` are needed: the flow uses interactivity only (buttons, modals), which keeps the surface small. Slash commands would add `commands`.

**Identity and permissions.** `body["user"]["id"]` (the `U...`/`W...` ID, plus `body["team"]["id"]`) is the authenticated actor once the request is verified. Map it server-side:

```python
BUYERS = {  # DB table in practice: slack_user_id -> buyer_id, categories, max_po_value
  "U012ABCDEF": Buyer(buyer_id="b-17", categories={"laptops", "monitors"}, max_po=Decimal("5000")),
}
async def authorize(body, offer) -> Buyer | None:
    b = await buyers.get(body["team"]["id"], body["user"]["id"])
    return b if b and offer.category in b.categories else None
```

Reject unknown or out-of-category users with an ephemeral message (`client.chat_postEphemeral` or `respond(response_type="ephemeral")`) and log the attempt; never trust anything the client sends in `value` or `private_metadata` for authorization. Check authorization in both the click handler (before opening the modal) and the `view_submission` handler (the modal state can be replayed). Key by `(team_id, user_id)`. Re-validate edited quantity (`1 <= qty <= offer.quantity`, buyer `max_po`) before building the `Decision`. Reasons are free text from a buyer: store verbatim, escape when rendering back (mrkdwn control chars), cap at 500 chars.

## 6. Hermetic testing

Two layers, neither needs network:

**A. Handler logic as plain functions.** Keep Bolt handlers thin: `async def on_approve(ack, body, client, logger)` calls `await ack()` then `await decision_service.decide(...)`. Unit test `decision_service` directly with a fake graph (`resume` records the `Decision`) and an in-memory decisions repo. Pass `ack = AsyncMock()` and `client = AsyncMock()` to call the handler directly, and assert `ack.assert_awaited_once()` and `client.chat_update.assert_awaited_with(...)`.

**B. Full dispatch with signature, as bolt-python's own tests do** (tests/scenario_tests/test_block_actions.py in the repo):

```python
import json, time
from urllib.parse import quote
from unittest.mock import AsyncMock
from slack_sdk.signature import SignatureVerifier
from slack_bolt import BoltRequest
from slack_bolt.async_app import AsyncApp

SECRET = "test-secret"

def signed_request(payload: dict) -> BoltRequest:
    body = f"payload={quote(json.dumps(payload))}"
    ts = str(int(time.time()))
    sig = SignatureVerifier(SECRET).generate_signature(body=body, timestamp=ts)
    return BoltRequest(body=body, headers={
        "content-type": ["application/x-www-form-urlencoded"],
        "x-slack-signature": [sig], "x-slack-request-timestamp": [ts]})

async def test_double_click_creates_one_decision(repo, fake_graph):
    client = AsyncMock()                      # or AsyncWebClient pointed at a local fake server
    app = AsyncApp(client=client, signing_secret=SECRET,
                   token_verification_enabled=False)   # skip startup auth.test network call
    register_handlers(app, repo, fake_graph)
    req = signed_request(BLOCK_ACTIONS_APPROVE)         # fixture JSON captured from Slack docs
    r1 = await app.async_dispatch(req)
    r2 = await app.async_dispatch(req)
    assert r1.status == r2.status == 200
    assert len(fake_graph.resumed) == 1
```

Notes:
- `App.dispatch(request)` (sync) and `AsyncApp.async_dispatch(request)` return a `BoltResponse` (`.status`, `.body`); a 404 means no listener matched.
- Without a bot `token`, `App(client=...)` still calls `auth.test` on first request to authorize; the upstream tests run a local mock Web API server. For hermetic suites either pass `token_verification_enabled=False` plus `authorize=` or a custom authorize function, or give the `WebClient` a `base_url` pointing at a local fake (`slack_sdk` supports `WebClient(base_url=...)`). The exact combination is **UNVERIFIED** for 1.31.x; verify in the P-phase spike.
- Timestamp tests: generate a timestamp 6 minutes old and assert 401 to prove the replay window; tamper with the body to assert 401.
- By default Bolt runs the listener after ack on another thread/task, so dispatch can return before the handler body finishes. In tests use `process_before_response=True` (as upstream's `test_process_before_response`) or await your service directly; otherwise add a bounded wait on the fake.
- Socket Mode path: test by constructing `BoltRequest` the same way (no signature required); do not test `SocketModeHandler` itself.
- Contract fixtures: save real `block_actions`, `view_submission` payloads (redacted) under `tests/fixtures/slack/`.

## 7. Gotchas (2025-2026)

- 1.29.0 (2026-06-30): signature verifier lazy init (Socket Mode apps no longer need a signing secret); `ssl_check` now requires signatures (security); Socket Mode `retry_attempt`/`retry_reason` propagated to request headers; `extract_team_id` handles malformed user/view payloads.
- 1.31.0 (2026-12-04): `client` base_url now defaults from `SLACK_API_URL` env (useful to point at a fake Slack in tests, and a trap if the env var leaks in); Python 3.15 supported.
- 1.31.2 (2026-12-16): fix for form-encoded requests whose values contain the word `payload` (previously parsed as empty body); AsyncApp keeps references to running listener tasks (previously a pending listener could be garbage-collected mid-execution, so pin >=1.31.2 for AsyncApp; consider also keeping your own task set for work you spawn after `ack()`); listener context variables now isolated per listener.
- Socket Mode apps are not allowed in the public Marketplace; connections refresh regularly and Slack may route to any of up to 10 connections, so multiple replicas each receive a share of events (ensure the DB idempotency guard, never in-memory state).
- `trigger_id` lives 3 seconds, single use (`trigger_expired`, `trigger_exchanged`): open the modal before any DB or graph call.
- `chat.update` with `text` but no `blocks` removes the blocks; omit both to keep them.
- Buttons in `value` are client-visible; `private_metadata` is also returned verbatim: both are untrusted.
- Slack may truncate button text near 30 chars.
- Reinstall is needed after scope changes. Rotate bot/app tokens via env/secret manager, never log `body` raw (contains `trigger_id`, `response_url`, user IDs).
- `slack_bolt` metadata still says Python >=3.7 while recent releases add 3.15; irrelevant here, use the project's Python.
- Modal `title` capped at 24 chars; long offer titles must not go there.

## Recommendations for this project

1. Use `slack_bolt>=1.31.2,<2` and `slack_sdk>=3.52,<4`, plus `aiohttp` for the async Socket Mode handler; use `AsyncApp`.
2. Put Slack behind a port in `ops-mcp` / adapter layer: `ApprovalCardPort.post(opportunity) -> CardRef(channel, ts)`, `update(card_ref, decision)`; a `FakeSlack` records calls so every graph test is hermetic. The Bolt app is an inbound adapter that only translates payloads into a `Decision` and calls `DecisionService.decide()`.
3. Dev: Socket Mode with `xapp-` token, behind a feature flag; prod: HTTP with signing-secret verification (Bolt default) behind FastAPI. Keep request verification on in all HTTP configs.
4. Only `chat:write` scope (add `im:write` if DM delivery is wanted). No event subscriptions.
5. Card: header, section with fields (three estimates, margin, spread), section with top comparables, context block with critic flags, actions block with Approve (with `confirm`), Edit quantity, Reject. Button `value` = `offer_id` only; modals carry `{offer_id, channel, ts}` in `private_metadata`.
6. Ack first (`await ack()`), open the modal immediately for reject/edit, and do DB and graph work after ack in the same handler (no lazy listeners on a long-running server). Keep strong references to any spawned tasks.
7. Idempotency: `decisions(offer_id PRIMARY KEY)` with `INSERT ... ON CONFLICT DO NOTHING`; only the inserting request resumes the graph (`Command(resume=Decision)` on `thread_id=offer:{offer_id}`); `create_draft_po` upserts by `offer_id`; then `chat.update` the card without buttons. Losers get an ephemeral "already decided".
8. Authorization: `(team_id, user_id) -> Buyer{buyer_id, categories, max_po}` table; check on both click and `view_submission`; validate the edited quantity against `offer.quantity` and limits; reasons are untrusted text.
9. Expiry path: a scheduler (or the graph's timeout) writes `Decision(action="expired")` through the same `decide()` and updates the card, so late clicks hit the conflict guard.
10. Tests: handler functions with `AsyncMock` ack/client; a few full-dispatch tests with `SignatureVerifier.generate_signature` covering valid, tampered, stale-timestamp, double-click and unauthorized-user cases; fixtures of real payloads. Spike first to confirm the `AsyncApp(client=..., token_verification_enabled=False)` hermetic setup and whether `number_input` returns a string.
11. Optional real-Slack smoke test marked `@pytest.mark.slack_live`, excluded by default, run only with real tokens.

## Sources

- https://docs.slack.dev/apis/events-api/using-socket-mode
- https://docs.slack.dev/authentication/verifying-requests-from-slack
- https://docs.slack.dev/interactivity/handling-user-interaction
- https://docs.slack.dev/apis/events-api/#retries
- https://docs.slack.dev/reference/block-kit/block-elements/button-element
- https://docs.slack.dev/reference/block-kit/blocks/section-block
- https://docs.slack.dev/reference/block-kit/block-elements/number-input-element
- https://docs.slack.dev/reference/views/modal-views
- https://docs.slack.dev/reference/interaction-payloads/view-interactions-payload
- https://docs.slack.dev/reference/methods/chat.update
- https://docs.slack.dev/app-manifests/configuring-apps-with-app-manifests
- https://docs.slack.dev/reference/app-manifest
- https://docs.slack.dev/tools/bolt-python/concepts/acknowledge
- https://docs.slack.dev/tools/bolt-python/concepts/lazy-listeners
- https://docs.slack.dev/tools/bolt-python/concepts/socket-mode
- https://github.com/slackapi/bolt-python/releases (v1.29.0, v1.30.0, v1.31.0, v1.31.1, v1.31.2)
- https://github.com/slackapi/bolt-python/blob/main/tests/scenario_tests/test_block_actions.py
- https://pypi.org/project/slack-bolt/
- https://pypi.org/project/slack-sdk/
