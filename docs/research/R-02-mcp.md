# R-02: MCP servers and clients for feeds-mcp / valuation-mcp / ops-mcp

Researched 2026-12-17. Status tags: VERIFIED = read in official docs/PyPI JSON today; UNVERIFIED = from memory or inferred, test before relying on it.

## TL;DR

- The ecosystem moved a lot in 2026. The MCP spec is now revision **2026-07-28** (stateless; no `initialize`, no `Mcp-Session-Id`). The official Python SDK **`mcp` 2.x** (latest **2.3.0**, 2026-10-02) renamed `FastMCP` to `MCPServer` and replaced `ClientSession` plus transport plumbing with a single `Client`.
- **`langchain-mcp-adapters` 0.3.2 pins `mcp<2.0.0,>=1.24.0`** (PyPI metadata), and its README says it is no longer actively maintained (MCP support moved to `langchain[mcp]`, which depends on the separate `fastmcp>=4.0.11` package). It cannot co-install with `mcp` 2.x.
- Recommendation: **`mcp>=2.3,<3` with `MCPServer` and `Client`**. Do not use `langchain-mcp-adapters`. Expose feeds-mcp tools to the model through a ~30-line wrapper that we own (below). This makes "the model only sees feeds-mcp tools" a property of our code, not of a library.

## 1. Versions and which package

| Item | Value | Status |
|---|---|---|
| `mcp` (official SDK) | 2.3.0 (2026-10-02); 2.0.0 was 2026-07-28; 1.x line continues (1.30.0, 2026-09-07). Python >=3.10 per PyPI (GitHub README says 3.11+) | VERIFIED |
| Spec revision | 2026-07-28 (previous: 2025-11-25) | VERIFIED |
| `fastmcp` (PrefectHQ, separate) | 4.2.10 on PyPI, meta-package over `fastmcp-slim` which requires `mcp>=2.3,<3`; Python >=3.11. GitHub releases also showed 3.4.x, so 3.x may still be maintained | VERIFIED (PyPI JSON) |
| `langchain-mcp-adapters` | 0.3.2 (2026-08-06); needs `mcp>=1.24,<2`; README: "no longer actively maintained" | VERIFIED |
| `langchain` | 1.7.0; `langchain[mcp]` extra pulls `fastmcp>=4.0.11`; `langchain.mcp` is beta (`MCPAdapter`) | VERIFIED |

SDK vs fastmcp: in v1 the SDK vendored FastMCP 1.0 (`mcp.server.fastmcp.FastMCP`). In v2 that class is `mcp.server.MCPServer`; the old import path is removed (ModuleNotFoundError). The standalone `fastmcp` package is now built on top of `mcp` 2.x, so it adds features (proxying, providers/transforms, response caching, a richer `Client`) rather than being an alternative protocol stack. We do not need those. Use the SDK directly: fewer dependencies, one version to track.

Notable 2.x changes (VERIFIED, from the SDK "What's new in v2" page):

- Serves both 2025-11-25 and 2026-07-28 clients from the same app.
- Transport options (`host`, `port`, `stateless_http`, `json_response`) moved from the constructor to `run()` / app builders. `MCPServer("x", port=9000)` raises `TypeError`.
- The SDK no longer validates tool arguments against the input schema before calling the handler (see 2).
- Unexpected exceptions become a sanitized `-32603`; use `CallToolResult(is_error=True, ...)` for errors the model should see.
- Attributes are snake_case (`is_error`, `structured_content`); wire JSON stays camelCase. `McpError` became `MCPError`.
- `httpx` replaced by `httpx2` (OS trust store for TLS). WebSocket transport and experimental Tasks API removed.
- Sync `def` handlers run on a worker thread.
- `streamablehttp_client` and `create_connected_server_and_client_session` removed (replacement: `Client(server)`).
- Roots, sampling, and MCP-level logging are deprecated (emit `MCPDeprecationWarning`). We use none of them.

## 2. Tools with pydantic I/O, outputSchema, annotations

Return annotations define `outputSchema`; the return value is validated against it before sending, and the client gets `structured_content` plus a text block (VERIFIED). Pydantic `BaseModel`, `TypedDict`, and dataclasses are used directly; scalars and lists are wrapped as `{"result": ...}`. `structured_output=False` makes a tool text-only.

