---
name: mongodb-atlas-search
description: "MongoDB Atlas Search and Vector Search with pymongo async for the contact_search project. Use when writing or reviewing $search or $vectorSearch pipelines, Atlas Search index or vector index definitions (indexes/*.json), search index create/update/polling, the atlas-local Docker service (mongodb/mongodb-atlas-local, mongot), bulk upserts into contact_chunks, mongot lag / wait_until_searchable, or the P00 Atlas capability test."
---

# MongoDB Atlas Search + Vector Search (pymongo async, atlas-local)

Applies to `src/contact_search/adapters/mongo/**`, `indexes/*.json`, `docker-compose.yml`,
`bootstrap/indexes.py` and `tests/integration/**`. Binding sources: DESIGN §3.3/§3.4/§3.5,
BLUEPRINT D3, D5, D6, D14, A.3, A.6. pymongo is used directly (ADR-012); there is no
langchain-mongodb.

Anything tagged **[verify P00]** is not certain for the pinned atlas-local tag. The P00 capability
test (`tests/integration/test_atlas_capabilities.py`) must prove it before later phases depend
on it. If it fails, stop and revisit ADR-008.

---

## 1. Local Atlas (docker-compose)

```yaml
services:
  atlas:
    image: mongodb/mongodb-atlas-local:<PINNED_TAG>   # exact 8.x.y tag set in P00; never `latest`
    hostname: atlas
    ports:
      - "127.0.0.1:27017:27017"                      # loopback only; no auth in local dev
    volumes:
      - atlas-db:/data/db
      - atlas-config:/data/configdb
      - atlas-mongot:/data/mongot                    # [verify P00] mongot data path for the tag
    healthcheck:                                     # [verify P00] image may ship its own HEALTHCHECK
      test: ["CMD", "mongosh", "--quiet", "--eval", "db.adminCommand('ping').ok"]
      interval: 5s
      timeout: 5s
      retries: 30
      start_period: 20s
volumes:
  atlas-db:
  atlas-config:
  atlas-mongot:
```

- Start with `docker compose up -d --wait`. A `mongosh` ping only shows that **mongod** is up.
  mongot can come up a few seconds later, so index apply retries its first call (§3).
- The URI is `mongodb://localhost:27017/?directConnection=true` (`HCS_MONGODB_URI`). atlas-local
  is a single-node replica set that advertises its internal hostname. Without
  `directConnection=true`, server selection times out.
- Each provider has its own database (`hcs_fake`, `hcs_openai`, D14).

## 2. Client (AsyncMongoClient)

```python
from pymongo import AsyncMongoClient

client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(settings.mongodb_uri, tz_aware=True)
db = client[settings.db]
contacts, chunks = db["contacts"], db["contact_chunks"]

cursor = await chunks.aggregate(pipeline)      # aggregate is a coroutine -> AsyncCommandCursor
docs = await cursor.to_list()                   # or: async for d in cursor
await client.close()                            # close is async
```

- Only `adapters/mongo/client.py` creates the client, and only `bootstrap` wires it (ARCH-06).
- A client belongs to the event loop it was created on. In pytest-asyncio, give the client fixture
  the same `loop_scope` as the tests that use it, or create one client per test.
  [verify P00] Session-scoped loop sharing works with the pinned pytest-asyncio.
- `event_date` is stored as a BSON `datetime`, never as a string. Otherwise `$gte/$lte`
  filters silently match nothing.

## 3. Index definitions (`indexes/*.json`)

**`contacts_search`** (type `search`), on `contacts`:

```json
{
  "mappings": {
    "dynamic": false,
    "fields": {
      "first_name": { "type": "string" },
      "last_name":  { "type": "string" },
      "email":      { "type": "token", "normalizer": "lowercase" },
      "phone":      { "type": "token" },
      "tenant_id":  { "type": "token" },
      "agent_ids":  { "type": "token" },
      "zip":        { "type": "token" },
      "city":       { "type": "token", "normalizer": "lowercase" },
      "address": { "type": "document", "fields": { "location": { "type": "geo" } } }
    }
  }
}
```

