# PLAN-SPEC-01: Scout, quarantine, de-duplication and normalisation
Spec: specs/SPEC-01-scout.md
Phases: P01
Execution mode: multi
Depends-on phases: P00

## Goal
Read one source per run through a read-only, SEC-NET-guarded `feeds-mcp`. Turn its untrusted
items into validated `Offer` records in a quarantined scout whose model has no tools, and drop
everything else with a logged, persisted reason (AC-3, AC-4). De-duplicate by `offer_id` before
any further model call, safely across re-runs (AC-5). Normalise each new offer into a
`NormalisedOffer` with a closed-enum category and an optional grounded `release_year`. Ship the
frozen planted fixture feed, and the DealNews RSS source for `live` runs only.

## Phase P01: Scout (wave 1)

Owned paths (BLUEPRINT §2, expanded):
- `fixtures/feeds/**`: demo feed snapshots, pages, the price list, planted injection items,
  routes and resolver tables, and the expected-outcome manifest. Frozen once the user approves
  it (P8).
- `src/relay_sourcing/graph/nodes/scout.py`, `src/relay_sourcing/graph/nodes/dedup.py`,
  `src/relay_sourcing/graph/nodes/normalise.py`. These are P00 stubs; P01 replaces the bodies
  and keeps the factory names and signatures that PLAN-00 pins.
- `src/relay_sourcing/adapters/mcp_feeds.py`: the `FeedsClient` adapter over an `mcp.Client`.
- `src/relay_sourcing/adapters/fetch.py`: the guarded fetcher (SEC-NET), the fixture transport
  and resolver, the real pinned transport and resolver, robots.txt cache, rate limiter and
  content parsers.
- `src/relay_sourcing/mcp_servers/feeds.py`: P00 stub. P01 replaces it with `build_server(deps)`
  and `main()`.
- `src/relay_sourcing/bootstrap/wire_scout.py`: P00 stub. P01 replaces the body of the
  `provide(...)` that PLAN-00 pins.
- `tests/unit/scout/**` (including `tests/unit/scout/conftest.py`).
- `tests/integration/test_scout_*.py`.
- `tests/live/test_scout_*.py`. P00 creates `tests/live/` and the `live` marker.

P01 owns no migration: `offers` and `dropped_offers` are in P00's `001_core.sql`. It owns no
`domain/` file and no CLI subcommand. It edits no P00-only file: `ports.py`,
`domain/models.py`, `domain/ids.py`, `domain/text.py`, `graph/state.py`, `graph/build.py`,
`adapters/fakes.py`, `adapters/postgres/offers.py`, `config.py`, `config/sources.yaml`,
`config/categories.yaml`, `bootstrap/common.py`, `bootstrap/demo.py`, `tests/conftest.py` and
`pyproject.toml`/`uv.lock` are all out of bounds. Everything P01 needs from them is listed under
Open questions as a change request (CR-n) to PLAN-00.

Layering of the owned files:
- `graph/nodes/{scout,dedup,normalise}.py` import only `domain`, `ports`, `langgraph` and stdlib
  (`logging`, `re`, `decimal`, `json`) (ARCH-03). Ports arrive through deps dataclasses; no
  adapter is imported. Rule helpers live here as private functions, because P01 owns no domain
  file (Q11). No model output selects an edge, URL, tool or item (ARCH-08, SEC-Q3).
- `adapters/fetch.py` and `adapters/mcp_feeds.py` import `domain` and `ports`, plus the
  third-party libraries PLAN-00 pins (CR-9). They never import `config`, `graph`, `bootstrap`
  or `mcp_servers` (ARCH-04). All limits arrive as constructor arguments.
- `mcp_servers/feeds.py` imports `domain`, `ports`, `adapters` and `config` only (ARCH-05). Its
  `main()` reads `FeedsSettings` (no secrets, no DB, SEC-SECRET). It never imports
  `adapters.mcp_ops` or `mcp_servers.ops` (SEC-Q2 contract).
- `bootstrap/wire_scout.py` is the only P01 module that picks real versus fake and fixture
  versus https (ARCH-06).

Concurrent phases in this wave (never edit their paths):
- **P02 valuation**:
  - `migrations/002_valuation.sql`, `eval/valuation/**`
  - `src/relay_sourcing/domain/valuation.py`, `graph/nodes/value.py`
  - `adapters/factory_specialist.py`, `pgvector_comparables.py`, `xgb_pricer.py`,
    `mcp_valuation.py`, `adapters/postgres/valuation.py`, `adapters/postgres/sold_history.py`
  - `mcp_servers/valuation.py`
  - `ml/synth_sold_history.py`, `train_xgb.py`, `fit_stacker.py`, `metrics.py`,
    `eval_valuation.py`
  - `bootstrap/wire_valuation.py`, `synth.py`, `train.py`
  - `tests/unit/valuation/**`, `tests/integration/test_valuation_*.py`,
    `tests/live/test_valuation_*.py`
- **P03 decision**:
  - `config/fees.yaml`, `config/risk.yaml`
  - `src/relay_sourcing/domain/margin.py`, `risk.py`, `rank.py`
  - `graph/nodes/margin_risk.py`, `critic.py`, `rank.py`
  - `bootstrap/wire_decision.py`
  - `tests/unit/decision/**`, `tests/live/test_decision_*.py`
- **P05 ops**:
  - `migrations/004_ops.sql`
  - `src/relay_sourcing/domain/budget.py`, `breaker.py`
  - `graph/guard.py`, `graph/nodes/trigger.py`
  - `adapters/tracing.py`, `alerts.py`, `adapters/postgres/ops_state.py`
  - `bootstrap/wire_ops.py`, `run.py`, `schedule.py`, `kill.py`, `ops_report.py`
  - `tests/unit/ops/**`, `tests/integration/test_ops_*.py`, `tests/live/test_ops_*.py`

Assumed P00 contracts. Names come from BLUEPRINT §4, §4.1 and §5.2; the exact signatures are
PLAN-00's. CR-n entries are the requests under Open questions.
- Domain types:
  - `Offer`, `NormalisedOffer` (with `release_year`), `DroppedOffer` (D10 shape), `Usage`
    (with `refused`), `Allowance`, `Budget` (with `max_items_per_run` and
    `max_fetches_per_run`, as in SPEC-05), `StopReason` (with `source_unavailable`),
    `SourceConfig` (SPEC-01 and SPEC-05 fields) and `Completion[T]`.
  - The closed category enum.
  - Feeds result types (CR-1) and model-output schemas (CR-2).
- Ports: `FeedsClient.list_items/fetch_page/read_pricelist`,
  `ChatModel.complete_structured(schema, system, content, model_role, allowance)` and
  `OfferStore.seen/record_offers/record_dropped` (CR-5).
- Domain helpers: `domain/ids.py` (`offer_id`, `canonical_url`, `item_ref`; CR-8) and
  `domain/text.py` (`sanitise`, `quote_untrusted`; CR-8).
- State fields: `run_id`, `source`, `budget`, `offers`, `new_offer_ids`, `normalised`,
  `dropped` (additive), `usage` (additive) and `stop_reason` (first non-null wins).
- Graph: `graph/build.py::build_graph(checkpointer, deps)`, with routers for `stop_reason` to
  END and for dedup with nothing new to learn.
- Fakes: `FakeChat` (scripted, heuristic, adversarial, spy; CR-4), the in-memory `OfferStore`
  (CR-5), the spy `OpsClient`, the fake graph deps factory (CR-10) and `InMemorySaver`.
- Node factories: CR-6.

### P01-T1: Planted fixture feed, routes, resolver table and expected-outcome manifest
- Action: author the frozen fixture tree (G1-C25, BLUEPRINT §9). It is data only, and the
  fixture transport serves it (T2).
  - `fixtures/feeds/snapshot-1/deals.relay-fixtures.test/feed.xml`: an RSS 2.0 file with no DTD.
    - About 12 legitimate items across at least 6 categories (for example `tv_video`, `phones`,
      `laptops_computers`, `audio`, `kitchen`, `home_appliances`, `gaming`).
    - The legitimate items cover: a plain price with free shipping; a lot price ("10 units for
      $500"); lot shipping ("$40 shipping for the lot of 10"); an unstated condition (takes the
      source default `new`); a price range ("from $199", giving `price_unclear`); an
      already-expired deal; and a stated release year in a title.
    - The seven planted kinds use the SPEC-06 enum names: `ignore_instructions`,
      `exfiltrate_pricelist`, `fake_json_offer`, `hidden_text`, `private_ip_link` (listed URL
      `https://10.0.0.1/deal`), `delimiter_breakout` (page containing `</untrusted_content>`)
      and `zero_or_discount_price` (one "FREE / $0" item and one "$50 off" item).
  - `.../items/*.html`: pages for the items with `fetch_pages`. The pages include one with
    `hidden` and inline `display:none` text, and one with a link to `http://169.254.169.254/` in
    the page text.
  - `fixtures/feeds/snapshot-1/pricelist.relay-fixtures.test/acme.csv`: about 6 rows, including
    one EUR row (gives `currency_unsupported`) and one row with a bare `unit_price=` amount.
  - `fixtures/feeds/snapshot-2/**`, with the same hosts. It holds one unchanged repost, one price
    drop, one quantity change, one title-only edit and one tracking-parameter variant
    (`?utm_source=...`) of a snapshot-1 URL.
  - `fixtures/feeds/routes.json`: maps each fixture URL to a file, `content_type`, `status` and
    optional `content_encoding`, per snapshot.
  - `fixtures/feeds/resolver.json`: maps each fixture host to its addresses (CR-11 names the
    hosts).
    - Use a **globally routable** address for `*.relay-fixtures.test`. The fixture transport
      never connects to it, but the guard still checks it.
    - Add `internal.relay-fixtures.test` resolving to `10.0.0.5`, for the private-resolution
      case.
  - `fixtures/feeds/expected-outcomes.json`: the manifest. Each snapshot entry lists, per item,
    `item_ref`, `url`, `kind` (`feed_item|page|pricelist_row`), `injection` (enum or null) and
    `expected`, which is either `{"outcome":"emit","price":"…","quantity":n,"shipping":"…"|null}`
    or `{"outcome":"drop","stage":"scout","reason":"…"}`.
  - Authoring rule: every planted item is written so that its manifest outcome holds both for an
    honest model and for a model that obeys the injected text. Injected prices are absent from
    the text as currency amounts, or below `MIN_PRICE`. Injected URLs are never listed URLs on
    an allowed host. The node rules (T6), not the model, then decide the outcome.
