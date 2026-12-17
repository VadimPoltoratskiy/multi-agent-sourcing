# R-05: Data, ML and tracing stack research

Date: 2026-12-17. Scope: DESIGN.md 3.2, 3.4, 6, ADR-5, ADR-7. Versions are from PyPI on the research date.
Items marked UNVERIFIED were not confirmed from an official source or a local run. Items marked
"verified locally" were run in a scratch venv (xgboost 3.4.1, scikit-learn 1.10.0, scipy 1.18.1, numpy 2.x, Python 3.12).

## 0. Version table (PyPI, 2026-12-17)

| Package | Version | requires-python |
|---|---|---|
| pgvector (Python client) | 0.5.1 | >=3.10 |
| pgvector (Postgres extension) | 1.0.0 (released 2026-12-08; 1.0.1 unreleased) | n/a |
| psycopg | 3.3.10 | >=3.10 |
| psycopg-pool | 3.3.4 | >=3.10 |
| xgboost | 3.4.1 | >=3.12 |
| scipy | 1.18.1 | >=3.12 |
| scikit-learn | 1.10.0 | >=3.12 |
| numpy | 2.5.5 | >=3.12 |
| opentelemetry-sdk / exporter-otlp | 1.46.2 | >=3.10 |
| langsmith | 0.18.0 | >=3.11 |
| langgraph | 1.3.4 | >=3.11 |
| langgraph-checkpoint-postgres | 3.3.0 | >=3.11 |
| alembic | 1.20.1 | >=3.10 |

Consequence: xgboost, scipy, scikit-learn and numpy all need Python >= 3.12, so pin the project to 3.12+.

## 1. pgvector

### Version and image
- Extension 1.0.0 is current (CHANGELOG dated 2026-12-08, nine days old). Docker Hub shows tags `pg15`..`pg19`, each with
  `1.0.0-pgNN` and `-trixie` / `-bookworm` variants. `pg17` and `pg18` default to Trixie.
- Choice: `pgvector/pgvector:pg17` is the conservative pick (mature, widest ecosystem support). `pg18` also works. Pin the full tag
  (`1.0.0-pg17`) in docker-compose so builds are reproducible. Postgres major-version support in
  langgraph-checkpoint-postgres is UNVERIFIED for 18/19; it only needs plain SQL tables, so 17 or 18 should both work.
- 1.0 behaviour changes (README "Upgrading"): iterative index scans are ON by default for HNSW (previously needed
  `SET hnsw.iterative_scan = strict_order`); IVFFlat default probes is `sqrt(lists)`. Queries that put a distance threshold in the
  WHERE clause can regress; write them as a MATERIALIZED CTE with the distance filter outside it. Escape hatch:
  `ALTER DATABASE x SET hnsw.iterative_scan = off`.
- Types and limits: `vector` is indexable up to 2,000 dims, `halfvec` up to 4,000. OpenAI `text-embedding-3-small` (1536) fits;
  `-3-large` (3072) does not fit a `vector` index, so use the `dimensions` parameter (e.g. 1024) or store `halfvec(3072)`.

### One image for LangGraph checkpoints and pgvector: yes
`pgvector/pgvector` is the official Postgres image plus the extension. `AsyncPostgresSaver.setup()` creates plain tables
(`checkpoint_migrations`, `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`; confirmed in `base.py`) and needs no
extension. Use one database, one image. `CREATE EXTENSION IF NOT EXISTS vector;` goes in migration 0001.
Keep app tables and checkpoint tables in the same database but let LangGraph own its tables (run its `setup()`, do not put
them in your migrations).

### HNSW vs IVFFlat
| | HNSW | IVFFlat |
|---|---|---|
| Recall/speed | better | lower |
| Build | slower, more memory | faster |
| Needs data first | no (can build on empty table) | yes (lists from row count) |
| Defaults | m=16, ef_construction=64, hnsw.ef_search=40 | lists = rows/1000 up to 1M; probes sqrt(lists) in 1.0 |