- `dynamic: false` indexes only the listed fields. Any field you `equals`/`in` on must be listed
  as `token`. A `string` field does not support `equals`, and an unmapped field silently matches
  nothing.
- `address.location` is GeoJSON `{"type": "Point", "coordinates": [lng, lat]}`. Longitude comes
  first.
- `phone` is stored as E.164 and `email` normalised, both by `domain/normalize`, so lexical
  `equals` matches exactly (A.7).

**`contact_chunks_vec`** (type `vectorSearch`), on `contact_chunks`:

```json
{
  "fields": [
    { "type": "vector", "path": "embedding", "numDimensions": 512, "similarity": "cosine" },
    { "type": "filter", "path": "tenant_id" },
    { "type": "filter", "path": "agent_ids" },
    { "type": "filter", "path": "zip" },
    { "type": "filter", "path": "city" },
    { "type": "filter", "path": "neighbourhood" },
    { "type": "filter", "path": "geohash5" },
    { "type": "filter", "path": "geohash6" },
    { "type": "filter", "path": "property_type" },
    { "type": "filter", "path": "features" },
    { "type": "filter", "path": "intent" },
    { "type": "filter", "path": "event_date" }
  ]
}
```

- `adapters/mongo/indexes.py` sets `numDimensions` from `Settings.embed_dims` at apply time
  (`HCS_EMBED_DIMS`, default 512), so the file's value is a placeholder.
- `$vectorSearch.filter` may use only paths listed here, and it accepts no geo operators
  (ADR-2). Adding a filter field means changing this file and re-applying the index.

## 4. Apply indexes: idempotent, then wait until queryable

```python
from pymongo.errors import CollectionInvalid, OperationFailure
from pymongo.operations import SearchIndexModel

async def ensure_collection(db, name: str) -> None:
    try:
        await db.create_collection(name)        # [verify P00] creating an index on a missing collection may fail
    except CollectionInvalid:
        pass

async def apply_index(coll, name: str, kind: Literal["search", "vectorSearch"],
                      definition: dict[str, Any]) -> Literal["created", "updated", "unchanged"]:
    existing = await (await coll.list_search_indexes(name)).to_list()
    if not existing:
        await coll.create_search_index(SearchIndexModel(definition=definition, name=name, type=kind))
        return "created"
    if _same(definition, existing[0].get("latestDefinition", {})):
        return "unchanged"
    await coll.update_search_index(name, definition)
    return "updated"

async def wait_queryable(coll, name: str, *, timeout_s: float = 120, poll_s: float = 1.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        docs = await (await coll.list_search_indexes(name)).to_list()
        if docs and docs[0].get("status") == "FAILED":
            raise IndexBuildFailed(name, docs[0].get("message"))
        if docs and docs[0].get("queryable") is True and docs[0].get("status") == "READY":
            return
        await asyncio.sleep(poll_s)
    raise TimeoutError(f"search index {name!r} not queryable after {timeout_s}s")
```

- `_same` checks whether `desired` is a subset of `latestDefinition`. The server adds defaults
  (analyzers and similar), so an equality check would trigger an update on every run. Compare
  vector `fields` as lists sorted by `path`. [verify P00] the exact shape of `latestDefinition`.
- After `update_search_index`, the old definition stays queryable while the new one builds.
  Wait for `status == "READY"`, not only `queryable`. [verify P00] status values and transitions.
- Retry the first `list_search_indexes` / `create_search_index` with backoff for up to about
  30 s, because mongot may not be up yet.
- **Dimension guard (D14):** before ingesting, read the vector field's `numDimensions` from
  `latestDefinition`. If it differs from `Settings.embed_dims`, refuse with a clear error. Never
  silently re-create the index: changing dimensions means a new database or a dual-field
  migration (DESIGN §7.5).
- `hcs indexes apply --wait` calls `apply_index` on both indexes, then `wait_queryable` on both.
  `hcs indexes wait` calls only `wait_queryable` plus `wait_until_searchable` (§8).