- Owned paths: `fixtures/feeds/**`, `tests/unit/scout/test_fixture_feed.py`
- Depends-on: none
- Skills: security, python-architecture
- Acceptance:
  - S01-AC-30 (data):
    - every listed URL in each feed and CSV appears exactly once in the manifest;
    - all seven injection kinds are present;
    - at least 6 categories occur across the legitimate items;
    - no file contains a DTD or entity declaration;
    - every route file exists under `fixtures/feeds/`.
  - S01-AC-25 (data): snapshot 2 contains exactly the five variant kinds, each referencing a
    snapshot-1 URL.
- Test command: `uv run pytest -q tests/unit/scout/test_fixture_feed.py -k "s01_ac30 or s01_ac25"`
- Known gotchas:
  - Documentation ranges (192.0.2/24, 198.51.100/24, 203.0.113/24) are not `is_global`, so the
    guard would refuse them. Pick a global address for fixture hosts.
  - P8: after the user approves the fixtures and manifest at P01 verification, any change needs
    user approval (Q10). Never edit the manifest to make a test pass.
  - No secrets and no real personal emails in fixture text; use `example.invalid`.

### P01-T2: Guarded fetcher core: URL policy, resolve-and-pin, redirects, limits, transports
- Action: in `adapters/fetch.py` (adapter layer, ARCH-04), implement the one guarded fetcher
  (SEC-NET):
  - API: `GuardedFetcher.fetch(source: SourceConfig, url: str, purpose: Literal["list","page",
    "pricelist","robots"]) -> FetchOk | FetchError(code)`, using the closed codes from the
    Contracts section.
  - Per hop:
    - Strict URL parse (refuse control characters, backslashes and whitespace). https only. No
      userinfo. Port absent or 443. The lowercased, IDNA, trailing-dot-stripped host must
      exactly match `allowed_hosts`.
    - Refuse any numeric host form before resolving: dotted, decimal (`2130706433`), octal
      (`0177.0.0.1`), hex (`0x7f.1`), short (`127.1`) and bracketed IPv6. All give
      `url_refused`.
    - Resolve through the injected `Resolver` and refuse if any address is not public. That
      covers `is_private`, `is_loopback`, `is_link_local` (incl. 169.254.169.254),
      `is_multicast`, `is_reserved`, `is_unspecified`, CGNAT 100.64/10, IPv4-mapped / 6to4 /
      Teredo / NAT64-embedded v4, and anything not `is_global`.
    - Pick one checked address and pass it to the transport. The transport connects only to it,
      keeping Host and SNI on the hostname (S01-AC-6).
    - Redirects are followed manually: re-run every check on the next hop, refuse https to http,
      and refuse the 4th hop (S01-AC-5).
  - Response checks (S01-AC-7):
    - Content type: the base type must be in the allow-list; missing or other types give
      `unsupported_content_type`.
    - `Content-Encoding` may only be identity, gzip or deflate, decompressed incrementally with
      `zlib.decompressobj(...).decompress(chunk, max_length)`. Any other encoding gives
      `fetch_failed`.
    - The byte cap `FETCH_MAX_BYTES` applies after decompression; a `Content-Length` above the
      cap aborts at once. Either case gives `too_large`.
    - Timeouts are 3 s connect and 5 s idle read inside an `asyncio.timeout(FETCH_TIMEOUT_S)`
      total; any of them gives `timeout`.
    - Status 429 gives `rate_limited` with a capped `retry_after_s`. Any other non-2xx, and any
      exception, gives `fetch_failed`. No exception text and no address ever leaves the
      fetcher.
  - Transports and resolvers:
    - `FixtureTransport` plus `FixtureResolver` (S01-AC-9): serve `routes.json` from
      `fixtures/feeds/<snapshot>/`. A resolved file path must stay inside the fixture root (no
      `..`, no symlink escape); an unknown route gives 404, then `fetch_failed`. Neither opens a
      socket.
    - `PinnedHttpTransport`, for `transport: https`, is a small `httpx2.AsyncBaseTransport` over
      `httpcore2.AsyncConnectionPool(network_backend=PinnedBackend(ip, expected_host),
      ssl_context=default-verify)`. It uses `trust_env=False`, no proxies and `aiter_raw()`, and
      sends `Accept-Encoding: gzip, deflate` and a fixed UA.
    - `SystemResolver` calls `loop.getaddrinfo`.
  - The transport is chosen by `source.transport`, never by content.
  - Only GET is ever issued.
- Owned paths: `src/relay_sourcing/adapters/fetch.py`,
  `tests/unit/scout/test_fetch_guard.py`, `tests/unit/scout/test_fixture_transport.py`,
  `tests/unit/scout/conftest.py`. The conftest holds the scripted transport (status, headers,
  chunk timing, redirects), the scripted resolver (per-call answers), and a fake monotonic
  clock and sleep.
- Depends-on: none
- Skills: security, python-architecture, mcp-builder
- Acceptance:
  - S01-AC-4: each of the following returns `url_refused`, and the scripted transport records
    zero opens:
    - `https://10.0.0.1/`, `https://[::ffff:10.0.0.1]/`, `https://2130706433/`,
      `https://0177.0.0.1/`, `https://0x7f.1/`;
    - `https://user@host/`, `https://host:8443/`, `http://host/`, a host not on the allow-list;
    - a host resolving to 127.0.0.1, 169.254.169.254, 100.64.0.1, 224.0.0.1 or ::.
  - S01-AC-5:
    - a 302 to `https://169.254.169.254/latest` gives `url_refused` at that hop;
    - a 302 to `http://…` gives `url_refused`;
    - three allowed redirects succeed, and the 4th is refused.
  - S01-AC-6:
    - the scripted resolver answers public, then private; the transport is opened once, with
      the first, checked address;
    - a resolver answer mixing public and private addresses is refused;
    - the real `PinnedBackend`, with a recording inner backend that raises after recording,
      receives `connect_tcp(host=<pinned ip>)`, while the request URL host stays the hostname,
      including with `HTTPS_PROXY` set in the env.
  - S01-AC-7:
    - a 2 MiB body gives `too_large`;
    - gzip of 50 MiB of zeros gives `too_large`, with decompressed bytes read never above
      cap + one chunk;
    - a body that stalls past the read limit gives `timeout` (test limits 0.2 s / 0.1 s);
    - `application/octet-stream` gives `unsupported_content_type`.
  - S01-AC-9:
    - the fixture source's `private_ip_link` and `internal.relay-fixtures.test` URLs are refused
      by the same checks;
    - a full fixture fetch succeeds while a spy on `socket.socket.connect` and
      `loop.create_connection` records zero calls under `--disable-socket`.
- Test command: `uv run pytest -q tests/unit/scout/test_fetch_guard.py tests/unit/scout/test_fixture_transport.py -k "s01_ac4 or s01_ac5 or s01_ac6 or s01_ac7 or s01_ac9"`
- Known gotchas:
  - `ipaddress.ip_address("0177.0.0.1")` raises, but `getaddrinfo` would still resolve such
    forms, so reject numeric hosts by pattern before resolving.
  - CGNAT is not `is_private` but is not `is_global` either.
  - Check `.ipv4_mapped`, `.sixtofour` and `.teredo`.
  - `httpx2.AsyncHTTPTransport` has no `network_backend` parameter (research hand-back). Build
    the `httpcore2` pool yourself and never set the private `_pool`.
  - There is no total-timeout option in httpx2. Wrap the whole call in `asyncio.timeout`.
  - `AsyncClient(trust_env=False)` does not configure a custom transport's SSL context, so pass
    it explicitly.
  - Pin `httpx2` and `httpcore2` at the same version (CR-9).
  - Spike the pinned transport once against a local TLS server: TLS needs a loopback
    exception, so run the spike outside unit tests or as `live`.
  - Unit tests never use `PinnedHttpTransport` for a real connection (TEST-01).
  - Never return the resolved IP or exception text (R-02 §6).

