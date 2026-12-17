# R-01 LangGraph (Python) API, late 2026

Date: 2026-12-17. Method: PyPI metadata, a shallow clone of `langchain-ai/langgraph` `main` (commit dated 2026-12-17, libs read directly), docs.langchain.com pages, and **local experiments** (langgraph 1.3.4 in a scratch venv, InMemorySaver). Anything not confirmed by source or by running is marked UNVERIFIED. No Postgres instance was started, so Postgres behaviour is verified by source reading only.

## 1. Versions and Python support

| Package | Version | Released | requires-python |
|---|---|---|---|
| `langgraph` | 1.3.4 | 2026-12-16 | >=3.11 |
| `langgraph-checkpoint-postgres` | 3.3.0 | 2026-12-10 | >=3.11 |
| `langgraph-checkpoint` (base, serde) | 4.4.1 | 2026-12-16 | >=3.11 (3.10 dropped in 4.4.0) |
| `langgraph-prebuilt` | 1.1.3 | n/a | >=3.11 |

- `langgraph-checkpoint-postgres` 3.3.0 requires `langgraph-checkpoint>=4.3.0,<5`, `psycopg>=3.2`, `psycopg-pool>=3.2`. Recent PyPI history: 3.0.5 (2026-03), 3.1.0 (2026-05), 3.2.0 (2026-10), 3.3.0 (2026-12).
- Use psycopg 3 (`psycopg[binary,pool]`), not asyncpg or psycopg2.
- Pin: `langgraph>=1.3.4,<2`, `langgraph-checkpoint-postgres>=3.3,<4`. The releases page shows no breaking changes in the last ten releases, only deprecations (section 7).

## 2. StateGraph, reducers, Send, conditional edges

State may be a TypedDict (recommended for checkpoint size and strictness), a dataclass or a pydantic model. A pydantic input is validated only on input to the graph, not on node outputs (docs, UNVERIFIED for 1.3.4; `tests/test_pydantic.py` exists). For this project use TypedDict plus pydantic models for the nested `Offer`, `Valuation` and so on.

```python
import operator
from typing import Annotated, TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.types import Send

def merge_dict(a: dict, b: dict) -> dict:           # custom reducer for valuations / decisions
    return {**a, **b}

class SourcingState(TypedDict):
    run_id: str
    sources: list[str]
    offers: Annotated[list[Offer], operator.add]            # parallel branches append
    valuations: Annotated[dict[str, Valuation], merge_dict]
    decisions: Annotated[dict[str, Decision], merge_dict]
    budget: Budget                                          # last-write-wins: only ONE node may write it per superstep

class ScoutIn(TypedDict):                                   # Send payload = private input schema of the target node
    run_id: str
    source: str

def fan_out_sources(state: SourcingState) -> list[Send]:    # deterministic router
    return [Send("scout", {"run_id": state["run_id"], "source": s}) for s in state["sources"]]

b = StateGraph(SourcingState)
b.add_node("scout", scout)                                  # def scout(inp: ScoutIn) -> dict
b.add_node("dedupe", dedupe)
b.add_conditional_edges(START, fan_out_sources, ["scout"])  # 3rd arg lists possible targets (drawing + validation)
b.add_edge("scout", "dedupe")                               # waits for all Send branches of that superstep
b.add_conditional_edges("dedupe", route_after_dedupe, {"new": "normalise", "skip": END})
graph = b.compile(checkpointer=saver)
```

- Verified by experiment: a `Send` fan-out followed by a join node, then a second `Send` fan-out (per offer) works. Branch outputs merge through reducers.
- A node that gets two writes to a key without a reducer in one superstep raises `InvalidUpdateError`. Every key written by fanned-out branches needs a reducer.
- Routers are plain functions of state returning a node name, a list of names or `Send` objects, so they are deterministic and unit-testable. Keep LLM calls out of routers.
- `Send` accepts a per-task `timeout` (`Send("node", arg, timeout=...)`, `types.py`). Per-node options in `add_node`: `retry_policy`, `timeout`, `defer`, `destinations`, `error_handler`, `cache_policy`.
- `Command(update=..., goto=...)` returned from a node combines a state update with routing. Declare `destinations=(...)` (or a `Command[Literal[...]]` return annotation) so drawing works.