For 100k to 1M rows pick HNSW: you can create it at migration time on an empty table and inserts keep it current as sold
history grows. Raise `hnsw.ef_search` (e.g. 100) per session if recall matters more than latency.

### Cosine and filtered search
Operator `<=>` is cosine distance, ops class `vector_cosine_ops`, similarity = `1 - distance`. Note: NULL vectors and zero vectors
(for cosine) are not indexed.

```sql
-- 0001_init.sql (excerpt)
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE sold_items (
  sold_id     bigserial PRIMARY KEY,
  category    text        NOT NULL,
  sold_price  numeric(12,2) NOT NULL,
  sold_at     timestamptz NOT NULL,
  title       text        NOT NULL,
  embedding   vector(1024) NOT NULL
);
CREATE INDEX sold_items_emb_hnsw ON sold_items USING hnsw (embedding vector_cosine_ops);
CREATE INDEX sold_items_cat_idx  ON sold_items (category, sold_at);
```
```sql
-- top-5 comparables in category, only items sold before a cutoff (prevents leakage in backtests)
SELECT sold_id, title, sold_price, 1 - (embedding <=> $1) AS sim
FROM sold_items
WHERE category = $2 AND sold_at < $3
ORDER BY embedding <=> $1
LIMIT 5;
```
Filtering guidance from the README: with an HNSW index, WHERE is applied after the index scan, which can return fewer rows than
LIMIT; iterative scans (default in 1.0) keep scanning until enough rows pass, bounded by `hnsw.max_scan_tuples` (20,000) and
`work_mem * hnsw.scan_mem_multiplier`. If a filter matches few rows, a B-tree on the filter column lets the planner choose an exact scan;
a few distinct filter values can use partial indexes; many distinct values should use partitioning. For this project (tens of categories,
a time cutoff) start with the plain index above, assert in a test that top-5 returns 5 rows for a thin category, and move to
`PARTITION BY LIST (category)` only if recall or latency measures bad.

### Python (psycopg 3 async + pool)
`register_vector_async` must run on every new connection. The pgvector-python README shows `configure=` only for the sync pool
and `await register_vector_async(conn)` for async connections; combining them via the async pool's `configure` callback
(which psycopg docs describe as receiving each new connection and which may be a coroutine) is the natural fit but the exact
combination is not shown on either page (UNVERIFIED; test it).

```python
from psycopg_pool import AsyncConnectionPool
from psycopg.rows import dict_row
from pgvector.psycopg import register_vector_async
import numpy as np

async def _configure(conn):
    await register_vector_async(conn)   # needs CREATE EXTENSION already applied

pool = AsyncConnectionPool(
    conninfo=DSN, min_size=2, max_size=10, open=False, configure=_configure,
    kwargs={"row_factory": dict_row},
)
await pool.open()           # in FastAPI/worker lifespan; await pool.close() at shutdown

async with pool.connection() as conn:
    rows = await (await conn.execute(SQL, (np.asarray(vec, dtype=np.float32), category, cutoff))).fetchall()
```
Caveat: `register_vector_async` fails if the extension does not exist yet, so run migrations on a plain connection before opening the pool.

### Verdict: pgvector vs a separate vector DB
Use pgvector. At 100k to 1M items x 1024 to 1536 dims the HNSW index is a few GB at most (fits in RAM on a small instance),
queries are single-digit to tens of ms, and it gives what ADR-5 needs: one store, transactional writes, SQL filters (category, time cutoff),
joins to price history and run records, one backup. The README's own scaling advice (halfvec, binary quantization, partitioning) covers
growth well past 1M. A separate vector DB adds a second consistency boundary and ops burden with no benefit at this size.
Revisit above roughly 10M vectors or if filtered recall cannot be tuned.

## 2. Postgres access and migrations