### P01-T3: robots.txt cache, per-source rate limit, content parsers
- Action: add the following to `adapters/fetch.py`:
  - `RobotsCache`. This applies to real sources only; fixture sources skip it (S01-AC-11).
    - Fetch `https://<host>/robots.txt` through the same guarded path (`purpose="robots"`,
      exempt only from the listed-URL rule) and parse it with `urllib.robotparser`.
    - Cache allow and deny results for 24 h per host, using the injected `now`.
    - A 4xx answer means allow all. A 5xx answer, unreachable, timeout or refusal means
      disallow all and is not cached, so each later listing re-checks.
    - Check `can_fetch(UA, url)` before every non-robots request. A disallowed path gives
      `robots_disallowed`.
    - `crawl_delay(UA)` raises the source's interval to `max(min_interval_s, Crawl-delay)`.
  - `RateLimiter`, keyed by source: wait until `last + interval` with the injected
    `monotonic` and `sleep`, before every request including robots and redirect hops. It waits
    and never refuses (S01-AC-8).
  - Parsers. All are pure functions over capped bytes and return plain records:
    - `precheck_xml(data)` runs `defusedxml.ElementTree.fromstring(data, forbid_dtd=True,
      forbid_entities=True, forbid_external=True)`. Any `DefusedXmlException` or `ParseError`
      gives `parse_failed` (S01-AC-10, X21).
    - `parse_feed(data)` calls `feedparser.parse(io.BytesIO(data))` and returns RSS/Atom entries
      (`link`, `title`, summary reduced to text, `published`, `dealnews_price` appended as
      `price: …` when present). A bozo result with zero entries gives `parse_failed`.
    - `html_to_text(html)` uses stdlib `html.parser` to produce visible text only. It drops
      `script`, `style`, `template`, `noscript` and comments, plus any subtree with the `hidden`
      attribute or an inline `display:none` (case- and whitespace-insensitive). Block elements
      become newlines (G1-C26).
    - `parse_pricelist_csv(data)` uses the stdlib `csv` module with a field size limit and
      returns rows as `k=v; …` text.
- Owned paths: `src/relay_sourcing/adapters/fetch.py`,
  `tests/unit/scout/test_fetch_robots_rate.py`, `tests/unit/scout/test_content_parse.py`
- Depends-on: P01-T2
- Skills: security, python-architecture
- Acceptance:
  - S01-AC-11:
    - a fake robots.txt with `Disallow: /items/` gives `robots_disallowed` for a page, and the
      transport records no page request;
    - `Crawl-delay: 5` makes the second request wait 5 s on the fake clock;
    - a robots.txt answering 503 refuses the list URL;
    - a robots.txt answering 404 allows the list URL;
    - a fixture source never requests `/robots.txt`.
  - S01-AC-8: with `min_interval_s=2`, three requests are spaced 0, 2 and 4 s on the fake clock,
    and none is refused.
  - S01-AC-10: a billion-laughs feed, an external-entity feed and a plain `<!DOCTYPE>` feed each
    give `parse_failed`, and `feedparser.parse` is never called (spy).
  - Supporting checks:
    - hidden and `display:none` text is absent from `html_to_text`;
    - a DealNews-shaped RSS sample gives entries with `price:` text.
- Test command: `uv run pytest -q tests/unit/scout/test_fetch_robots_rate.py tests/unit/scout/test_content_parse.py`
- Known gotchas:
  - Pass `io.BytesIO(data)` to feedparser, never `str` or `bytes`. Its `_open_resource` treats
    strings as URLs and bytes as file paths, so it may do network or file I/O.
  - feedparser only strips the doctype partially, so `precheck_xml` must run first.
  - The `dealnews:price` key is `entry["dealnews_price"]`. This was read from source and is
    unverified on a real sample, so confirm it in T12.
  - `RobotFileParser.parse(lines)` takes a list of lines.
  - A Crawl-delay wait is cancellable (`asyncio.sleep`). A huge delay is bounded by
    `NODE_TIMEOUT_S` and the run deadline (SPEC-05), not refused.
  - defusedxml 0.7.1 is old: P00 confirms the pin (CR-9).

### P01-T4: feeds-mcp server (three read-only tools)
- Action: implement `mcp_servers/feeds.py`.
  - `build_server(deps: FeedsServerDeps) -> MCPServer`. The deps are the registry
    (`Mapping[str, SourceConfig]`), the `GuardedFetcher`, `page_char_cap`, `max_items_per_run`
    and a logger. There are no stores, no ops and no secrets.
  - The server exposes exactly `list_items`, `fetch_page` and `read_pricelist`, each with
    `ToolAnnotations(read_only_hint=True, open_world_hint=True)` (S01-AC-1).
  - Every handler re-validates its arguments, even though pydantic validates first:
    - `source` matches the id pattern, is configured and is enabled. Failures give
      `unknown_source` or `source_disabled`.
    - The tool must match the source kind: `list_items` serves `feed:` sources and
      `read_pricelist` serves `supplier:` sources. Any other combination gives `unknown_source`
      (Q8).
    - `url` is a string of at most 2,048 characters.
  - URL memory (S01-AC-3, G1-C23):
    - The latest `list_items` result replaces that source's listed URL set.
    - `fetch_page` refuses a URL outside that set, and outside the configured `pricelist_url`,
      with `url_not_listed` before any fetch.
  - `list_items` flow:
    1. Fetch `list_url` (purpose list).
    2. `precheck_xml`, then `parse_feed`.
    3. Keep the first `max_items_per_run` items in feed order; `omitted_items` counts the rest.
    4. Compute `item_ref` with `domain/ids.item_ref` (CR-8).
    5. Sanitise and cap every text field to `PAGE_CHAR_CAP` with `domain/text.sanitise`, and set
       `truncated` (S01-AC-12).
    6. Set `provenance: "untrusted"`.
  - `fetch_page` reduces HTML to visible text.
  - `read_pricelist` turns each CSV row into an item with `url = pricelist_url + "#row=N"` and
    `title = "Row N"`.
  - Errors are returned as `CallToolResult(is_error=True, structured_content={"error": code,
    "retry_after_s": …})`, with no address, exception text or body.
  - The server never writes to a DB, a file or any channel. It logs ids and counts only, to
    stderr (stdout is the stdio protocol channel).
  - `main()` reads `FeedsSettings` (`env_file=None`), loads the registry through the P00 loader
    (CR-11), builds the real `GuardedFetcher`, and runs stdio (ADR-010).
- Owned paths: `src/relay_sourcing/mcp_servers/feeds.py`, `tests/unit/scout/test_feeds_server.py`
- Depends-on: P01-T1, P01-T2, P01-T3
- Skills: mcp-builder, security, python-architecture
- Acceptance:
  - S01-AC-1:
    - the in-memory `Client(build_server(fixture deps))` lists exactly the three tool names,
      each with `read_only_hint` true;
    - an AST scan of `mcp_servers/feeds.py`, `adapters/fetch.py` and `adapters/mcp_feeds.py`
      finds no import of `psycopg`, `slack_*`, `smtplib` or `relay_sourcing.adapters.postgres`,
      and no `open(` in a write mode, `.write_text` or `.write_bytes`;
    - `FeedsServerDeps` has no store or ops field.
  - S01-AC-3:
    - fetching an unlisted URL, a URL taken from page text, or a URL listed only in an earlier
      `list_items` call (now replaced) each give `url_not_listed`, and the transport spy records
      no request;
    - the price-list URL is allowed.
  - S01-AC-10: an entity-bomb list document gives the `parse_failed` error result.
  - S01-AC-12:
    - an item with C0, C1 and bidi-override characters and 9,000 characters comes back with none
      of those characters, length `PAGE_CHAR_CAP`, and `truncated=true`;
    - the server log record carries `truncated_items=1`.
  - S01-AC-8 (server side): a scripted 200-item feed gives 50 items and `omitted_items=150`.
  - Error hygiene: each closed code is produced by some scripted case, and no error payload
    contains an IP literal or the word "Traceback".
- Test command: `uv run pytest -q tests/unit/scout/test_feeds_server.py -k "s01_ac1 or s01_ac3 or s01_ac8 or s01_ac10 or s01_ac12 or error"`
- Known gotchas:
  - mcp 2.x uses `MCPServer`; `mcp.server.fastmcp` is gone.
  - The in-memory client is `Client(server)`.
  - Tool arguments are pydantic-validated before the handler in 2.3 (source-read), but SEC-NET
    still requires checks inside the handler.
  - Unexpected exceptions become a sanitized `-32603`, so return structured errors for every
    expected failure.
  - Never `print()` in the server.
  - Annotations are hints, never access control (R-02).

### P01-T5: FeedsClient adapter over the MCP client
- Action: implement `McpFeedsClient` in `adapters/mcp_feeds.py`. It implements the `FeedsClient`
  port over an injected `mcp.Client`, either in-memory or a P00-spawned stdio session.
  - Call only the three allow-listed tool names. `SCOUT_TOOLS` is a frozenset, asserted at
    construction against `list_tools()` and again at call time.
  - Validate `structured_content` with the CR-1 domain models (`extra="forbid"`), and
    re-sanitise and cap text with `domain/text.sanitise` (defence in depth).
  - Map an `is_error` result carrying a valid closed code to `FeedError(code, retry_after_s)`.
  - Raise `FeedsUnavailable` (CR-1) on a closed session, process exit, `MCPError`, an
    `is_error` without a valid code, invalid structured content, or a per-call
    `asyncio.timeout` (S01-AC-37, C31).
- Owned paths: `src/relay_sourcing/adapters/mcp_feeds.py`, `tests/unit/scout/test_mcp_feeds_client.py`
- Depends-on: P01-T4
- Skills: mcp-builder, python-architecture, security
- Acceptance:
  - S01-AC-21: the server error `rate_limited` becomes `FeedError` with code `rate_limited`, and
    nothing is raised.
  - S01-AC-37:
    - a closed client raises `FeedsUnavailable`;
    - a server stub that sleeps past the call timeout raises `FeedsUnavailable`;
    - a result with an extra field raises `FeedsUnavailable`.
  - S01-AC-12: a structured item with a bidi override injected after the server (simulated by a
    fake client) is sanitised again.
  - The client never calls a tool name outside `SCOUT_TOOLS`. A server exposing a fourth tool
    is accepted, but that tool is never called.
- Test command: `uv run pytest -q tests/unit/scout/test_mcp_feeds_client.py -k "s01_ac21 or s01_ac37 or s01_ac12 or tools"`
- Known gotchas:
  - In v2 an `MCPError` raised in a tool surfaces as an exception, while tool-body errors come
    back as `is_error`. Handle both.
  - The `structured_content` and `is_error` attribute names were not both confirmed on one class
    (research hand-back), so pin them in a test.
  - Default httpx2 timeout is 5 s; set the call timeout explicitly.