## 3. interrupt() and Command(resume=...)

Source of truth: `langgraph/types.py::interrupt`, `tests/test_strict_resume.py`, `tests/test_interrupt_state.py`, and local experiment.

**Semantics**
- `interrupt(value)` raises `GraphInterrupt` the first time. The payload (must be serializable) is surfaced to the caller and the checkpoint is saved. A checkpointer and `thread_id` are mandatory.
- On `Command(resume=x)` the node **restarts from its first line**. `interrupt()` then returns `x` instead of raising.
- Optional `interrupt(value, response_schema=PydanticModel)` validates the resume value (a `Decision` model fits here). An invalid value raises `pydantic.ValidationError` and nothing is saved, so the interrupt can be answered again.
- Never wrap `interrupt()` in a bare `except Exception`.

**Implications for side effects (measured)**
In my experiment a node incremented a counter before `interrupt()`. Two parallel approval branches ran it 2 times initially. After answering only branch A, the counter rose by 2 more, because **every still-pending sibling also re-executes** and interrupts again. After answering B it rose by 1 (total 5). So, per approval node:
1. Do nothing non-idempotent before `interrupt()`. This includes the Slack card post. Posting the card is the key hazard in DESIGN 3.3: it must be idempotent keyed by `offer_id` (ops-mcp upsert, `chat.postMessage` guarded by a stored `card_ts`), or it must live in its own preceding node whose result is checkpointed.
2. Put `create_draft_po` after the interrupt. It stays idempotent by `offer_id` (AC-5, AC-11), because a crash between the PO and the checkpoint write re-runs the node.
3. No LLM calls before the interrupt in the same node, or they are paid again on every resume.
4. Prefer one `interrupt()` per node. Multiple interrupts in a node match resume values strictly by call order, so never skip or reorder them conditionally.

**Parallel interrupts and resuming one by id**
- Each pending `Interrupt` has a stable `.id` (32-char xxh3 hex). `graph.invoke(...)` with `version="v2"` returns a `GraphOutput` whose `.interrupts` holds them. Without `version="v2"` they are under `result["__interrupt__"]`. `graph.get_state(cfg).interrupts` (and `.tasks`, `.next`) lists pending interrupts at any time, which suits a Slack callback that has only `thread_id` and `offer_id`.
- Resume one: `graph.invoke(Command(resume={interrupt_id: decision}), cfg)`. Verified: only that branch completes, the other stays pending, and the next invoke returns the remaining interrupt.
- A resume map may contain several ids at once. A bare (non-map) resume value with several pending interrupts is ambiguous. Strict mode (`UnknownInterruptError`, reasons `not_pending`, `empty_map`, `ambiguous`) exists via the private config key `__pregel_strict_resume` (`CONFIG_KEY_STRICT_RESUME`). It is not a public flag, so treat as UNVERIFIED for stability. Without strict mode the non-strict path raises `RuntimeError("multiple pending interrupts")` in the tested case. **Always resume with an id map.**
- Mapping `offer_id` to interrupt id: put `offer_id` in the interrupt payload (`interrupt({"offer_id": ..., "card": ...})`), look it up through `get_state().interrupts`, and resume by `.id`. Ids are per interrupt call, so a late duplicate callback for an already-answered interrupt gets a not-pending result, not the next question.
- Serialize concurrent callbacks per `thread_id` (advisory lock or a queue). Two simultaneous `invoke` calls on one thread are not safe (UNVERIFIED in docs; general Pregel behaviour).

**Interrupts in `Send` branches**
Verified by experiment: `Send("approve", {...})` branches that call `interrupt()` each produce their own `Interrupt` with their own id. `snap.next` showed `('approve','approve')`. Completed branches' outputs are kept while others wait, and the run finishes once all are answered.