## 5. `$search` patterns (lexical, on `contacts`)

All operators are Atlas Search operators. **The security filter goes inside
`compound.filter`.** Never use an MQL `$match` after `$search` for tenant or agent scope:
it runs after mongot has scored the documents and after `$limit`, so it drops results, and it
splits the security logic in two (P2, AC-3).

```python
def security_clauses(scope: SecurityScope) -> list[dict[str, Any]]:     # scope is required (SEC-P2)
    return [
        {"equals": {"path": "tenant_id", "value": scope.tenant_id}},
        {"in": {"path": "agent_ids", "value": list(scope.visible_agent_ids)}},
    ]

def lexical_pipeline(scope, *, name_fragment: str | None, center: tuple[float, float] | None,
                     extra_filters: list[dict], limit: int) -> list[dict] | None:
    should: list[dict] = []
    if name_fragment:
        should.append({"text": {"path": ["first_name", "last_name"], "query": name_fragment,
                                "fuzzy": {"maxEdits": 2}}})
    if center:
        lng, lat = center[1], center[0]
        should.append({"geoWithin": {"path": "address.location",
                                     "circle": {"center": {"type": "Point", "coordinates": [lng, lat]},
                                                "radius": 2000}}})        # metres
    if not should:
        return None                                  # skip the lexical retriever (A.6.6)
    return [
        {"$search": {"index": "contacts_search", "compound": {
            "should": should, "minimumShouldMatch": 1,
            "filter": [*security_clauses(scope), *extra_filters]}}},
        {"$limit": limit},
        {"$project": {"contact_id": 1, "first_name": 1, "last_name": 1,
                      "score": {"$meta": "searchScore"}}},
    ]
```

- The flag-off / name / email / phone baseline (A.7, D9) uses the same builder. Its `should`
  clauses are fuzzy `text` on names plus `{"equals": {"path": "email", "value": norm_email}}` and
  `{"equals": {"path": "phone", "value": e164}}`.
- Parsed filters on the lexical side are only `equals` on `zip`/`city`, built from validated
  `ParsedQuery` fields, never from raw LLM dicts (SEC-P3).
- User text goes only into operator **values** (`query`, `value`), never into keys or paths.
  Values come from validated domain types, so `$`-prefixed operator injection is impossible.
- `$search` must be the first pipeline stage. A wrong index name returns **zero documents and no
  error**, so assert on hits in smoke tests.
- If `scope.visible_agent_ids` is empty, return no results without querying (fail closed). Never
  send an empty `in` list. [verify P00] how atlas-local treats `in: []`.

## 6. `$vectorSearch` patterns (semantic, on `contact_chunks`)

```python
def vector_pipeline(scope, *, query_vector: list[float], filters: list[dict],
                    num_candidates: int = 200, limit: int = 50) -> list[dict]:
    return [
        {"$vectorSearch": {
            "index": "contact_chunks_vec", "path": "embedding", "queryVector": query_vector,
            "numCandidates": num_candidates, "limit": limit,
            "filter": {"$and": [
                {"tenant_id": {"$eq": scope.tenant_id}},
                {"agent_ids": {"$in": list(scope.visible_agent_ids)}},
                *filters,                     # e.g. geohash6 $in, features $in, event_date range
            ]}}},
        {"$project": {"_id": 0, "chunk_id": 1, "doc_id": 1, "contact_ids": 1, "links": 1,
                      "text": 1, "source": 1, "event_date": 1,
                      "score": {"$meta": "vectorSearchScore"}}},
    ]

# filters built from a validated ParsedQuery + relaxation step:
{"geohash6": {"$in": cells9}}                                 # cell + 8 neighbours
{"features": {"$in": ["pool"]}}                               # array field: any element matches
{"event_date": {"$gte": dt_from, "$lte": dt_to}}              # datetimes, tz-aware
{"property_type": {"$eq": "house"}}
```

- The allowed filter operators are `$eq $ne $gt $gte $lt $lte $in $nin $and $or $not`, and only
  on paths declared as `filter` in the index. There are no geo operators and no `$regex`.