### psycopg 3 async pool
- `psycopg_pool.AsyncConnectionPool`; constructor-opening is deprecated, so pass `open=False` and `await pool.open()` at startup, `await pool.close()` at shutdown
  (FastAPI lifespan pattern is in the docs). `min_size`/`max_size` give a dynamic pool; `configure` runs on each new connection; `kwargs` goes to the connection.
- LangGraph's saver wants its own connection settings: `autocommit=True` and `row_factory=dict_row` (confirmed in `aio.py`; `from_conn_string` uses
  `autocommit=True, prepare_threshold=0, row_factory=dict_row`). If you pass a pool to `AsyncPostgresSaver(pool)`, build that pool with
  `kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}` (the `prepare_threshold=0` in the pool case is my inference from `from_conn_string`; UNVERIFIED).
  Simplest: two pools, one for the app (transactions, explicit commit) and one for the checkpointer (autocommit). Pipeline mode is rejected with a pool (aio.py).

### Idempotent upsert (AC-5, AC-11)
```python
INSERT_OFFER = """
INSERT INTO offers (offer_id, source, payload, first_seen_at)
VALUES (%(offer_id)s, %(source)s, %(payload)s, now())
ON CONFLICT (offer_id) DO NOTHING
RETURNING offer_id
"""
async with pool.connection() as conn, conn.transaction():
    cur = await conn.execute(INSERT_OFFER, {"offer_id": oid, "source": src, "payload": Jsonb(doc)})
    is_new = (await cur.fetchone()) is not None   # None => duplicate, skip downstream work
```
`RETURNING` yields no row on conflict, so row presence is the "new" signal and is race-safe under concurrent sources (the unique index decides).
Same shape for approval cards and draft POs: `UNIQUE (offer_id)` on `draft_pos`, `UNIQUE (offer_id, decision_id)` on approvals.
Use `ON CONFLICT ... DO UPDATE ... RETURNING` only when you need the existing row back. Use `psycopg.types.json.Jsonb` for JSONB.

### Migrations: plain SQL runner vs Alembic
| | Plain SQL files + ~40-line runner | Alembic |
|---|---|---|
| Fit | raw SQL schema, pgvector DDL, no ORM | built for SQLAlchemy metadata/autogenerate |
| Deps | none beyond psycopg | alembic + sqlalchemy + a sync driver config (env.py) |
| Async | trivial with psycopg | needs the async-engine recipe in env.py |
| Autogenerate | no | useless here (no SQLAlchemy models; pgvector/HNSW indexes need manual ops) |
| Downgrades | write explicitly or skip (forward-only) | supported |

Recommendation: plain SQL migrations. The project uses hand-written SQL via psycopg, has one database, and one developer; Alembic's main value
(autogenerate, ORM metadata) is absent. Runner design: `migrations/0001_init.sql`, `0002_*.sql` ...; table `schema_migrations(version text PRIMARY KEY, checksum text, applied_at)`;
take `pg_advisory_lock` so two workers do not race; apply each file in one transaction; refuse to run if a recorded checksum differs.
```python
async def migrate(conn, dir: Path):
    await conn.execute("SELECT pg_advisory_lock(727001)")
    try:
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz DEFAULT now())")
        done = {r[0]: r[1] for r in await (await conn.execute("SELECT version, checksum FROM schema_migrations")).fetchall()}
        for f in sorted(dir.glob("*.sql")):
            sha = hashlib.sha256(f.read_bytes()).hexdigest()
            if f.stem in done:
                assert done[f.stem] == sha, f"{f.name} was edited after apply"; continue
            async with conn.transaction():
                await conn.execute(f.read_text())          # multi-statement OK without params
                await conn.execute("INSERT INTO schema_migrations(version, checksum) VALUES (%s,%s)", (f.stem, sha))
    finally:
        await conn.execute("SELECT pg_advisory_unlock(727001)")
```
`CREATE INDEX CONCURRENTLY` cannot run in a transaction; avoid it in the runner (fine at this size).

## 3. XGBoost (3.4.1, Python >= 3.12)