**Timeout of a human wait**: `interrupt()` waits indefinitely. "Reject / expire" (DESIGN 3.1) needs an external sweeper that resumes with `Decision(expired)`. A node timeout does not apply while paused.

## 4. Postgres checkpointer

```python
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

pool = AsyncConnectionPool(
    DB_URI, min_size=2, max_size=10, open=False,
    kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
)
await pool.open()
saver = AsyncPostgresSaver(pool)
await saver.setup()          # idempotent, applies MIGRATIONS; run once at deploy, not per request
graph = builder.compile(checkpointer=saver)
```

- `AsyncPostgresSaver.from_conn_string(uri)` opens a single connection with `autocommit=True, prepare_threshold=0, row_factory=dict_row` (source `aio.py`). For a pool you must pass the same kwargs yourself.
  - `autocommit=True`: otherwise `setup()` tables may not commit. Docs also require it for normal writes.
  - `row_factory=dict_row`: the saver reads columns by name. Default `tuple_row` raises `TypeError`.
  - `prepare_threshold=0`: disables server-side prepared statements, required behind PgBouncer in transaction mode. The README does not mention it. This comes from the source defaults.
- A pipeline (`from_conn_string(..., pipeline=True)`) is allowed only with a single connection, never with a pool (`ValueError`).
- Tables created by `setup()`: `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`.
- `thread_id`: str, keep < 255 chars. Use `f"{source}:{run_id}"`. `checkpoint_ns` is `""` for the root graph and is set automatically for subgraphs. Do not set it by hand.
- **Crash resume**: re-invoke with the same `thread_id` and input `None`: `await graph.ainvoke(None, {"configurable": {"thread_id": tid}})`. It continues from the last checkpoint. Verified in an InMemorySaver experiment: with parallel nodes a and b, where b raised, a's result was kept as a **pending write**, so on `invoke(None)` a did not re-run (a ran 1x, b 2x, c 1x). `get_state().tasks` showed `a` ok and `b` with an error. This is per-task granularity: completed sibling tasks in the failed superstep are not repeated. A task that was in flight when the process died is re-run from its start, so nodes must be idempotent or cheap.
- Finding runs to resume: query `checkpoints` for threads whose latest state has `next` non-empty and no interrupt (a sweeper job), or keep your own `runs` table with a status. UNVERIFIED: no official "list unfinished threads" API. `alist(config)` lists checkpoints per thread only.
- **Durability** (`types.Durability = Literal["sync","async","exit"]`, passed per call: `graph.ainvoke(..., durability="sync")`):
  - `"async"` is the default: checkpoint persisted while the next step runs. A hard crash can lose the last step's checkpoint, so that step is re-run.
  - `"sync"` persists before the next step starts. Use this for paid LLM steps and for the approval path.
  - `"exit"` persists only at graph exit or interrupt, so a crash mid-run loses everything. Not suitable here.
  - `checkpoint_during` is deprecated in favour of `durability`. Passing both is an error. `durability` is propagated to subgraphs and has no effect without a checkpointer.
- Housekeeping: `saver.adelete_thread(thread_id)` and `saver.aprune(thread_ids, strategy="keep_latest"|"delete")` exist (`aio.py`). Use `keep_latest` for completed runs and delete after the retention window. `keep_latest` raises `NotImplementedError` for threads using `DeltaChannel`.
- Serialization: the default serde is msgpack. Setting `LANGGRAPH_STRICT_MSGPACK=true` restricts deserialization to an allowlist, and custom types need `serde.with_msgpack_allowlist([...])` (see `serde/jsonplus.py`). Recommended for production (checkpoint rows are a deserialization attack surface). Pydantic and dataclass state values must then be allowlisted. UNVERIFIED how strict mode treats pydantic models end to end, so test it. `EncryptedSerializer` exists (`serde/encrypted.py`) for PII.

## 5. Timeouts, retries, step budget, clean stop