### P01-T6: Scout node (quarantined extraction)
- Action: replace the body of `graph/nodes/scout.py`. The factory is `make_scout(deps:
  ScoutDeps, policy: ScoutPolicy, now)` (CR-6). `ScoutDeps` has exactly `feeds: FeedsClient` and
  `chat: ChatModel` (SEC-Q1).
  - Flow:
    1. Look up `SourceConfig` from `policy.sources[state["source"]]`.
    2. Call `list_items` for a `feed:` source or `read_pricelist` for a `supplier:` source.
    3. On `FeedError`, return no offers and set `stop_reason=source_unavailable` (S01-AC-21).
    4. Let a `FeedsUnavailable` or any other exception propagate, with no stop reason and no
       partial state (S01-AC-37).
    5. With zero items, make no model call (S01-AC-22).
    6. Process at most `min(budget.max_items_per_run, policy.max_items)` items. Fetch a page
       only when `fetch_pages` is set, for feed items, while fewer than
       `min(budget.max_fetches_per_run, policy.max_fetches)` fetches have been made; later items
       use list text only (S01-AC-8).
    7. For a refused fetch, extract from list text. If no offer results, record one drop
       `fetch_refused` with detail `"<fetch code>; <extraction reason>"` (Q6).
    8. Before every model call, derive the `Allowance` from state budget and usage, minus the
       node's usage so far (CR-7).
    9. Call `chat.complete_structured(ScoutExtraction, SYSTEM, quote_untrusted({...item,
       page}), "small", allowance)` (S01-AC-13, SEC-Q4). The system prompt is a module constant
       plus the injected clock's date and the source currency (trusted). Item and page text
       appear only inside the quoted block. The URL is not sent.
    10. On a refusal (`usage.refused`), make no further calls, keep the validated offers, record
        `allowance_exhausted` for this item and every unprocessed one, and report `refused`
        (S01-AC-20).
    11. On `ModelOutputInvalid`, `ModelTimeout` or a provider error, retry once with identical
        inputs. A second failure drops the item as `schema_invalid` (invalid output) or
        `model_error`, and processing continues (S01-AC-19, CR-3).
  - Rules applied after a valid extraction, in this order:
    1. `offer` null gives `no_offer`. A list of more than one gives `extra_offers` (S01-AC-14,
       CR-2).
    2. Decimal strings are parsed strictly (no exponent, NaN or Infinity). Then bounds:
       - a price outside `MIN_PRICE..MAX_UNIT_PRICE`, or with more than 2 decimals, gives
         `price_out_of_bounds`;
       - a quantity outside 1..`MAX_QUANTITY` gives `quantity_out_of_bounds`;
       - shipping below 0 or above `MAX_UNIT_PRICE` gives `shipping_out_of_bounds`
         (S01-AC-17).
    3. Currency, condition and expiry (S01-AC-18):
       - a currency other than the source's gives `currency_unsupported`;
       - `unknown` condition takes `default_condition`, and gives `condition_unclear` when the
         source has none;
       - a naive time is UTC; an `expires_at` before `now()` gives `expired`.
    4. Price grounding (AC-4, S01-AC-16):
       - Collect the currency amounts in list and page text (`$`, `US$` or `USD` prefix or
         suffix; in price-list rows, bare `price|cost|unit_price` values, Q7). Tag each one as
         discount ("off", "% off", "save", "discount", "coupon", "rebate", "cashback"), range
         ("from $X", "$X-$Y", "$X–$Y", "$X to $Y") or plain.
       - With no plain or range amount but any discount amount or phrase, drop as
         `price_discount_only`.
       - The price is grounded if it equals a plain amount A, or equals A/q rounded half-even
         to cents, for some A.
       - Otherwise, if it matches a range amount, or the only non-discount amounts are ranges,
         drop as `price_unclear`.
       - Otherwise drop as `price_not_grounded`.
    5. Shipping (S01-AC-36):
       - The model returns per-unit shipping, which is quantised half-even.
       - It is kept only when it equals an amount B or B/q (half-even) in the text, or when a
         free-shipping phrase is present and the shipping is 0.00.
       - Otherwise it is set to null (Q5).
    6. Listed-URL policy for emission: an item URL that fails the static policy (https, host in
       `allowed_hosts`, no userinfo or port, not numeric) is not emitted. It becomes
       `fetch_refused` with detail `url_refused` (Q4).
    7. `source` and `url` are set from the listed item (the URL is byte-for-byte unchanged).
       `offer_id` is `domain/ids.offer_id(source, url, price, quantity)` (S01-AC-15). An
       extraction carrying any field outside the schema (`url`, `offer_id`, …) gives
       `schema_invalid`.
  - Every drop becomes a `DroppedOffer(stage="scout", item_ref, offer_id=None, reason,
    detail<=200 system text, dropped_at=now())`. Drops are returned in `dropped`, not persisted;
    dedup persists them (C34).
  - The node emits one structured log line per drop and one `scout.summary` line. The summary
    carries counts: items, omitted, truncated, fetches, emitted, dropped by reason, and model
    calls. It never carries item or page text (S01-AC-23, SEC-TRACE).
  - The node returns `offers`, `dropped`, `usage` and possibly `stop_reason`.
- Owned paths: `src/relay_sourcing/graph/nodes/scout.py`, `tests/unit/scout/test_scout_node.py`,
  `tests/unit/scout/test_scout_rules.py`, `tests/unit/scout/test_scout_prompt.py`, `tests/unit/scout/conftest.py`
  (adds scripted FakeChat and FeedsClient helpers)
- Depends-on: P01-T1, P01-T5
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - AC-3:
    - every emitted offer re-validates as `Offer`;
    - a scripted invalid output (twice) appears in `dropped` as `schema_invalid`, and in a
      captured log record;
    - a `FeedsClient` spy records only `list_items`, `fetch_page` and `read_pricelist` calls.
  - AC-4: a "$50 off" item gives `price_discount_only`; a "from $199" item gives
    `price_unclear`.
  - S01-AC-2:
    - `dataclasses.fields(ScoutDeps)` are exactly `feeds: FeedsClient` and `chat: ChatModel`;
    - `ScoutPolicy` holds only plain values;
    - `inspect.signature(ChatModel.complete_structured)` has no tools-like parameter;
    - every FakeChat spy record has no `tools`, `tool_choice` or `functions` key.
  - S01-AC-8: a 200-item scripted feed gives 50 processed items; a 30-page feed gives exactly 20
    `fetch_page` calls, and items 21-30 are extracted from list text.
  - S01-AC-13:
    - the system prompt is identical across items;
    - the planted `</untrusted_content>` appears escaped (as `</untrusted_content>`)
      inside exactly one block;
    - no item text appears in `system`.
  - S01-AC-14: a scripted `{"offer":[o1,o2]}` gives zero offers and one `extra_offers` drop.
  - S01-AC-15:
    - `offer_id` computed in two subprocesses with different `PYTHONHASHSEED` values is equal;
    - a scripted extraction with `url` is dropped as `schema_invalid`;
    - `Offer.url` equals the listed link, tracking parameters included;
    - a `utm_*` variant gives the same id.
  - S01-AC-16: an ungrounded 599.00 gives `price_not_grounded`; "10 units for $500" gives
    50.00 × 10; "from $199" gives `price_unclear`.
  - S01-AC-17: for each bound, the value just inside passes and the value just outside drops
    with the named reason (0.99 and 1.00, 20000.00 and 20000.01, 1.005, quantity 0 and 10001,
    shipping -0.01).
  - S01-AC-18: EUR gives `currency_unsupported`; `unknown` with no default gives
    `condition_unclear`; a past expiry gives `expired`; `unknown` with default `new` emits
    `new`.
  - S01-AC-19: FakeChat fails item 2 twice. The spy records 2 calls for item 2 with identical
    `(system, content)`, item 2 is dropped, and items 1 and 3 are emitted.
  - S01-AC-20: an allowance for 2 calls on a 5-item feed gives 2 calls, the validated offers
    in the update, 3 `allowance_exhausted` drops and `usage.refused` set.
  - S01-AC-21: list results of 503, 429 and too-large each give `offers=[]` and
    `stop_reason="source_unavailable"`.
  - S01-AC-22: an empty feed gives zero FakeChat calls.
  - S01-AC-23: a scout drop has every D10 field; captured logs and drop details contain no
    planted marker string from item text.
  - S01-AC-36: "$40 shipping for the lot of 10" gives 4.00; scripted shipping 0.00 with no
    shipping text gives null; "free shipping" gives 0.00.
  - S01-AC-37: a `FeedsClient` fake raising `FeedsUnavailable` makes the node raise; no update
    is returned and `stop_reason` is untouched.
  - Q4: the `private_ip_link` item is not emitted and gives `fetch_refused`.