- `$vectorSearch` must be the first stage. `numCandidates` must be at least `limit` and at most
  10000. `queryVector` length must equal `numDimensions`.
- Group chunks into contacts in Python (D5), not with `$unwind/$group`. That keeps unlinked
  chunks as possible new leads and drops a contact whose only links are below
  `LINK_CONFIDENCE_MIN`.
- Semantic contact IDs are then re-hydrated with `contacts.find({"contact_id": {"$in": ids},
  "tenant_id": t, "agent_ids": {"$in": agents}})`, an MQL scope filter (D6). Explain re-fetches
  chunks with `find({"chunk_id": {"$in": ids}, **scope_mql})` and checks that each chunk links
  to the contact.
- For deterministic integration assertions on small data, `"exact": true` (ENN, no
  `numCandidates`) removes HNSW approximation. [verify P00] support in the pinned tag.

### Geohash-cell location filtering (AC-5, ADR-2)

1. Server-side: `gazetteer.geocode(location_text)` returns `lat, lng` plus precision, or `None`.
2. For a point match, use `cells9 = [g6, *domain.geohash.neighbours(g6)]` with
   `g6 = encode(lat, lng, 6)` and filter `{"geohash6": {"$in": cells9}}`. Use the same lat/lng
   for the lexical `geoWithin`.
3. For a coarse match (zip or city only), filter `{"zip": {"$eq": z}}` or
   `{"city": {"$eq": c}}` instead.
4. Relaxation order (B4): drop the timeframe, then widen to
   `{"geohash5": {"$in": [g5, *neighbours(g5)]}}`, then drop features. Report each step in
   `relaxations[]`.
5. If geocoding fails, discard `location_text` (§3.5) and add no location filter.

## 7. Writes: bulk upsert by `chunk_id`, delete shrunk ordinals (A10, AC-10)

```python
from pymongo import DeleteMany, ReplaceOne
from pymongo.errors import BulkWriteError

await chunks.create_index("chunk_id", unique=True)               # once, in index apply / seed
await chunks.create_index([("doc_id", 1), ("ordinal", 1)])

ops = [ReplaceOne({"chunk_id": c["chunk_id"]}, c, upsert=True) for c in new_chunks]
ops.append(DeleteMany({"doc_id": doc_id, "ordinal": {"$gte": len(new_chunks)}}))
try:
    res = await chunks.bulk_write(ops, ordered=False)
except BulkWriteError as e:
    for err in e.details["writeErrors"]:          # err["index"] maps back to ops[i] -> doc_id -> DLQ (AC-12)
        ...
```

- Every chunk stores `ordinal`, and `chunk_id = f"{doc_id}:{ordinal}"`. The replacement doc
  contains no `_id`, so the existing `_id` is kept.
- Commit hashes and the watermark to `ingest_state` **only after** the bulk write succeeds for a
  document (P4).

## 8. mongot eventual consistency: `wait_until_searchable`

mongot reads writes through change streams. Right after `bulk_write`, `$search` and
`$vectorSearch` can miss new docs or still return deleted ones for a short time (sub-second to
seconds). This is the main source of flaky integration tests. The helper lives in
`adapters/mongo/client.py` (P00), so `tests/conftest.py` fixtures and `hcs indexes wait` (P03) share it.

```python
async def wait_until_searchable(coll, *, kind: Literal["search", "vectorSearch"], index: str,
                                tenant_id: str, expected: int, dims: int | None = None,
                                timeout_s: float = 30, poll_s: float = 0.25) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if kind == "search":
            pipe = [{"$searchMeta": {"index": index, "count": {"type": "total"},
                                     "equals": {"path": "tenant_id", "value": tenant_id}}}]
            got = ((await (await coll.aggregate(pipe)).to_list()) or [{}])[0].get("count", {}).get("total", 0)
        else:  # count via a probe vector; valid while expected <= 10000
            probe = [1.0] + [0.0] * (dims - 1)
            pipe = [{"$vectorSearch": {"index": index, "path": "embedding", "queryVector": probe,
                                       "numCandidates": min(10000, max(expected, 1)),
                                       "limit": min(10000, max(expected, 1)),
                                       "filter": {"tenant_id": {"$eq": tenant_id}}}},
                    {"$count": "n"}]
            got = ((await (await coll.aggregate(pipe)).to_list()) or [{"n": 0}])[0]["n"]
        if got == expected:
            return
        await asyncio.sleep(poll_s)
    raise TimeoutError(f"{index}: expected {expected} searchable docs for {tenant_id}")
```