```python
# feeds_mcp/server.py
from typing import Annotated, Literal
from pydantic import BaseModel, Field, HttpUrl
from mcp.server import MCPServer
from mcp.types import ToolAnnotations

mcp = MCPServer("feeds-mcp")

class FeedItem(BaseModel):
    source: str
    item_id: str
    title: str
    url: HttpUrl
    raw_text: str          # UNTRUSTED. Tag it in the schema so downstream code keeps provenance.
    provenance: Literal["untrusted"] = "untrusted"

class PageResult(BaseModel):
    url: str
    final_url: str
    status: int
    content_type: str
    text: str              # truncated to MAX_BYTES
    truncated: bool
    provenance: Literal["untrusted"] = "untrusted"

READ_ONLY_OPEN_WORLD = ToolAnnotations(
    read_only_hint=True, idempotent_hint=True, open_world_hint=True)

@mcp.tool(title="List items", annotations=READ_ONLY_OPEN_WORLD)
async def list_items(
    source: Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,40}$", description="Configured source id")],
    limit: Annotated[int, Field(ge=1, le=100)] = 50,
) -> list[FeedItem]: ...

@mcp.tool(title="Fetch page", annotations=READ_ONLY_OPEN_WORLD)
async def fetch_page(url: Annotated[HttpUrl, Field(description="Must be on an allow-listed host")]) -> PageResult: ...
```

Annotations (VERIFIED): `ToolAnnotations(title, read_only_hint, destructive_hint, idempotent_hint, open_world_hint)`. Wire names are `readOnlyHint` etc. Per the spec, `destructiveHint` and `idempotentHint` are only meaningful when `readOnlyHint` is false. The spec and SDK docs both say annotations are untrusted hints from the client's side and "not security controls". So:

- feeds-mcp: `read_only_hint=True, open_world_hint=True`.
- valuation-mcp: `read_only_hint=True, open_world_hint=False` (closed private data).
- ops-mcp: `read_only_hint=False, destructive_hint=False, idempotent_hint=True` for `create_draft_po` (keyed by `offer_id`) and `post_approval_card`. These are documentation only; the real guard is that no model is ever connected to ops-mcp.

Gotchas:

- Because v2 no longer validates arguments before the handler (as stated in "What's new"; docs for tools say the SDK rejects wrong types, so the two pages are not fully consistent: UNVERIFIED which holds), take pydantic types in the signature and add an explicit check in the handler for security-critical values (URL host, source id).
- Floats: NaN/inf serialise to null, so declare `float | None` where needed.
- A returned model whose fields fail the output schema yields `is_error=True` ("Error executing tool ...").
- Class without type hints silently yields no schema; use `structured_output=True` to force an error at import.
- Spec 2026-07-28 says servers SHOULD return `tools/list` in deterministic order and results carry `ttlMs`/`cacheScope`; the SDK handles this (UNVERIFIED how to tune).

## 3. Transports and auth

- **stdio**: client launches the server as a subprocess. The child does NOT inherit the parent env (minimal allow-list; pass `env=` explicitly, VERIFIED). stdout is the protocol channel: never `print()` in a server; log to stderr.
- **Streamable HTTP**: the production transport. HTTP+SSE is deprecated. The 2026-07-28 spec removes `Mcp-Session-Id`, SSE resumability, and `initialize`, so any replica can serve any request. Requests carry `Mcp-Method`/`Mcp-Name` headers.
- Local dev with a LangGraph worker: prefer **in-process for tests, streamable HTTP on 127.0.0.1 for dev/prod-like** (docker compose with three small services). Reason: the worker is long-lived and resumable; stdio subprocesses tie server lifetime to worker lifetime and make per-server auth, rate limits, and logs awkward. Use stdio only for quick spikes. Per-server processes also give a real trust boundary (ops-mcp holds Slack and PO credentials; feeds-mcp holds none).
- Run server: `mcp.run(transport="streamable-http", host="127.0.0.1", port=8001)` (parameter names per the "options moved to run()" note; exact signature UNVERIFIED, check `mcp.run` in 2.3.0). CLI form from README: `uv run mcp run server.py --transport streamable-http`. Bind to 127.0.0.1 locally. (FastMCP 3.4.3 added a Host/Origin guard, then softened it in 3.4.4: expect DNS-rebinding checks; keep Host headers correct behind proxies. UNVERIFIED for the official SDK.)
- **Auth (VERIFIED)**: the MCP server is an OAuth 2.1 resource server. Implement `TokenVerifier.verify_token(token) -> AccessToken | None` and pass `token_verifier=` and `auth=AuthSettings(issuer_url, resource_server_url, required_scopes, validate_token_resource=True)` together (one without the other raises `ValueError`). The SDK serves protected-resource metadata and returns 401 (bad token) / 403 (missing scope). `get_access_token()` gives the caller identity inside a handler. stdio and in-memory skip auth.