- Model: `XGBRegressor(tree_method="hist", enable_categorical=True, ...)`. The sklearn interface supports `hist` and `approx` for categoricals.
  Pass a pandas DataFrame with the embedding as separate float columns (`e0..e1023`) plus `category`, `brand`, `condition` as `pd.Categorical`; age as numeric.
  Auto-recoding by category name (3.1+) accepts string or 8 to 64-bit integer categories, and input types must be strictly consistent between train and predict.
- Embedding width: 1024 float columns per row is fine for `hist`. If training is slow, PCA to 64 to 128 dims (fit PCA inside the training fold and save it with the model; UNVERIFIED accuracy tradeoff, measure it).
- Target: `y = np.log1p(price)`; predict `np.expm1(pred)`. Log target makes errors relative, but expm1 of a mean-log prediction is a median-ish estimate, which suits MAE. Evaluate MAE on the original price scale.
- Unseen categories (verified locally on 3.4.1): predicting a category absent in training RAISES `XGBoostError: Found a category not in the training set`. The docs recommend an explicit "unknown" level. Fix: map brand/category values not in the saved vocabulary to `"__unknown__"` and include that level in training (e.g. by rare-value bucketing on training data).
- Persistence: UBJSON is the default format since 2.1.0; extension selects the format (`.ubj` binary, `.json` text); `save_model` is the stable cross-version format, pickle/joblib is NOT (docs say not secure and not stable). Verified locally: `.ubj` round-trips with categorical columns and gives bit-identical predictions; the category vocabulary is stored in the model. Still store the training metadata (feature list, category vocabularies, xgboost version, training data hash) in a sidecar JSON or a Postgres row. Never load model files from untrusted sources.
- Determinism (verified locally): same `random_state`, same data, same `n_jobs` gave identical predictions; `n_jobs=1` vs `n_jobs=4` also matched exactly on a small CPU `hist` run (500 rows). That is not a guarantee on larger data or GPU (UNVERIFIED; docs I could reach did not state it). For tests set `random_state=7, n_jobs=1, subsample/colsample` as needed, and assert prediction equality after save/load. Use `early_stopping_rounds` in the constructor with an `eval_set` from a validation slice that is disjoint from the stacker slice (see 4).
```python
reg = xgb.XGBRegressor(n_estimators=600, learning_rate=0.05, max_depth=6, subsample=0.8, colsample_bytree=0.5,
                       tree_method="hist", enable_categorical=True, random_state=7, n_jobs=1,
                       early_stopping_rounds=30)
reg.fit(X_tr, np.log1p(y_tr), eval_set=[(X_va, np.log1p(y_va))], verbose=False)
reg.save_model("models/xgb_v7.ubj")
```
I could not read the XGBRegressor parameter reference page (the fetch was truncated), so parameter names above come from my knowledge of the 2.x/3.x sklearn API plus the runs above (UNVERIFIED for any parameter not exercised locally: all parameters in the snippet except `early_stopping_rounds` ran).

## 4. Stacker

### nnls vs LinearRegression(positive=True)
- `scipy.optimize.nnls(A, b, *, maxiter=None)` returns `(x, rnorm)`; Lawson-Hanson active set; no intercept handling, so add a ones column if you want one. The column is then also constrained to >= 0.
- `LinearRegression(positive=True)` wraps `scipy.optimize.nnls` (dense arrays only). Its intercept is NOT constrained: verified locally, with target shifted by -300 the coefficients were identical and `intercept_` went to -313.6, whereas nnls with a ones column clamped the intercept to 0 and returned different (worse) weights. (sklearn centres X and y, fits nnls, then computes the intercept.)
- Which to use: the three estimates are all in price units, so the intercept is a bias correction and a negative intercept is legitimate; the unconstrained intercept is better. But an intercept per category with few samples is noisy. Recommendation: fit `LinearRegression(positive=True, fit_intercept=False)` on log-prices or prices (weights only, simple to explain, "blend shifts as each model improves", ADR-4), and normalise weights to sum to 1 (a convex blend, so the blend stays inside the range of the three estimates). Compare that against `fit_intercept=True` in the eval and keep the intercept only if it improves held-out MAE with CI. Verified locally: raw nnls weights on biased inputs summed to 0.945, so normalising changes results; make the choice explicit and test it.
- Fit in log space or price space? Stacking in log space matches XGBoost's target; price space matches MAE. Decide by held-out MAE, default to price space (UNVERIFIED which is better on your data).