- Integration fixtures call this after every seed or ingest, per tenant. Never use
  `asyncio.sleep(N)` as a fix.
- For more than 10000 chunks, probe by content instead: query with the embeddings of the last
  few written chunks and require their `chunk_id` in the top results.
- [verify P00] `count.total` is exact (not `lowerBound`) for small sets on atlas-local.

## 9. P00 capability-test checklist (BLUEPRINT A.6)

Each item is an integration test against the pinned atlas-local, using a throwaway database.

1. `docker compose up -d --wait` comes up healthy, and the URI with `directConnection=true`
   connects.
2. `create_search_index(SearchIndexModel(..., type="vectorSearch"))` with filter fields succeeds,
   and polling `list_search_indexes(name)` reaches `queryable is True` within the timeout. Repeat
   for `type="search"`.
3. `apply_index` is idempotent: the second run reports `unchanged`, and a changed definition
   reports `updated` and becomes READY.
4. `$vectorSearch.filter` with `$and` + `$in` on an array field (`agent_ids`, `features`) + an
   `event_date` `$gte/$lte` range returns exactly the expected chunk IDs.
5. `$search` with `equals`/`in` on token fields inside `compound.filter` excludes another
   tenant's and another agent's docs. `geoWithin` circle matches a point in range and excludes
   one out of range. Fuzzy `text` with `maxEdits: 2` matches a two-edit misspelling.
6. `minimumShouldMatch: 1` with a non-empty `should` excludes filter-only matches. The empty
   `should` case is skipped by the builder (unit test).
7. `vectorSearchScore` and `searchScore` are present and numeric.
8. `wait_until_searchable` converges after insert, after replace and after delete.
9. The dimension guard raises when the index has `numDimensions != HCS_EMBED_DIMS`.
10. Record the resolved tag, the timings and any [verify P00] outcomes in ADR-008 and in the
    `foundation` section of `docs/INSIGHTS.md`.

## 10. Common errors

| Symptom | Cause | Fix |
|---|---|---|
| `ServerSelectionTimeoutError` naming an internal host | missing `directConnection=true` | use the A.3 default URI |
| `Unrecognized pipeline stage name: '$vectorSearch'` / `$search` | connected to plain mongod, not atlas-local | check the image and port |
| `$search` returns `[]`, no error | wrong index name, field unmapped (`dynamic: false`), `equals` on a `string` field | map the field as `token`; assert hits in smoke tests |
| `$vectorSearch` error naming a path that is not indexed as filter | filter on an undeclared path | add a `filter` field to `contact_chunks_vec.json`, re-apply |
| vector dimension mismatch error | `HCS_EMBED_DIMS` ≠ index `numDimensions`, or wrong DB for the provider | D14 guard; `HCS_DB` per provider |
| date filter matches nothing | `event_date` stored as a string | store `datetime` |
| geo matches the wrong place | `[lat, lng]` order | GeoJSON is `[lng, lat]` |
| `numCandidates` error | `numCandidates < limit` or > 10000 | clamp in the builder |
| index stuck `PENDING` / `BUILDING` | mongot not started, or a definition error | check `status`/`message`; the poll timeout raises with them |
| flaky integration tests | mongot lag | `wait_until_searchable`, never a fixed sleep |
| `create_search_index` fails on a fresh DB | collection missing / mongot not ready | `ensure_collection` + retry with backoff |
| "attached to a different loop" | async client reused across event loops | match the fixture `loop_scope` |