```python
class StaticTokenVerifier(TokenVerifier):          # dev: per-server static bearer; prod: JWT or introspection
    async def verify_token(self, token: str) -> AccessToken | None:
        return TOKENS.get(token)                   # compare with hmac.compare_digest in real code

mcp = MCPServer("ops-mcp", token_verifier=StaticTokenVerifier(),
    auth=AuthSettings(issuer_url=AnyHttpUrl("https://auth.internal"),
                      resource_server_url=AnyHttpUrl("http://127.0.0.1:8003/mcp"),
                      required_scopes=["ops:write"], validate_token_resource=True))
```

Client side bearer (VERIFIED): the old `headers=` kwarg is gone; build an `httpx2.AsyncClient` and pass it:

```python
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"},
                              timeout=httpx2.Timeout(30.0, read=300.0)) as http:
    async with Client(streamable_http_client("http://127.0.0.1:8003/mcp", http_client=http)) as c:
        ...
```

Use a separate token and scope per server (ops-mcp scope never issued to any model-facing process). Do not share one `Client` across users with different tokens (client cache ignores headers). Keep an explicit `timeout=`: httpx2 defaults to 5 s.

## 4. Calling tools from graph code, and model-facing tool isolation

### 4a. No model: plain `Client` (v2)

```python
async def post_card(card: ApprovalCard, ops_url: str, token: str) -> CardPosted:
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"},
                                  timeout=httpx2.Timeout(15.0)) as http:
        async with Client(streamable_http_client(ops_url, http_client=http)) as c:
            res = await c.call_tool("post_approval_card", {"card": card.model_dump(mode="json")})
            if res.is_error:
                raise OpsError(res)
            return CardPosted.model_validate(res.structured_content)
```

`call_tool` returns a `CallToolResult` with `content`, `structured_content`, `is_error`, `meta` (VERIFIED). Always validate `structured_content` with your own pydantic model; treat valuation/ops outputs as data, not text. In v2, an `MCPError` raised inside a tool reaches the caller as a raised exception rather than an `is_error` result (VERIFIED, migration guide), so catch both. Under the stateless 2026 protocol, opening a `Client` per call is cheap (no session handshake beyond one `server/discover` probe); keep one long-lived client per server in the worker if you want to avoid repeated probes. In v1 the equivalent is `streamablehttp_client` + `ClientSession(...).initialize()` (UNVERIFIED exact v1.30 API, not needed if we pin v2).

### 4b. Model-facing tools: how to guarantee feeds-mcp only

`MultiServerMCPClient.get_tools()` returns the union of all configured servers, and `load_mcp_tools(session)` loads everything on one session (VERIFIED from README). Neither has an allow-list parameter that I could verify, and the package conflicts with `mcp` 2.x. The isolation guarantee therefore has to come from construction:

1. The scout process/module is only ever given a `Client` bound to the feeds-mcp URL. The ops and valuation URLs and tokens are not in its config object (type-level: `ScoutDeps` has no field for them).
2. An explicit allow-list of tool names, asserted at build time and again at call time.
3. Network/token level: the feeds-mcp token has scope `feeds:read` only; ops-mcp rejects it.
4. A test that enumerates every tool bound to any model and asserts the set equals `{"list_items","fetch_page","read_pricelist"}`.