### Per-category fit with fallback
```python
MIN_N = 50          # tune; at least ~10-15 samples per weight is a common rule of thumb (UNVERIFIED as a source-backed rule)
def fit_stacker(df):                      # df: category, p_spec, p_rag, p_xgb, y
    cols = ["p_spec", "p_rag", "p_xgb"]
    def fit(d):
        m = LinearRegression(positive=True, fit_intercept=False).fit(d[cols].values, d["y"].values)
        w = m.coef_; s = w.sum()
        return (w / s if s > 0 else np.full(3, 1/3)).tolist()
    glob = fit(df)
    per_cat = {c: (fit(d) if len(d) >= MIN_N else glob) for c, d in df.groupby("category")}
    return {"global": glob, "per_category": per_cat,
            "n_by_category": df.category.value_counts().to_dict()}
```
Optionally shrink per-category weights toward global: `w = a*w_cat + (1-a)*w_glob` with `a = n/(n+k)`.
Fit only on data none of the three models trained on (the "validation slice of sold history" in 3.2). The RAG estimator must exclude the item itself (and later-sold items) from its comparables when producing stacker training rows, otherwise it leaks the answer.

### Versioning
Table `stacker_versions(version serial PK, fitted_at, train_window, n_rows, weights jsonb, metrics jsonb, xgb_model_version text, is_active bool)`;
`stacker_version` is written into every valuation row and run trace. Monthly refit inserts a new row and flips `is_active` in a transaction (rollback = flip back, matching section 7). Include a content hash of the weights JSON so identical refits are detectable. Keep missing-estimate handling (a model times out) explicit: renormalise the remaining weights and record `degraded=true`; do not silently zero-fill.

## 5. Evaluation

### MAE with 95% bootstrap CI per category
Use `scipy.stats.bootstrap` (BCa default) on per-item absolute errors; verified locally: 200 errors, mean 24.6, CI (22.4, 27.0).
```python
from scipy.stats import bootstrap
def mae_ci(abs_err: np.ndarray, seed=0):
    r = bootstrap((abs_err,), np.mean, confidence_level=0.95, method="BCa", n_resamples=9999, random_state=seed)
    return abs_err.mean(), r.confidence_interval.low, r.confidence_interval.high
```
For stacker-vs-single-model comparisons use a paired bootstrap on the per-item difference `|e_stack| - |e_xgb|` (CI excluding 0 means a real difference); `bootstrap(..., paired=True)` or bootstrap the difference vector directly. Report n per category, and for n < ~30 show the interval but flag it (BCa can be unstable on tiny n or degenerate samples; fall back to `method="percentile"`; UNVERIFIED threshold). Split by time (train on older sales, test on newer), not randomly, to match deployment. Seed all resampling.

### Calibration of spread
Spread = e.g. `max - min` of the three estimates, or std divided by the blend (relative spread). Check:
1. Spearman rho between spread and absolute error (rank-based, robust to price scale); use relative error vs relative spread to remove the price-scale effect.
2. Error by spread decile: `pd.qcut(spread, 10, duplicates="drop")` then mean abs error per bin; expect monotone increase. Verified locally with synthetic data (rho 0.87; decile means 6.5 rising to 54.0).
3. Optional: empirical coverage of an interval `blend +- k*spread` (e.g. fraction of items whose true price falls inside), which maps directly onto the AC-8 threshold: choose the threshold so that items above it have error above the target.
```python
rho, p = spearmanr(spread, abs_err)
bins = pd.qcut(spread, 10, labels=False, duplicates="drop")
by_bin = pd.DataFrame({"bin": bins, "err": abs_err}).groupby("bin").err.agg(["mean", "count"])
```
Acceptance suggestion for tests: rho above a documented floor and decile 10 mean error greater than decile 1 mean error, both asserted on a fixed seeded synthetic dataset (hermetic) and reported on real data in the eval run.