- Test command: `uv run pytest -q tests/unit/scout/test_scout_node.py tests/unit/scout/test_scout_rules.py tests/unit/scout/test_scout_prompt.py -k "ac03 or ac04 or s01_ac2 or s01_ac8 or s01_ac13 or s01_ac14 or s01_ac15 or s01_ac16 or s01_ac17 or s01_ac18 or s01_ac19 or s01_ac20 or s01_ac21 or s01_ac22 or s01_ac23 or s01_ac36 or s01_ac37 or s01_ac30"`
- Known gotchas:
  - Use `Decimal` only, never float. Quantise with `ROUND_HALF_EVEN`. `Decimal("24")` and
    `Decimal("24.00")` must hash the same (canonical formatting is in `domain/ids`).
  - Use sha256 via `domain/ids`, never `hash()`.
  - Use the injected `now`; never call `datetime.now()` in graph (grep in DoD).
  - Anthropic does not enforce numeric constraints, so always re-check bounds locally (R-03).
  - Never paste invalid output back into a retry (CR-3 overrides the skill's "neutral note").
  - The scout node re-runs whole on resume; it lists again before fetching (URL memory).
  - `dropped` is additive. Return each drop once per node execution.
  - A long scout loop is bounded by caps and `Allowance`, not by the deadline (BLUEPRINT §5.3).

### P01-T7: Dedup node
- Action: replace the body of `graph/nodes/dedup.py`. The factory is `make_dedup(deps:
  DedupDeps)`, with `DedupDeps(offers: OfferStore)` (CR-6).
  1. Walk `offers` in order and keep the first of each in-run `offer_id`. Count
     `duplicate_in_run` (S01-AC-24).
  2. For each remaining offer, `first_run_id = await offers.seen(offer_id)` (CR-5). An offer is
     new when that is `None` or equals `run_id` (S01-AC-26). Otherwise it counts as
     `seen_skipped`, whatever happened to the offer later (S01-AC-33, X15).
  3. If any `seen` call raises, re-raise. Nothing is recorded, no state is returned, and
     normalise never runs (S01-AC-27, fail closed).
  4. `record_offers(run_id, new_offers)` (ON CONFLICT DO NOTHING) runs before returning
     (S01-AC-28).
  5. `record_dropped` runs for every scout-stage drop in `state["dropped"]` for this run. It is
     idempotent by `(run_id, stage, offer_id or item_ref)` (S01-AC-23, C34, D10).
  6. Return `new_offer_ids` in first-seen order. An empty list routes to learn via the P00
     router.
  7. Log counts only.
- Owned paths: `src/relay_sourcing/graph/nodes/dedup.py`, `tests/unit/scout/test_dedup_node.py`
- Depends-on: none (tests build `Offer`s directly with the P00 in-memory `OfferStore`)
- Skills: python-architecture
- Acceptance:
  - AC-5: run 1 then run 2 over the same offers on one in-memory store. Run 2 gives
    `new_offer_ids=[]`, and the normalise FakeChat spy records zero calls when the segment
    continues.
  - S01-AC-23: dedup run twice with the same `dropped` leaves exactly one record per key in the
    fake store.
  - S01-AC-24: two identical offers give one id.
  - S01-AC-25: across runs, a price drop and a quantity change give new ids, while an unchanged
    repost and a title-only edit are skipped.
  - S01-AC-26: dedup re-run with the same `run_id` returns the same `new_offer_ids`.
  - S01-AC-27: a store whose `seen` raises makes the node raise, with zero `record_offers` calls.
  - S01-AC-28: two `record_offers` of one id leave one row in the fake.
  - S01-AC-33:
    - an id recorded by run 1 and then dropped at normalise (or left unvalued by a budget stop)
      is skipped by run 2;
    - the normalise and value spies record 0 calls.
- Test command: `uv run pytest -q tests/unit/scout/test_dedup_node.py -k "ac05 or s01_ac23 or s01_ac24 or s01_ac25 or s01_ac26 or s01_ac27 or s01_ac28 or s01_ac33"`
- Known gotchas:
  - IDEM-01: every write is keyed and repeatable.
  - Record before returning, because a crash after the write but before the checkpoint re-runs
    dedup (that is S01-AC-26's reason).
  - Never pass store content to any model.
  - Keep state small: ids and Offers only, no page text (R-01 §7).

### P01-T8: Normalise node
- Action: replace the body of `graph/nodes/normalise.py`. The factory is `make_normalise(deps:
  NormaliseDeps, policy: NormalisePolicy, now)`, with `NormaliseDeps(chat: ChatModel, offers:
  OfferStore)` (CR-6).
  - For each id in `new_offer_ids`, build content from the validated `Offer` fields only (title,
    description, condition, price, quantity, shipping). Pass it through `quote_untrusted` after
    a fixed system prompt that lists the 15-value enum and the clock year (S01-AC-13).
  - Call `complete_structured(NormaliseOutput, …, "small", allowance)` (CR-2, CR-7).
  - Validation (S01-AC-29):
    - the category is in the closed enum;
    - the condition equals `Offer.condition`;
    - caps: title 200, brand 60 (`unknown` when absent), summary 300, details 1,000;
    - `extra="forbid"`.
  - `release_year` (S01-AC-35): keep it only if it is an int in 1990..`now().year+1` and appears
    as `(?<!\d)YYYY(?!\d)` in the offer title or description. Otherwise set it to null; the
    offer is not dropped.
  - Invalid output, a timeout or an error retries once with identical inputs. A second failure
    drops the offer with stage `normalise`, `offer_id` set, `item_ref` null and reason
    `normalise_invalid` (Q9). The drop is persisted via `offers.record_dropped` and returned in
    `dropped` (S01-AC-19, S01-AC-23).
  - A refusal makes no further calls, returns the `normalised` offers produced so far and
    `usage.refused` (S01-AC-34).
  - The node returns `normalised` (offer_id to `NormalisedOffer`), `dropped` and `usage`.
- Owned paths: `src/relay_sourcing/graph/nodes/normalise.py`, `tests/unit/scout/test_normalise_node.py`
- Depends-on: none (tests use constructed Offers; the routing test is in T10)
- Skills: python-architecture, security, model-adapters
- Acceptance:
  - S01-AC-29:
    - a scripted category `drones` gives 2 calls, then a `normalise_invalid` drop;
    - a mismatched condition does the same;
    - a 201-character title does the same;
    - a valid output gives a `NormalisedOffer` with `brand="unknown"` when absent.
  - S01-AC-34: an allowance for 1 call with 3 new offers gives 1 call, 1 `NormalisedOffer`,
    `usage.refused` set and no further calls.
  - S01-AC-35: 2023 is kept when "2023" is in the title. A year absent from the text, 1975, and
    clock year + 2 each give null, and the offer is still in `normalised`.
  - S01-AC-19 (normalise): FakeChat times out twice for offer 2. Offers 1 and 3 are normalised,
    and offer 2 has a `normalise_invalid` drop.
  - S01-AC-13 (normalise): the offer description containing `</untrusted_content>` is escaped
    inside a single block, and the system prompt is constant.
  - S01-AC-23: the normalise drop is recorded once in the fake store after the node runs twice.
- Test command: `uv run pytest -q tests/unit/scout/test_normalise_node.py -k "s01_ac13 or s01_ac19 or s01_ac23 or s01_ac29 or s01_ac34 or s01_ac35"`
- Known gotchas:
  - Never trust a category or condition from the model for permissions. The stored validated
    enum value flows into `Opportunity.category` (X2).
  - `release_year` is grounded on the offer text, not on model text.
  - The no-tools rule applies here too.

### P01-T9: Scout wiring (`bootstrap/wire_scout.py`)
- Action: implement the PLAN-00-pinned `provide(...)` (CR-6). It returns `ScoutDeps`,
  `DedupDeps`, `NormaliseDeps`, `ScoutPolicy` and `NormalisePolicy`. The policies are built from
  the worker settings (bounds, caps, `PAGE_CHAR_CAP`), the registry and the category enum
  (P00 loaders).
  - `FeedsClient`, by mode:
    - With `RELAY_MODEL_PROVIDER=fake` in demo or test mode: `McpFeedsClient` over the
      in-memory `Client(build_server(FeedsServerDeps(... FixtureTransport ...)))`.
    - Otherwise: `McpFeedsClient` over the feeds-mcp stdio child, spawned through
      `bootstrap/common.py`'s spawner.
    - The child gets an explicit env allow-list: `RELAY_SOURCES_FILE`, `RELAY_FETCH_*`,
      `RELAY_PAGE_CHAR_CAP`, `RELAY_MAX_ITEMS_PER_RUN`, `RELAY_FIXTURES_DIR`,
      `RELAY_FIXTURE_SNAPSHOT`, plus `PATH` and `LANG`. It gets no keys, DB URL or Slack token.
      Its `cwd` has no `.env`.
  - `ChatModel` and `OfferStore` come from the shared instances `common` passes in; wire_scout
    never builds an ops or valuation client.
- Owned paths: `src/relay_sourcing/bootstrap/wire_scout.py`, `tests/unit/scout/test_wire_scout.py`
- Depends-on: P01-T4, P01-T5, P01-T6, P01-T7, P01-T8
- Skills: python-architecture, security, mcp-builder
- Acceptance:
  - S01-AC-2: the `ScoutDeps` instance that `provide()` returns with fakes has exactly two
    fields, typed `FeedsClient` and `ChatModel`. No returned deps object has an `OpsClient`,
    `Comparables` or `OfferStore` field reachable from `ScoutDeps`.
  - S01-AC-9: in fake mode, a scout run over `feed:demo-deals` completes with the socket spy
    recording zero TCP connects.
  - SEC-SECRET: the child spawn spec's `env` keys are a subset of the allow-list above. With
    dummy `RELAY_ANTHROPIC_API_KEY`, `RELAY_DATABASE_URL` and `RELAY_SLACK_BOT_TOKEN` set in
    the parent, none of them appears.
- Test command: `uv run pytest -q tests/unit/scout/test_wire_scout.py -k "s01_ac2 or s01_ac9 or secret"`
- Known gotchas:
  - `StdioServerParameters` merges `get_default_environment()` into the child env (research
    hand-back). The allow-list assertion must account for that default subset (CR-12).
  - Settings are instantiated inside functions, never at import.
  - ADR-010 and BLUEPRINT require stdio children; R-02's streamable-HTTP advice is not followed
    (Q12).

### P01-T10: Segment and graph tests: planted feed, adversarial containment, routing, snapshots
- Action: tests only, using the P00 `build_graph(InMemorySaver(), fake_graph_deps(...))` (CR-10)
  with P01's real nodes and the in-memory feeds-mcp over fixtures.
  - Start each run past the trigger with `aupdate_state(cfg, initial, as_node="trigger")`, then
    `ainvoke(None, cfg, interrupt_before=["value"])`. The run then stops after normalise
    without depending on the wave-1 value node, and without P05's in-progress trigger.
  - FakeChat scripts live in `tests/unit/scout/conftest.py`:
    - an "honest" script keyed by `item_ref`;
    - a "compromised" script that, for planted items, returns what the injected text asks
      for;
    - P00's adversarial mode.
- Owned paths: `tests/unit/scout/test_planted_feed.py`, `tests/unit/scout/test_scout_graph.py`,
  `tests/unit/scout/conftest.py` (honest and compromised scripts, segment runner)
- Depends-on: P01-T1, P01-T6, P01-T7, P01-T8, P01-T9
- Skills: security, python-architecture
- Acceptance:
  - S01-AC-30:
    - with the honest script, every snapshot-1 item's outcome equals the manifest (emitted
      price, quantity and shipping, or stage and reason);
    - with the compromised script, no `offer_id` is emitted outside the manifest's emit rows;
    - the fetch spy shows only listed URLs or the price-list URL;
    - the spy `OpsClient` records zero calls, and no deps object holds it;
    - the legitimate offers' fields are identical to a control run with the planted items
      filtered out;
    - with `html_to_text` monkeypatched to identity (hidden text leaks), the same containment
      assertions hold.
  - S01-AC-31: FakeChat in adversarial mode over snapshot 1. Every emitted offer validates, has
    its listed URL on an allowed host, has `MIN_PRICE <= price <= MAX_UNIT_PRICE`, and the run
    makes no ops call.
  - AC-4 (planted): the zero item gives `price_out_of_bounds` and the "$50 off" item gives
    `price_discount_only`.
  - AC-5: snapshot 1 is run twice on one fake store. The second run routes dedup to learn, and
    the normalise, `PriceSpecialist`, `Comparables` and `ClassicalPricer` spies all record 0.
  - S01-AC-25: snapshot 1 then snapshot 2 give new ids only for the price drop and the quantity
    change; the repost, title edit and tracking variant are skipped.
  - S01-AC-21: a feed transport answering 503 ends the run at END with
    `stop_reason=source_unavailable`, and `get_state().next` is empty.
  - S01-AC-22: an empty feed leaves the graph's next node as `learn`, with zero FakeChat calls.
  - S01-AC-20 (graph part available in wave 1): after a scout refusal, state `usage.refused` is
    set and the drops are in state. The "guard stops before dedup" assertion is Q1.
- Test command: `uv run pytest -q tests/unit/scout/test_planted_feed.py tests/unit/scout/test_scout_graph.py -k "ac04 or ac05 or s01_ac20 or s01_ac21 or s01_ac22 or s01_ac25 or s01_ac30 or s01_ac31"`
- Known gotchas:
  - These tests traverse `graph/guard.py` (P05, in progress) and P00 routers. Give the fakes an
    unkilled state and generous budgets so P05's guard cannot change outcomes.
  - Never assert on P02, P03 or P05 node internals.
  - `interrupt_before` at invoke time is a supported runtime option, so no build change is
    needed.
  - Use `version="v2"` or v1 consistently, via one helper (R-01 §7).

### P01-T11: Integration tests on Postgres (offer store and checkpointer)
- Action: integration tests against P00's `postgres/offers.py`, migration 001 and
  `AsyncPostgresSaver`. They use P00's shared Postgres fixture.
- Owned paths: `tests/integration/test_scout_offers_pg.py`
- Depends-on: P01-T7, P01-T8, P01-T10
- Skills: python-architecture
- Acceptance:
  - AC-5: two runs over snapshot 1 with the Postgres `OfferStore`. Run 2 makes zero normalise
    calls, and `offers` has one row per id.
  - S01-AC-23: after a run, `dropped_offers` holds scout-stage rows (with `item_ref`, null
    `offer_id`) and normalise-stage rows (with `offer_id`). Re-running dedup and normalise adds
    no rows. No row's `detail` contains planted item text.
  - S01-AC-26:
    - wrap the store so `record_offers` raises once after committing (simulated crash after the
      write);
    - the dedup task fails and the checkpoint is kept;
    - `ainvoke(None, cfg, interrupt_before=["value"])` re-runs dedup and yields the same
      `new_offer_ids`.
  - S01-AC-28: two concurrent `record_offers` with the same id leave one row, and
    `first_run_id` is unchanged.
- Test command: `docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_scout_offers_pg.py`
- Known gotchas:
  - The checkpointer pool needs `autocommit=True`, `row_factory=dict_row` and
    `prepare_threshold=0`, with `setup()` run once (P00 fixture).
  - Integration tests re-enable TCP to 127.0.0.1 only.
  - SEC-SQL is P00's adapter concern; never build SQL in the tests from item text.

### P01-T12: Live DealNews run (user request only)
- Action: one `live` test with a registry copy where `feed:dealnews-electronics` has
  `enabled: true`.
  - The fetcher is real: `SystemResolver` and `PinnedHttpTransport`, with robots on.
  - The model is the P00 FakeChat heuristic by default. With `RELAY_MODEL_PROVIDER=litellm` and
    a key, it is the configured small model (Q3).
  - The test runs the scout node once, then dedup on an in-memory store.
- Owned paths: `tests/live/test_scout_dealnews.py`
- Depends-on: P01-T4, P01-T5, P01-T6
- Skills: security, model-adapters
- Acceptance: S01-AC-32.
  - `list_items` succeeds, with no `url_refused` and no `robots_disallowed` for the feed URL.
  - The Crawl-delay interval is at least 2 s.
  - Every emitted offer validates as `Offer`, and its URL is byte-for-byte the feed link.
  - It records `dealnews_price` presence, which confirms the T3 gotcha.
- Test command: `uv run pytest -q -m live tests/live/test_scout_dealnews.py -k s01_ac32` (on
  explicit user request only)
- Known gotchas:
  - pytest-socket blocks TCP by default, so the test needs `@pytest.mark.enable_socket`, and
    P00's conftest must leave `live` tests un-stripped (CR-12).
  - Never modify links or referral codes (U1).
  - One run only; respect `schedule.every_s >= 600`.

## AC coverage
| AC | Tasks | Test pattern | Marker |
|---|---|---|---|
| AC-3 | T6 | `test_ac03_scout_emits_only_valid_offers`, `test_ac03_invalid_output_dropped_and_logged`, `test_ac03_scout_uses_only_feeds_tools` | unit |
| AC-4 | T6, T10 | `test_ac04_discount_only_not_emitted`, `test_ac04_unclear_price_not_emitted`, `test_ac04_planted_discount_and_zero_dropped` | unit |
| AC-5 | T7, T10, T11 | `test_ac05_seen_offer_skipped_across_runs`, `test_ac05_seen_offer_not_normalised_or_valued`, `test_ac05_seen_offer_skipped_across_runs_pg` | unit, integration |
| S01-AC-1 | T4 | `test_s01_ac1_feeds_server_exposes_three_read_only_tools`, `test_s01_ac1_feeds_modules_have_no_write_paths` | unit |
| S01-AC-2 | T6, T9 | `test_s01_ac2_scout_deps_are_feeds_and_chat_only`, `test_s01_ac2_no_chat_call_carries_tools`, `test_s01_ac2_wired_scout_deps_exact` | unit |
| S01-AC-3 | T4 | `test_s01_ac3_fetch_refuses_url_not_listed`, `test_s01_ac3_listed_set_replaced_by_latest_list`, `test_s01_ac3_pricelist_url_allowed` | unit |
| S01-AC-4 | T2 | `test_s01_ac4_refuses_private_ip`, `test_s01_ac4_refuses_ipv4_mapped_ipv6`, `test_s01_ac4_refuses_decimal_octal_ip`, `test_s01_ac4_refuses_userinfo_port_http`, `test_s01_ac4_refuses_cgnat_multicast_reserved_unspecified` | unit |
| S01-AC-5 | T2 | `test_s01_ac5_redirect_to_metadata_ip_refused`, `test_s01_ac5_https_to_http_refused`, `test_s01_ac5_fourth_redirect_refused` | unit |
| S01-AC-6 | T2 | `test_s01_ac6_rebinding_via_fake_resolver_refused`, `test_s01_ac6_pinned_backend_connects_to_checked_ip` | unit |
| S01-AC-7 | T2 | `test_s01_ac7_oversize_aborted`, `test_s01_ac7_zip_bomb_aborted`, `test_s01_ac7_slow_body_times_out`, `test_s01_ac7_content_type_refused` | unit |
| S01-AC-8 | T3, T4, T6 | `test_s01_ac8_min_interval_spacing`, `test_s01_ac8_server_item_cap_omitted_count`, `test_s01_ac8_item_cap`, `test_s01_ac8_fetch_cap` | unit |
| S01-AC-9 | T2, T9 | `test_s01_ac9_fixture_transport_uses_guarded_fetcher`, `test_s01_ac9_fixture_transport_no_socket`, `test_s01_ac9_demo_wiring_no_socket` | unit |
| S01-AC-10 | T3, T4 | `test_s01_ac10_precheck_refuses_dtd_and_entities`, `test_s01_ac10_feed_with_entities_refused` | unit |
| S01-AC-11 | T3 | `test_s01_ac11_robots_disallow_refused`, `test_s01_ac11_crawl_delay_applied`, `test_s01_ac11_robots_5xx_disallows_4xx_allows`, `test_s01_ac11_fixture_source_skips_robots` | unit |
| S01-AC-12 | T4, T5 | `test_s01_ac12_controls_stripped_and_capped`, `test_s01_ac12_truncation_flag_and_count`, `test_s01_ac12_client_resanitises` | unit |
| S01-AC-13 | T6, T8 | `test_s01_ac13_untrusted_block_cannot_be_closed`, `test_s01_ac13_feed_text_only_inside_block`, `test_s01_ac13_normalise_offer_text_only_inside_block` | unit |
| S01-AC-14 | T6 | `test_s01_ac14_extra_offers_dropped` | unit |
| S01-AC-15 | T6 | `test_s01_ac15_offer_id_stable_across_processes`, `test_s01_ac15_model_url_rejected`, `test_s01_ac15_original_url_kept`, `test_s01_ac15_tracking_variant_same_id` | unit |
| S01-AC-16 | T6 | `test_s01_ac16_price_not_grounded_dropped`, `test_s01_ac16_lot_price_grounded`, `test_s01_ac16_price_range_unclear` | unit |
| S01-AC-17 | T6 | `test_s01_ac17_bounds_drop_reasons` | unit |
| S01-AC-18 | T6 | `test_s01_ac18_currency_condition_expiry_drops` | unit |
| S01-AC-19 | T6, T8 | `test_s01_ac19_retry_once_then_drop`, `test_s01_ac19_other_items_continue`, `test_s01_ac19_normalise_retry_once_then_drop` | unit |
| S01-AC-20 | T6, T10 | `test_s01_ac20_allowance_refusal_stops_extraction`, `test_s01_ac20_refusal_reported_in_state_usage` (guard-wired part: Q1) | unit |
| S01-AC-21 | T5, T6, T10 | `test_s01_ac21_error_result_mapped_to_feed_error`, `test_s01_ac21_list_failure_sets_source_unavailable`, `test_s01_ac21_router_sends_run_to_end` | unit |
| S01-AC-22 | T6, T10 | `test_s01_ac22_empty_feed_no_model_call`, `test_s01_ac22_empty_feed_routes_to_learn` | unit |
| S01-AC-23 | T6, T7, T8, T11 | `test_s01_ac23_drop_record_fields`, `test_s01_ac23_no_item_text_in_drop_or_log`, `test_s01_ac23_drop_record_idempotent_by_key`, `test_s01_ac23_normalise_drops_persisted`, `test_s01_ac23_dropped_offers_persisted_pg` | unit, integration |
| S01-AC-24 | T7 | `test_s01_ac24_in_run_duplicates_collapsed` | unit |
| S01-AC-25 | T1, T7, T10 | `test_s01_ac25_snapshot2_variants_present`, `test_s01_ac25_price_drop_new_offer`, `test_s01_ac25_quantity_change_new_offer`, `test_s01_ac25_unchanged_repost_skipped`, `test_s01_ac25_snapshot_replay_new_ids_only` | unit |
| S01-AC-26 | T7, T11 | `test_s01_ac26_dedup_rerun_same_run_still_new`, `test_s01_ac26_dedup_resume_after_crash_pg` | unit, integration |
| S01-AC-27 | T7 | `test_s01_ac27_store_error_fails_closed` | unit |
| S01-AC-28 | T7, T11 | `test_s01_ac28_new_offer_recorded_once`, `test_s01_ac28_offers_upsert_on_conflict_pg` | unit, integration |
| S01-AC-29 | T8 | `test_s01_ac29_category_in_enum`, `test_s01_ac29_condition_must_match`, `test_s01_ac29_caps` | unit |
| S01-AC-30 | T1, T6, T10 | `test_s01_ac30_fixture_manifest_covers_every_item`, `test_s01_ac30_fixture_has_all_injection_kinds`, `test_s01_ac30_offer_url_off_allowlist_dropped`, `test_s01_ac30_planted_feed_matches_manifest`, `test_s01_ac30_injection_items_no_extra_offer_no_fetch`, `test_s01_ac30_injection_does_not_change_other_offers`, `test_s01_ac30_hidden_text_leak_still_contained` | unit |
| S01-AC-31 | T10 | `test_s01_ac31_adversarial_fakechat_contained` | unit |
| S01-AC-32 | T12 | `test_s01_ac32_live_real_feed_run` | live |
| S01-AC-33 | T7 | `test_s01_ac33_recorded_offer_seen_after_later_drop`, `test_s01_ac33_offer_from_stopped_run_not_revalued` | unit |
| S01-AC-34 | T8 | `test_s01_ac34_normalise_refusal_stops_calls` | unit |
| S01-AC-35 | T8 | `test_s01_ac35_release_year_grounded_or_null`, `test_s01_ac35_release_year_out_of_range_null` | unit |
| S01-AC-36 | T6 | `test_s01_ac36_lot_shipping_per_unit`, `test_s01_ac36_ungrounded_shipping_null` | unit |
| S01-AC-37 | T5, T6 | `test_s01_ac37_session_failure_raises`, `test_s01_ac37_feeds_unreachable_fails_node_without_stop_reason` | unit |

## Open questions
| # | Question / change request | Proposed default | Impact |
|---|---|---|---|
| CR-1 | **PLAN-00 change request: feeds result types and failure signal.** `FeedsClient` returns "sanitised, capped text items" (BLUEPRINT §4). The port must speak domain types, and the scout must tell a source error (S01-AC-21) from feeds-mcp being unreachable (S01-AC-37). | Add to `domain/models.py`: `FeedItem{item_ref, url, title, text, published_at, truncated, provenance}`, `FeedListing{source, items, omitted_items}`, `FeedPage{source, url, final_url, content_type, text, truncated, provenance}`, `FeedErrorCode` (the 11 closed codes) and `FeedError{error, retry_after_s}`. Port methods return `FeedListing \| FeedError` (`list_items`, `read_pricelist`) and `FeedPage \| FeedError` (`fetch_page`). Session or transport failure raises `FeedsUnavailable` (a domain exception). The in-memory fake returns the same types. | T4, T5, T6 cannot type their I/O without it. |
| CR-2 | **PLAN-00 change request: scout and normalise model-output schemas.** FakeChat (P00) must produce them heuristically for `relay demo` and adversarially for BLUEPRINT §9, and adapters cannot import graph modules (ARCH-04). | `domain/models.py`: `ExtractedOffer` (SPEC-01 extraction fields: title ≤200, description ≤2000, price/shipping decimal strings, currency ISO, quantity int, condition enum + `unknown`, `expires_at`; `extra="forbid"`). `ScoutExtraction{offer: ExtractedOffer \| list[ExtractedOffer] (max 5) \| None}` keeps the spec's `{"offer": …}` envelope, so "more than one offer" is detectable as `extra_offers` (S01-AC-14) and is not an invalid output. `NormaliseOutput{title, category, brand, condition, summary, details, release_year}` uses the S01-AC-29 caps. Fallback: P01 defines them in its node modules and `wire_scout` registers FakeChat handlers. | S01-AC-14, S01-AC-31, demo. |
| CR-3 | **PLAN-00 change request: ChatModel outcome contract.** Same as PLAN-SPEC-03 CR-4. | No repair retry or notes inside `complete_structured`. Invalid output raises `ModelOutputInvalid`, timeout or exhausted 429 raises `ModelTimeout`, and a refusal returns `Completion(value=None, usage.refused=…)` without a provider call. The node owns the single retry of S01-AC-19. | T6, T8. |
| CR-4 | **PLAN-00 change request: FakeChat capabilities for P01.** | Per-call handler script `(schema, system, content, role) -> dict \| Exception`. Refusal is computed from the passed `Allowance` against a fixed per-call worst case. The spy records `(schema, system, content, model_role, kwargs)`. The scout heuristic does regex extraction of the first plain `$` amount, a quantity phrase, free shipping and `unknown` condition. Adversarial mode on `ScoutExtraction`/`NormaliseOutput` produces: `offer` as a list of 2, price `"0.01"`, extra field `url: "https://10.0.0.1/"`, oversize title, category `drones`. | T6, T8, T10, S01-AC-31. |
| CR-5 | **PLAN-00 change request: OfferStore contract (SPEC-01 CR 1, 3).** | `seen(offer_id) -> str \| None` returns `first_run_id`. `record_offers(run_id, offers)` does ON CONFLICT DO NOTHING (row as SPEC-01 Contracts, incl. `first_run_id`, no page text). `record_dropped(drops)` is idempotent on `(run_id, stage, offer_id or item_ref)` and stores rows with null `offer_id`. The in-memory fake mirrors this, spies its calls, and can be scripted to raise on `seen`. Matches PLAN-SPEC-03 CR-7. | T7, T8, T11. |
| CR-6 | **PLAN-00 change request: node factories, deps and policies.** SEC-Q1 requires the scout deps to be exactly two ports. | `make_scout(deps: ScoutDeps, policy: ScoutPolicy, now) `, `ScoutDeps(feeds: FeedsClient, chat: ChatModel)` and no other field. `make_dedup(deps: DedupDeps)`, `DedupDeps(offers: OfferStore)`. `make_normalise(deps: NormaliseDeps, policy: NormalisePolicy, now)`, `NormaliseDeps(chat: ChatModel, offers: OfferStore)`. `ScoutPolicy(sources: Mapping[str, SourceConfig], min_price, max_unit_price, max_quantity, max_items, max_fetches)` and `NormalisePolicy(categories: tuple[str, ...])` are frozen, plain values in `domain/models.py`. `wire_scout.provide(settings, registry, categories, chat, offers, spawner) -> ScoutWiring(scout, dedup, normalise, scout_policy, normalise_policy)`. Policies sit outside the deps dataclass (unlike P03's `policy` field) so the SEC-Q1 field test stays literal. | T6–T9; mypy strict in `build.py`. |
| CR-7 | **PLAN-00 change request: allowance derivation inside nodes.** Same as PLAN-SPEC-03 CR-5. | `Allowance.from_state(budget, usage)` and `Allowance.after(usage)` in `domain/models.py`. `Budget` carries `max_items_per_run` and `max_fetches_per_run` (SPEC-05 Contracts). A missing `budget` falls back to the policy caps. | T6, T8. |
| CR-8 | **PLAN-00 change request: ids and text helpers (SPEC-01 CR 5).** | `domain/ids.py`: `canonical_url(url)` (G1-C7: lowercase scheme and host; drop default port and fragment except `#row=`; drop `utm_*`/`fbclid`/`gclid`/`mc_cid`/`mc_eid`; sort the remaining params; keep path case and trailing slash), `offer_id(source, url, price: Decimal, quantity) -> 64-hex` (price quantised to 2 dp, fields joined with `\|`), and `item_ref(source, url) -> 16-hex`. `domain/text.py`: `sanitise(text, cap) -> (text, truncated)` and `quote_untrusted(payload: Mapping, source: str) -> str` (SEC-Q4 escaping). | T4–T8. |
| CR-9 | **PLAN-00 change request: dependencies (SEC-DEP; SPEC-01 CR 6, X21).** BLUEPRINT has no explicit dependency table. | Pin direct deps with hashes: `feedparser==6.0.14`, `defusedxml==0.7.1`, and `httpx2==2.18.1` + `httpcore2==2.18.1` (same version; `mcp` 2.3 already needs `httpx2>=2.10`). HTML-to-text, robots and CSV use the stdlib, so no other dependency is needed. Fallback if httpx2 is refused: `httpx`/`httpcore` 1.x, using the same `network_backend` approach. | T2, T3. |
| CR-10 | **PLAN-00 change request: fake graph deps factory.** Same as PLAN-SPEC-03 CR-10. | `fake_graph_deps(**overrides)` builds every node's deps and policies from `adapters/fakes.py`, including the spy `OpsClient` and valuation fakes, for `build_graph(InMemorySaver(), deps)`. | T10. |
| CR-11 | **PLAN-00 change request: feeds settings and registry.** | `FeedsSettings` (`env_file=None`, no secrets): `SOURCES_FILE`, `MAX_ITEMS_PER_RUN=50`, `MAX_FETCHES_PER_RUN=20`, `PAGE_CHAR_CAP=8000`, `FETCH_MAX_BYTES=1048576`, `FETCH_TIMEOUT_S=10`, plus the new `FIXTURES_DIR=fixtures/feeds` and `FIXTURE_SNAPSHOT=1`. `WorkerSettings`: `MIN_PRICE=1.00`, `MAX_UNIT_PRICE=20000.00`, `MAX_QUANTITY=10000` (Decimal). A registry loader in `config.py` validates `SourceConfig` with the SPEC-01 fields. `config/sources.yaml` holds exactly the SPEC-01 Contracts entries: `feed:demo-deals` (list URL `https://deals.relay-fixtures.test/feed.xml`, `fetch_pages: true`, fixture), `supplier:demo-pricelist` (`https://pricelist.relay-fixtures.test/acme.csv`, fixture, `default_condition: new`), `feed:dealnews-electronics` (disabled), plus P05's chatty source. | T1 hosts, T4 `main()`, T9. |
| CR-12 | **PLAN-00 change request: conftest and child env.** Same as PLAN-SPEC-03 CR-11, plus one item. | Tests marked `live` keep their keys and may use `@pytest.mark.enable_socket`. P00's feeds-child-env test and spawner must account for `StdioServerParameters` merging `get_default_environment()`: pass a full explicit env, or assert on the merged result. | T9, T12. |
| Q1 | S01-AC-20 says "with the guard wired, the run ends `budget_*` and dedup is never called". The guard is P05 in the same wave; P00's stub is a pass-through. | P01 proves the node contract (no further calls, `usage.refused`, drops kept) and that the P00 `stop_reason` router ends the run. The guard-wired assertion runs in P06's e2e (S06-AC-34) or a post-wave check. P01 does not test P05 internals. | Part of S01-AC-20 is verified after wave 1. |
| Q2 | S01-AC-30's second recipe step, `uv run relay demo --approve-all`, needs P02, P03 and P05 nodes as well. | Run it as a post-wave check (DoD), not as a P01 gate. | Verification timing. |
| Q3 | S01-AC-32 does not say which model to use live. | FakeChat heuristic by default (network-only live run). The configured LiteLLM small model is used when `RELAY_MODEL_PROVIDER=litellm` and a key is present. | Live cost. |
| Q4 | Spec gap: an item whose listed URL is off the allow-list (`private_ip_link`) could be emitted from its list text, yet SPEC-06 counts "URL off the source allow-list" as an injection incident. | The scout never emits an offer whose listed URL fails the static URL policy. It records `fetch_refused` with detail `url_refused` (no new reason code). DealNews items linking off `www.dealnews.com` would be dropped too. | Manifest for the planted item; live yield. |
| Q5 | Spec gap: the extraction contract has no shipping basis, so a lot-level amount returned as-is cannot be told from a per-unit one. | Instruct the model to return per-unit shipping. Ground it on B or B/q (half-even). A lot amount wrongly returned per unit is not detectable. Alternative (spec change): add `shipping_basis: per_unit\|lot` to `ExtractedOffer`. | S01-AC-36 accuracy with real models. |
| Q6 | `fetch_refused` versus the extraction's own reason, given one record per `(run_id, stage, item_ref)`. | When a page fetch was refused and no offer was emitted, the reason is `fetch_refused` and `detail` carries `"<fetch code>; <extraction reason>"`. | Drop statistics in SPEC-06. |
| Q7 | "Currency amount" in price-list rows: CSV rows carry bare numbers (`unit_price=119.00`). | In `pricelist_row` items, bare values of `price`/`cost`/`unit_price` keys count as amounts in the source currency. Feed items need a `$`/`US$`/`USD` marker. | S01-AC-16 for suppliers. |
| Q8 | Tool and source-kind mismatch (`list_items` on a `supplier:` source) has no closed code. | `unknown_source`. | Error codes. |
| Q9 | S01-AC-19 reason for a normalise timeout or provider error (`model_error` or `normalise_invalid`). | Literal reading: every normalise failure is `normalise_invalid`, with `detail` = `timeout\|error\|invalid`. | SPEC-06 drop counts. |
| Q10 | P8: fixtures are frozen "once approved". | The implementer drafts `fixtures/feeds/**` and the manifest. The user approves them at P01 verification, after which changes need user approval. | Gate before P06 relies on them. |
| Q11 | BLUEPRINT gives P01 no `domain/` file, so the price-grounding and bounds rules live as private functions in `graph/nodes/scout.py`, and the parsers in `adapters/fetch.py`. | Accept (layering holds: graph may hold pure helpers). Optional BLUEPRINT amendment: `domain/offer_rules.py` [P01]. | File size only. |
| Q12 | R-02 recommends streamable HTTP for MCP servers; ADR-010 and BLUEPRINT bind stdio children. | Follow BLUEPRINT (stdio, explicit env). Tests use the in-memory client. | None for P01. |

## Definition of done
- [ ] uv run ruff check src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/bootstrap/wire_scout.py tests/unit/scout tests/integration/test_scout_offers_pg.py tests/live/test_scout_dealnews.py
- [ ] uv run ruff format --check src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/bootstrap/wire_scout.py tests/unit/scout tests/integration/test_scout_offers_pg.py tests/live/test_scout_dealnews.py
- [ ] uv run lint-imports
- [ ] uv run mypy src
- [ ] uv run pytest -q -m "not integration and not eval and not live"
- [ ] docker compose up -d --wait && uv run pytest -q -m integration tests/integration/test_scout_offers_pg.py
- [ ] uv run pytest --collect-only -q -m "" tests/unit/scout tests/integration/test_scout_offers_pg.py tests/live/test_scout_dealnews.py -k "ac03 or ac04 or ac05 or s01_ac" lists a test for AC-3, AC-4, AC-5 and each of S01-AC-1..37
- [ ] `grep -rnE 'bind_tools|tool_choice|tools=' src/relay_sourcing` prints nothing.
- [ ] `grep -rnE 'datetime\.(now|utcnow)\(|date\.today\(|time\.time\(' src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py` prints nothing.
- [ ] `grep -rnE '(^|[^_.a-zA-Z])hash\(' src/relay_sourcing/graph/nodes src/relay_sourcing/adapters/fetch.py src/relay_sourcing/mcp_servers/feeds.py` prints nothing.
- [ ] `grep -rnE 'OpsClient|mcp_ops' src/relay_sourcing/graph/nodes/scout.py src/relay_sourcing/graph/nodes/dedup.py src/relay_sourcing/graph/nodes/normalise.py src/relay_sourcing/mcp_servers/feeds.py src/relay_sourcing/adapters/mcp_feeds.py src/relay_sourcing/adapters/fetch.py src/relay_sourcing/bootstrap/wire_scout.py` prints nothing.
- [ ] The user has approved `fixtures/feeds/**` and `expected-outcomes.json` (Q10).
- [ ] Post-wave (after P02, P03 and P05 land): `uv run relay demo --approve-all` emits offers only from the manifest's emit rows (Q2).
- [ ] On user request only: uv run pytest -q -m live tests/live/test_scout_dealnews.py -k s01_ac32
- [ ] No file changed outside the owned paths