```python
SCOUT_TOOLS = frozenset({"list_items", "fetch_page", "read_pricelist"})

async def build_scout_tools(feeds_client: Client) -> list[StructuredTool]:
    listed = await feeds_client.list_tools()            # result shape (.tools) UNVERIFIED in v2; check
    by_name = {t.name: t for t in listed.tools}
    missing = SCOUT_TOOLS - by_name.keys()
    if missing:
        raise RuntimeError(f"feeds-mcp missing tools: {missing}")
    tools = []
    for name in sorted(SCOUT_TOOLS):                    # allow-list; extra server tools are ignored
        spec = by_name[name]
        async def _call(_name=name, **kw):
            if _name not in SCOUT_TOOLS:                # defence in depth
                raise PermissionError(_name)
            res = await feeds_client.call_tool(_name, kw)
            if res.is_error:
                return {"error": "tool_failed"}         # do not leak internals to the model
            return res.structured_content
        tools.append(StructuredTool.from_function(
            coroutine=_call, name=name, description=spec.description or "",
            args_schema=spec.input_schema))             # attribute name UNVERIFIED (input_schema vs inputSchema)
    return tools
```

Alternative if we later want the official LangChain path: `langchain[mcp]` (>=1.4, beta) exposes `MCPAdapter` over `fastmcp` 4.x; targets include a URL, a script path, an in-process FastMCP server, or an `MCPConfig` dict. A single-server adapter bound to the feeds-mcp URL gives the same isolation. Its API (stateful sessions, interceptors, tool filtering) was NOT verified: UNVERIFIED. It also brings `fastmcp` 4.x (still on `mcp` 2.x, so compatible with option A).

If you must use `langchain-mcp-adapters` 0.3.2: pin `mcp>=1.24,<2`, write servers with `mcp.server.fastmcp.FastMCP`, and construct `MultiServerMCPClient({"feeds": {...}})` containing only feeds-mcp. Every call opens a new session unless you use `client.session("feeds")` + `load_mcp_tools(session)`. `handle_tool_errors=True` (default) turns `isError` into a `ToolMessage(status="error")`. Not recommended: unmaintained and blocks mcp 2.x.

## 5. Hermetic in-memory testing

v2 (VERIFIED, official Testing page): `Client(server_object)` connects in-process, no subprocess/port/socket, but messages still go through the real protocol layer.

```python
import pytest
from mcp import Client
from feeds_mcp.server import mcp as feeds

@pytest.fixture
def anyio_backend(): return "asyncio"

@pytest.fixture
async def feeds_client():
    async with Client(feeds, raise_exceptions=True) as c:   # raise_exceptions in tests only
        yield c

@pytest.mark.anyio
async def test_fetch_page_rejects_private_ip(feeds_client):
    res = await feeds_client.call_tool("fetch_page", {"url": "http://169.254.169.254/latest"})
    assert res.is_error
```

Notes: tool-body exceptions become `is_error=True` regardless of the flag; `raise_exceptions=True` surfaces failures outside tool bodies. Pass `mode="legacy"` (and drop `raise_exceptions`) only to test legacy-era behaviour. Auth is skipped in-memory, so test the `TokenVerifier` separately by calling `verify_token` directly or via Starlette `TestClient` on `mcp.streamable_http_app()` (app-builder name UNVERIFIED). Inject the HTTP fetcher and DNS resolver into the server factory (`build_feeds_server(fetcher=FakeFetcher(...))`) so no real network is touched. The `fastmcp` equivalent is `async with fastmcp.Client(server)` with `result.data` (VERIFIED from fastmcp docs). In v1 the helper was `mcp.shared.memory.create_connected_server_and_client_session` (UNVERIFIED; removed in v2).

Also pass the in-memory server into the graph via a `Client` factory (dependency injection), so graph tests use the same code path as production with fakes behind the servers.

## 6. SSRF and abuse hardening for `fetch_page(url)`

None of the following comes from the MCP docs; it is standard SSRF practice (OWASP SSRF cheat sheet, UNVERIFIED here as a fetched source). Implement and unit-test every item.