**RetryPolicy** (`types.py`): `initial_interval=0.5, backoff_factor=2.0, max_interval=128.0, max_attempts=3, jitter=True, retry_on=default_retry_on`.
- `default_retry_on` retries `ConnectionError`, httpx/requests 5xx, and any exception not in the non-retry list. It does **not** retry `ValueError, TypeError, RuntimeError, OSError, LookupError` and similar. LLM client errors such as rate limits may not be retried by default, so set an explicit `retry_on=` callable.
- `add_node("scout", scout, retry_policy=RetryPolicy(max_attempts=4, retry_on=is_transient))` accepts a sequence of policies.

**TimeoutPolicy** (new in 1.3.x; a `float`/`timedelta` is shorthand for `run_timeout`):
```python
from langgraph.types import TimeoutPolicy
b.add_node("scout", scout, timeout=TimeoutPolicy(run_timeout=60, idle_timeout=20),
           retry_policy=RetryPolicy(max_attempts=2, retry_on=(NodeTimeoutError, ConnectionError)))
```
- `run_timeout` is a hard per-attempt wall clock. `idle_timeout` fires without observable progress (refreshed by callback events with `refresh_on="auto"`, or by `runtime.heartbeat()` with `refresh_on="heartbeat"`).
- Raises `NodeTimeoutError` (attrs `node, timeout, elapsed, kind in {"run","idle"}`). It is deliberately not a builtin `TimeoutError`, so the default RetryPolicy retries it.
- Cooperative: it relies on asyncio cancellation. Sync `time.sleep` or CPU-bound code is not interrupted. **Use async nodes** for timeouts to work.
- Verified experiment: after retries were exhausted the error propagated to the caller, the checkpoint was kept, and `get_state().next == ('slow',)`, so it can be resumed with `invoke(None)`.
- The older `step_timeout` option on `invoke`/`stream` is deprecated in 1.3.4.

**error_handler** (`add_node(..., error_handler=fn)` or a default on the `StateGraph`): `def handler(state, error: NodeError) -> Command` runs after retries are exhausted and can route to a "record failure and continue" path, e.g. to trip the per-source circuit breaker without failing the whole run. Seen in source and docstring only, not run (UNVERIFIED behaviour details).

**Step budget**: `config["recursion_limit"]` counts supersteps. Default is 10007 (`LANGGRAPH_DEFAULT_RECURSION_LIMIT` env). Exceeding it raises `GraphRecursionError`. Verified: with a self-looping node and `recursion_limit=5`, the error was raised and the state (`x=5`) and checkpoint were kept. Set an explicit small limit (about 25 to 50) as the `max steps` backstop. Parallel `Send` branches share a superstep, so this counts supersteps, not node executions. The token/cost/deadline budget (AC-13) must be your own state plus a check in a guard node or router.

**Clean stop from inside a node while keeping the checkpoint**
- Preferred: return `Command(update={"status": "budget_exceeded", ...}, goto=END)` from the node (verified: returns `{'x': 99}`, run ends as a normal completed run, final checkpoint saved). Or have a conditional edge route to `END`/a `finalize` node. Routing is deterministic and visible in the graph.
- Raising an exception leaves the failed task in the checkpoint and the run resumable with `invoke(None)`. That is right for transient failures and wrong for a budget stop (it would just fail again).
- For kill switch and deadline: check a flag before every node (a `guard` router that returns `END`), as DESIGN 3.4 says.

## 6. Testing and visualisation