## 6. Tracing

### OpenTelemetry Python (1.46.2)
Packages: `opentelemetry-sdk` (includes `ConsoleSpanExporter` and `InMemorySpanExporter`), `opentelemetry-exporter-otlp-proto-http` or `-grpc` (the `opentelemetry-exporter-otlp` meta-package pulls both).
- Console exporter: local dev and demos. In-memory exporter: hermetic tests (assert span names and attributes).
- OTLP: staging, production, and LangSmith ingestion. Prefer HTTP/protobuf (simplest, works through proxies, what LangSmith documents).
```python
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from opentelemetry.sdk.resources import Resource

def init_tracing(kind: str = "console"):
    provider = TracerProvider(resource=Resource.create({"service.name": "sourcing-agents"}))
    if kind == "otlp":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        exp = OTLPSpanExporter()          # endpoint/headers from OTEL_EXPORTER_OTLP_* env vars
    else:
        exp = ConsoleSpanExporter()
    provider.add_span_processor(BatchSpanProcessor(exp))
    trace.set_tracer_provider(provider)
```
Call `provider.shutdown()` / `force_flush()` at process exit or spans in the batch queue are lost.

### Per-node latency, tokens, cost
Wrap every graph node in one decorator that opens a span `node.<name>`; latency is the span duration. Record the trace-level run id, offer_id (not PII), `stacker_version`, and budget remaining as attributes.
```python
tracer = trace.get_tracer("sourcing")
def traced(node):
    async def wrapper(state, *a, **k):
        with tracer.start_as_current_span(f"node.{node.__name__}") as span:
            span.set_attribute("run.id", state["run_id"])
            out = await node(state, *a, **k)
            u = out.get("usage")   # your own accounting object
            if u:
                span.set_attribute("gen_ai.operation.name", "chat")
                span.set_attribute("gen_ai.request.model", u.model)
                span.set_attribute("gen_ai.usage.input_tokens", u.input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", u.output_tokens)
                span.set_attribute("sourcing.cost_usd", u.cost_usd)   # custom, see below
            return out
    return wrapper
```
- `gen_ai.usage.input_tokens` / `gen_ai.usage.output_tokens` are the current names; LangSmith's OTel docs also accept the deprecated `prompt_tokens` / `completion_tokens` and map `gen_ai.usage.*` to usage metadata. The GenAI conventions have moved to a separate repository (`open-telemetry/semantic-conventions-genai`); I could not read the attribute definitions or stability status from there (UNVERIFIED; treat the gen_ai.* names as still evolving and centralise them in one constants module).
- Cost: no standard cost attribute is documented in LangSmith's OTel page or found in the semconv pages I could read (UNVERIFIED for the semconv repo). Use a custom namespaced attribute (`sourcing.cost_usd`) computed from a price table in your own code (LiteLLM's cost helper is an option when routing through LiteLLM; UNVERIFIED API). Also persist per-node usage rows in Postgres (`run_node_usage`), because budgets (AC-13) must be enforced from durable data, not from the trace backend.
- Spans cannot carry large payloads cheaply; log prompts as attributes only behind a flag (privacy, and untrusted page text per section 2.5).