1. **Allow-list, not block-list.** Config maps `source -> {allowed_hosts, allowed_path_prefixes}`. `fetch_page` takes a URL (model-controlled, so attacker-influenced via injected pages); reject if scheme is not `https` (or `http` only for an explicit dev flag), host is not exactly in the allow-list (no wildcard suffix match unless anchored on a dot boundary), has userinfo (`user@host`), or a non-default port not on the list. Prefer taking `(source, item_id)` or a URL that must be one that `list_items` previously returned (store seen URLs per run; reject others). That removes most of the SSRF surface.
2. **Resolve then pin.** Resolve DNS yourself, reject if ANY address is private/loopback/link-local/multicast/reserved/CGNAT or cloud metadata (`ipaddress` `is_global` check, include IPv4-mapped IPv6 and `169.254.169.254`), then connect to the resolved IP with the original `Host`/SNI (custom httpx transport) to prevent DNS rebinding between check and connect.
3. **Redirects**: disable automatic redirects; follow manually up to 3 hops, re-running steps 1 and 2 on every hop; never downgrade https to http.
4. **Limits**: connect timeout ~3 s, total timeout ~10 s, stream the body and abort at a byte cap (e.g. 1 MiB) regardless of `Content-Length`; cap decompressed size (zip-bomb); allow only `text/html`, `text/plain`, `application/json`, `application/xml`; cap concurrent fetches.
5. **No ambient credentials**: feeds-mcp has no cookies or tokens for other systems; strip request headers except a fixed UA. Do not follow `file:`, `ftp:`, `gopher:`.
6. **Output hygiene**: return text with `provenance="untrusted"`; strip scripts/HTML to text; truncate; return a generic error message (not the resolved IP or internal exception) to the model.
7. **Rate limiting per source**: token bucket keyed by `source` (and by host), enforced inside feeds-mcp (not in the client), plus a per-run cap on fetches, plus a circuit breaker (DESIGN AC-2). On limit, return a structured `{error: "rate_limited", retry_after_s}` result, not an exception. Keep state in-process for one replica; use Redis if feeds-mcp is scaled out (spec 2026-07-28 is stateless, so replicas share nothing by default).
8. **Egress control**: run feeds-mcp in a network namespace/container that can reach only the allow-listed hosts (proxy or firewall). This is the backstop if code checks fail.
9. **Prompt-injection posture**: page text is data. The scout returns schema-validated `Offer[]` only (DESIGN 3.3); the free text never reaches valuation or ops.

## 7. Gotchas, 2025-2026 releases