```python
from langgraph.checkpoint.memory import InMemorySaver

def test_approval_resume_by_id():
    g = build_graph(saver=InMemorySaver(), models=fake_models, ops=FakeOps())   # fakes injected via builder args or context
    cfg = {"configurable": {"thread_id": "t"}}
    out = g.invoke(initial_state, cfg, version="v2")
    ids = {i.value["offer_id"]: i.id for i in out.interrupts}
    out = g.invoke(Command(resume={ids["o1"]: Decision(kind="approve")}), cfg, version="v2")
    assert fake_ops.draft_pos == ["o1"]               # idempotent after repeated resume
```
- Compile the graph through a factory `build_graph(saver, deps)` so tests use `InMemorySaver` plus fakes, and production uses `AsyncPostgresSaver`. Test nodes as plain functions where possible, and routers as pure functions.
- Crash test: make a fake node raise once, assert `get_state(cfg).next`, flip the fake, `invoke(None, cfg)`, and assert completed nodes' call counts did not grow.
- Use `get_state(cfg)` (`.next`, `.tasks`, `.interrupts`, `.values`) and `stream(..., stream_mode="updates")` for ordering assertions. To start from a partial state use `graph.update_state(cfg, values, as_node="...")`.
- Postgres contract test (marked integration, not hermetic): a real Postgres via `docker compose` (the repo itself uses `tests/compose-postgres.yml`). `libs/checkpoint-conformance` (0.0.3, 2026-12) is a new conformance suite for custom savers, not needed unless writing one.
- Visualisation: `graph.get_graph().draw_mermaid()` returns Mermaid text (verified), `draw_mermaid_png()` renders through the mermaid.ink service (network) or pyppeteer. Use text output and commit it to docs, then diff it in a test to catch topology drift. Conditional edges appear dashed. Declare `destinations` / the `path_map` list so `Send` and `Command` routes appear.

## 7. Gotchas and 2025-2026 changes

- **v2 output**: `invoke/stream(..., version="v2")` returns a `GraphOutput` with `.value` and `.interrupts`. Dict-style access (`result[key]`, `key in result`) on it is deprecated and warns. Without `version`, the v1 shape (dict with `__interrupt__`) remains. Pick one and wrap it in a helper.
- Deprecated: `NodeInterrupt` (use `interrupt()`), `checkpoint_during` (use `durability`), `step_timeout` (use `TimeoutPolicy`, 1.3.4), v3 event streaming (1.3.3, release notes). Python 3.10 dropped (checkpoint 4.4.0, langgraph requires >=3.11).
- `langgraph` 1.3.2 replaced orjson with `meteorjson` in the Python SDK and stores (GitHub release notes). Watch transitive pins.
- `langgraph-checkpoint` 4.4.1 fixed the serde allowlist for legacy `lc=1` constructors. Keep it pinned at or above 4.4.1.
- Node re-execution on resume applies also to **subgraphs called as functions**: the parent node and the subgraph both restart.
- Reducer pitfalls: a key written by parallel branches without a reducer raises `InvalidUpdateError`. `operator.add` on a list duplicates entries when a node re-runs and returns the same items, so dedupe by `offer_id` in a custom reducer.
- Checkpoint size: state is stored per step (delta channels exist for message lists only). Keep large offer text or pages out of state (store a reference), since every superstep serializes the changed channels and the `offers` list grows with `operator.add`.
- Interrupt payloads and resume values must be serializable. Keep payloads small (ids), not whole `Opportunity` objects.
- `interrupt()` inside a `try/except Exception`, or in a `while True` loop in one node, breaks pause and replay.
- Thread-id reuse: reusing a `thread_id` continues the old state. Use a fresh id per run (`source:run_id`).
- Checkpoints grow without bound: schedule `aprune`.
- UNVERIFIED: behaviour of `AsyncPostgresSaver` under pool exhaustion or failover (not exercised), and the exact deprecation date for `step_timeout` removal.

## Recommendations for this project