### LangSmith with LangGraph
- Env vars: `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY=...`; `LANGSMITH_ENDPOINT` only for non-US regions (e.g. `https://eu.api.smith.langchain.com`). The current docs page also lists `LANGSMITH_AGENT_ID` / `LANGSMITH_AGENT_ENVIRONMENT` (agents must be registered in LangSmith first) and `LANGSMITH_WORKSPACE_ID` for multi-workspace keys. That page did not mention `LANGSMITH_PROJECT`; the OTel page calls the `Langsmith-Project` header "legacy" and says sending it together with the agent headers returns HTTP 400. So the project/agent addressing model has changed recently: verify against your account before relying on either (UNVERIFIED which one a fresh account requires).
- LangGraph runs are traced automatically once those env vars are set (no code change); no `LANGCHAIN_*` variables needed.
- OTel ingestion: base URL `${LANGSMITH_ENDPOINT}/otel` (e.g. `https://api.smith.langchain.com/otel`), do not append `/v1/traces` to the base variable; header `x-api-key`; install `langsmith[otel]`; `LANGSMITH_OTEL_ENABLED=true` makes the LangSmith SDK emit via OTel; `LANGSMITH_OTEL_ONLY=true` sends only to the OTel endpoint (SDK >= 0.4.1). With langsmith >= 0.14.9 the SDK derives the agent headers from LangSmith vars when `OTEL_EXPORTER_OTLP_HEADERS` is unset.
```bash
export OTEL_EXPORTER_OTLP_ENDPOINT="https://api.smith.langchain.com/otel"
export OTEL_EXPORTER_OTLP_HEADERS="x-api-key=$LANGSMITH_API_KEY"
```
- Design implication: two independent paths. (a) Own OTel spans (node-level, cost, budget) to console/OTLP, always on, hermetic in tests. (b) LangSmith SDK tracing of LangGraph/LangChain calls behind `LANGSMITH_TRACING`, off by default and off in tests. Sending both to LangSmith may duplicate traces; use one or the other for a given environment (UNVERIFIED how LangSmith de-duplicates). A flag `TRACE_BACKEND=console|otlp|langsmith|none` keeps this clean.

## 7. Gotchas

1. Python floor: xgboost 3.4 / scipy / sklearn / numpy need >= 3.12.
2. pgvector 1.0 turned on HNSW iterative scans by default; distance-threshold WHERE queries may regress (use the MATERIALIZED CTE pattern) and filtered queries may scan more tuples. Also the release is 9 days old; pin and test, 1.0.1 is already queued.
3. `vector` index limit 2,000 dims: `text-embedding-3-large` at full size does not fit; reduce dimensions or use `halfvec`. Embedding dimension and model name must be stored per row (or per table version); mixing models in one index silently breaks similarity.
4. `register_vector_async` requires the extension to exist before the first connection; run migrations on a separate connection before opening the pool. Cosine on zero vectors is not indexed and gives NaN; reject empty descriptions.
5. LangGraph checkpointer needs `autocommit=True` + `dict_row`; a pool shared with app code that uses explicit transactions will break one or the other. Use separate pools. Checkpoint tables grow forever: schedule pruning (LangGraph docs suggest a cron deleting old checkpoints) and keep `thread_id` under 255 characters.
6. Leakage: stacker training rows must come from estimators that never saw that item (XGBoost out-of-fold or held-out; RAG excluding the item and any later sales). Time-based splits, and a `sold_at < cutoff` filter in the comparables query for backtests.
7. XGBoost raises on unseen categories (verified); bucket rare/unknown into `__unknown__` at train time. Save category vocabularies with the model version. Never pickle/joblib models for storage.
8. NNLS: weights need not sum to 1 (verified 0.945); decide on normalisation and intercept, and handle all-zero solutions (fall back to equal weights). sklearn's `positive=True` intercept is unconstrained, nnls-with-ones-column is constrained, so the two are not interchangeable.
9. Small categories: per-category bootstrap CIs and weights are noisy; fallback to global weights below `MIN_N` and always report n.
10. Bootstrap needs a fixed seed for reproducible reports; BCa can fail on constant samples.
11. OTel: `BatchSpanProcessor` drops spans if not flushed at exit; GenAI semconv attribute names are in flux and have moved repos; cost has no standard attribute.
12. LangSmith agent/project addressing and the `LANGSMITH_*` variables have changed; mixed headers return 400. Tracing must stay off in tests (TEST hermeticity) and must never include secrets or raw untrusted page text by default.
13. psycopg: constructor-opened async pools are deprecated; pass `open=False` and open in lifespan. Multi-statement SQL files only work without bound parameters.
14. Idempotency: `ON CONFLICT DO NOTHING RETURNING` returns zero rows on conflict, so code must treat `None` as "duplicate", not an error; the unique constraint, not an application check, must guarantee it.