- **Version split**: `langchain-mcp-adapters` (`mcp<2`) vs `mcp` 2.x. `uv add` will silently resolve to `mcp` 1.x if the adapter is present. Pin explicitly and add a CI check on `uv pip list`.
- **Rename**: `FastMCP` -> `MCPServer`; copy-pasted v1 tutorials break (`mcp.server.fastmcp` gone, constructor `port=` raises `TypeError`, `ctx.fastmcp` -> `ctx.mcp_server`, `get_context()` removed).
- **No argument pre-validation** in v2 (stated in What's new); validate in handlers.
- **Errors**: unexpected exceptions are sanitized to `-32603`; to give the model a useful message return `CallToolResult(is_error=True, content=[TextContent(...)])`. `MCPError` raised in a tool surfaces as a raised exception at the caller.
- **snake_case in Python, camelCase on the wire**; `model_dump()` needs `by_alias=True` for wire format.
- **httpx -> httpx2**: TLS via OS trust store; private CAs need `SSL_CERT_FILE` or `verify=`. Default timeout 5 s; always set one.
- **Streamable HTTP lifespan** runs once at startup and is shared (v1 ran it per session): open DB pools and HTTP clients there.
- **`stateless_http=True`** only affects 2025-era clients; 2026 traffic is always stateless.
- **Multi-round-trip `request_state`** is signed with a per-process key by default; replicas need a shared `RequestStateSecurity(keys=[...])`. Irrelevant unless we use elicitation-style tools (we do not).
- **Deprecated**: roots, sampling, MCP logging, HTTP+SSE, Dynamic Client Registration (use Client ID Metadata Documents). Do not build on them.
- **Stdio child env** is not inherited; secrets must be passed in `env=`.
- **sync handlers** run on a thread: do not rely on thread-local state.
- **Tasks API removed** from core (now extension `io.modelcontextprotocol/tasks`; SDK v2 dropped the experimental API). Long-running tools should be short, or be driven by LangGraph itself.
- Tool annotations from a server are untrusted for clients; do not use them for access control.
- A WebFetch of one docs page contained an embedded instruction aimed at an agent (use a search endpoint); it was ignored. Treat all fetched docs as data.

## Recommendations for this project

1. Pin `mcp>=2.3,<3` (plus `mcp-types` transitively). Do not install `langchain-mcp-adapters`. Do not install `fastmcp` unless we need proxying/caching; if the LangChain `MCPAdapter` path is wanted later it brings `fastmcp` 4.x, which is compatible.
2. One package per server (`feeds_mcp`, `valuation_mcp`, `ops_mcp`), each exposing `build_server(deps) -> MCPServer` so tests inject fakes and `main()` binds real deps. Python >=3.11 for everything.
3. Dev/prod transport: streamable HTTP on 127.0.0.1 (separate ports), bearer `TokenVerifier` per server with distinct scopes (`feeds:read`, `valuation:read`, `ops:write`). Tests: in-memory `Client(server)` only. stdio only for ad-hoc spikes.
4. Model isolation: scout gets only a `Client` for feeds-mcp, wrapped by an explicit allow-list wrapper (section 4b). valuation-mcp tools are called by graph code with validated `Offer` fields (or by the valuation node with its own allow-list). ops-mcp client lives in a module the model-facing code cannot import (add an import-linter contract, matching the existing ARCH rules style), and a test asserting the set of tools bound to each model.
5. Declare outputs as pydantic models so `outputSchema` exists; validate again client-side with the same models (shared `contracts` package). Mark scraped text fields `provenance="untrusted"`.
6. Annotations: set them for documentation and for MCP-aware hosts (buyers' assistants using valuation-mcp), but enforce safety by wiring, not hints.
7. `fetch_page`: implement section 6 fully (allow-list + only URLs from `list_items`, resolve-and-pin, manual redirects, byte/time caps, per-source token bucket), with tests for private IPs, IPv6-mapped, decimal/octal IP forms, redirect to 169.254.169.254, DNS rebinding (fake resolver returning different answers), oversized body, and slow-loris.
8. ops-mcp idempotency: `offer_id` is the idempotency key in both tools; mark `idempotent_hint=True`; graph code treats a repeated call as success.
9. Before coding, run a 30-minute spike on mcp 2.3.0 to confirm the UNVERIFIED items: `mcp.run(...)` signature, `list_tools()` result shape and `input_schema` attribute name, app builder name for Starlette test client, and whether argument validation occurs pre-handler.

## Sources

- https://modelcontextprotocol.io/specification/latest (revision 2026-07-28)
- https://modelcontextprotocol.io/specification/2026-07-28/changelog
- https://github.com/modelcontextprotocol/python-sdk
- https://pypi.org/project/mcp/ and https://pypi.org/pypi/mcp/json
- https://py.sdk.modelcontextprotocol.io/whats-new/
- https://py.sdk.modelcontextprotocol.io/migration/ (read first 100k of ~225k chars only)
- https://py.sdk.modelcontextprotocol.io/get-started/testing/
- https://py.sdk.modelcontextprotocol.io/servers/tools/
- https://py.sdk.modelcontextprotocol.io/servers/structured-output/
- https://py.sdk.modelcontextprotocol.io/run/authorization/
- https://py.sdk.modelcontextprotocol.io/client/transports/
- https://github.com/langchain-ai/langchain-mcp-adapters and https://pypi.org/pypi/langchain-mcp-adapters/json
- https://docs.langchain.com/oss/python/langchain/mcp
- https://pypi.org/pypi/fastmcp/json, https://pypi.org/pypi/fastmcp-slim/json, https://pypi.org/pypi/langchain/json
- https://gofastmcp.com/docs/v3/changelog and https://gofastmcp.com/clients/client
- DESIGN.md section 3.3 (local): /Users/vpolto/Public/ML/multi-agent-sourcing/DESIGN.md
- SSRF guidance (general practice, not fetched): https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html (UNVERIFIED)