1. Pin `langgraph>=1.3.4,<2`, `langgraph-checkpoint-postgres>=3.3,<4`, `langgraph-checkpoint>=4.4.1`. Python >=3.11 (the project's own choice may be higher).
2. TypedDict state with reducers for every key written from `Send` branches (`offers` with a dedupe-by-`offer_id` reducer, `valuations` and `decisions` with dict-merge). Keep `budget` single-writer. Store heavy text outside state.
3. Build the graph through `build_graph(saver, deps)`. Production uses an `AsyncConnectionPool` with `autocommit=True, prepare_threshold=0, row_factory=dict_row`, `setup()` run once in a deploy/migration step. Tests use `InMemorySaver` and fakes.
4. Run with `durability="sync"` (default `async` can lose the last step on a hard crash, and each lost step is a repeated LLM spend). Put the paid nodes (Value, Critic) and Act behind it. Set `recursion_limit` explicitly (about 40).
5. Split approval into two nodes: `post_cards` (idempotent upsert by `offer_id`, records `card_ts` in state) then `approve` (does only `interrupt({"offer_id": ...}, response_schema=Decision)` and returns the decision). `create_draft_po` is a separate `act` node after the interrupt, idempotent by `offer_id`. Expect the approve node to re-run once per resume of any sibling, so it must hold no side effects.
6. Slack callback: look up the pending interrupt by `offer_id` via `get_state(cfg).interrupts`, resume with `Command(resume={interrupt_id: Decision})`, never with a bare value. Serialize callbacks per thread (advisory lock). Treat "not pending" as an idempotent duplicate and answer 200. Use `version="v2"` through one helper.
7. Expiry: a sweeper that resumes overdue interrupts with `Decision(expired)`. Interrupts never time out on their own.
8. Crash recovery: a worker on startup (and periodically) finds unfinished runs from a `runs` table and calls `ainvoke(None, cfg)`. Completed sibling tasks are not repeated thanks to pending writes. Nodes still need idempotency for the in-flight task.
9. Timeouts: all nodes `async`, `TimeoutPolicy(run_timeout=...)` on scout, value and critic, with an explicit `RetryPolicy(retry_on=is_transient, max_attempts=3)` (the default skips `RuntimeError`/`OSError`-family errors). Use `error_handler` (after verifying it in a spike) to trip the per-source circuit breaker without killing sibling sources.
10. Budgets (tokens, cost, deadline, kill switch): a `guard` router before every node returns `END` or a `finalize` node, and nodes that exceed budgets return `Command(goto=END)` with a recorded reason, which keeps a clean, completed checkpoint. Use exceptions only for retriable faults.
11. Set `LANGGRAPH_STRICT_MSGPACK=true` in production with an explicit allowlist for the project's pydantic types. Add a test that round-trips every state type through the Postgres saver.
12. Add a drift test: `draw_mermaid()` of the compiled graph compared against a committed snapshot, plus a test that asserts the graph contains no edge from any node holding an LLM to `ops-mcp` tools (trust boundary, DESIGN 3.3).
13. Spike before Phase 1 (needs Postgres in docker): confirm pool kwargs, `invoke(None)` after killing a worker process mid-run (pending writes in `checkpoint_writes`), strict msgpack, and `error_handler`.

## Sources

- https://pypi.org/project/langgraph/ and https://pypi.org/pypi/langgraph/json (1.3.4, requires >=3.11)
- https://pypi.org/pypi/langgraph-checkpoint-postgres/json (3.3.0, release dates, dependencies)
- https://github.com/langchain-ai/langgraph (main, read at 2026-12-17): `libs/langgraph/langgraph/types.py`, `errors.py`, `pregel/main.py`, `pregel/_loop.py`, `pregel/_retry.py`, `_internal/_config.py`, `libs/langgraph/tests/test_strict_resume.py`, `test_interrupt_state.py`, `libs/checkpoint-postgres/langgraph/checkpoint/postgres/{aio,__init__,base}.py`, `libs/checkpoint/langgraph/checkpoint/serde/jsonplus.py`
- https://github.com/langchain-ai/langgraph/releases (1.3.1 to 1.3.4 and checkpoint 4.4.0/4.4.1 notes)
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/persistence
- https://docs.langchain.com/oss/python/langgraph/durable-execution (page content did not cover durability modes; modes taken from source)
- https://docs.langchain.com/oss/python/langgraph/use-graph-api
- https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/checkpoint-postgres/README.md
- Local experiments: scratch scripts using langgraph 1.3.4 with InMemorySaver (Send plus interrupt fan-out, resume by id, pending-write crash resume, NodeTimeoutError, GraphRecursionError, Command(goto=END), draw_mermaid).