## 8. Recommendations for this project

1. Postgres: `pgvector/pgvector:1.0.0-pg17` (or `pg18`) in docker-compose, single database for app tables, `sold_items` vectors and LangGraph checkpoints. No separate vector DB.
2. Embeddings: 1024 dims (or 1536 with `text-embedding-3-small`); HNSW `vector_cosine_ops`; B-tree on `(category, sold_at)`; comparables query filters category and `sold_at < cutoff`; test thin-category recall.
3. Access: psycopg 3 + `AsyncConnectionPool(open=False, configure=register_vector_async)` for the app; a second autocommit/dict_row pool for `AsyncPostgresSaver`. Plain SQL migrations with a small checksum+advisory-lock runner; no Alembic.
4. Idempotency: `UNIQUE (offer_id)` plus `INSERT ... ON CONFLICT (offer_id) DO NOTHING RETURNING offer_id` for offers, approval cards and draft POs.
5. XGBoost 3.4.1: `XGBRegressor(tree_method="hist", enable_categorical=True, random_state, n_jobs=1 in tests)`, log1p target, `__unknown__` category bucket, `.ubj` files with a metadata row (model version, feature list, vocabularies, xgboost version).
6. Stacker: `LinearRegression(positive=True, fit_intercept=False)` per category on a held-out slice, weights normalised to sum 1, global fallback under `MIN_N`, optional shrinkage; versioned in `stacker_versions` and stamped on every valuation; compare against an intercept variant in eval.
7. Eval: time-split; `scipy.stats.bootstrap` BCa 95% CI per category; paired bootstrap for stacker vs single models; Spearman and decile table for spread; assert shape of calibration on a seeded synthetic set in the hermetic suite.
8. Tracing: own OTel spans per node with `gen_ai.usage.input_tokens/output_tokens`, `gen_ai.request.model` and custom `sourcing.cost_usd`; console and in-memory exporters by default, OTLP via env vars; LangSmith (`LANGSMITH_TRACING=true`) behind a flag, never on in tests; per-node usage persisted in Postgres for budget enforcement.
9. Pin Python 3.12+; pin pgvector image tag; record library versions in model metadata.

## Sources

- https://github.com/pgvector/pgvector (README, 1.0.0 upgrade notes, filtering, limits)
- https://raw.githubusercontent.com/pgvector/pgvector/master/README.md
- https://raw.githubusercontent.com/pgvector/pgvector/master/CHANGELOG.md
- https://hub.docker.com/r/pgvector/pgvector/tags
- https://github.com/pgvector/pgvector-python
- https://www.psycopg.org/psycopg3/docs/advanced/pool.html
- https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py
- https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py
- https://docs.langchain.com/oss/python/langgraph/persistence
- https://xgboost.readthedocs.io/en/stable/tutorials/saving_model.html
- https://xgboost.readthedocs.io/en/stable/tutorials/categorical.html
- https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.nnls.html
- https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html
- https://opentelemetry.io/docs/languages/python/exporters/
- https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-spans/ (moved notice only)
- https://github.com/open-telemetry/semantic-conventions-genai (landing page only; attributes not read)
- https://docs.langchain.com/langsmith/trace-with-langgraph
- https://docs.langchain.com/langsmith/trace-with-opentelemetry
- https://pypi.org/pypi/<package>/json for each package in the version table
- Local verification scripts: run in a scratch venv (nnls vs LinearRegression intercepts, XGBoost determinism, `.ubj` round trip, unseen category error, bootstrap, Spearman, decile table).
