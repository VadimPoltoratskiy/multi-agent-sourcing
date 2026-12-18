"""P02-T12: valuation wiring per mode (AC-6 demo path, S02-AC-7, CROSS-PLAN P16/P17/P18)."""

from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from mcp import Client
from pydantic import SecretStr

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.mcp_valuation import McpValuation
from relay_sourcing.adapters.postgres.valuation import PostgresStackerStore, PostgresValuationStore
from relay_sourcing.bootstrap import wire_valuation
from relay_sourcing.bootstrap.common import CHILD_ENV_KEYS, WireContext, child_env
from relay_sourcing.config import (
    ChildSecrets,
    PolicySettings,
    SlackSettings,
    WorkerSettings,
)
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.graph.nodes.value import make_value
from relay_sourcing.mcp_servers.valuation import ValuationServerDeps, build_server

from . import valuation_data as vd

CATEGORIES = tuple(m.CATEGORIES)


class Forbidden(Mapping[str, Any]):
    """A pools mapping that fails the test on any access."""

    def __getitem__(self, key: str) -> Any:
        raise AssertionError("pools must not be touched")

    def __iter__(self) -> Any:
        raise AssertionError("pools must not be touched")

    def __len__(self) -> int:
        raise AssertionError("pools must not be touched")


async def no_spawn(kind: str, extra: Mapping[str, str]) -> Any:
    raise AssertionError("no child may be spawned")


def context(
    mode: str,
    settings: Any,
    policy: PolicySettings,
    *,
    backing: fakes.InMemoryBacking | None = None,
    pools: Any = None,
    spawn: Callable[..., Any] = no_spawn,
) -> WireContext:
    backing = backing or fakes.InMemoryBacking()
    return WireContext(
        mode=mode,  # type: ignore[arg-type]
        settings=settings,
        policy=policy,
        now=lambda: vd.NOW,
        seed=7,
        sources={},
        categories=CATEGORIES,
        chat=fakes.FakeChat(),
        offers=fakes.InMemoryOfferStore(backing),
        backing=backing,
        stack=AsyncExitStack(),
        pools=pools,
        spawn=spawn,
    )


async def test_ac06_wired_demo_values(
    settings_factory: Callable[..., Any], policy: PolicySettings
) -> None:
    backing = fakes.InMemoryBacking()
    ctx = context("demo", settings_factory(WorkerSettings), policy, backing=backing)
    wiring = await wire_valuation.provide(ctx)
    node = make_value(wiring.value, wiring.value_policy)
    cats = ["phones", "laptops_computers", "tv_video", "audio", "cameras"]
    normalised = {
        vd.offer_id(n + 1): vd.normalised(n + 1, category=c, title=f"{c} demo offer")
        for n, c in enumerate(cats)
    }
    state: Any = {
        "run_id": vd.RUN,
        "source": vd.SOURCE,
        "new_offer_ids": list(normalised),
        "normalised": normalised,
        "offers": [vd.offer(n + 1, price="250.00") for n in range(len(cats))],
    }
    update = await node(state, vd.node_ctx())
    assert len(update["valuations"]) == len(cats) and not update["dropped"]
    for v in update["valuations"].values():
        assert v.stacker_version == m.V0_EQUAL
        assert min(v.specialist, v.rag, v.classical) > 0
        assert backing.valuations[v.offer_id][0] == v
    assert wiring.value_policy == m.ValuePolicy(
        k=5, est_max_ratio=Decimal("3.0"), rag_max_tokens=1024
    )
    assert (await wiring.sold_history.meta()).count > 0


async def test_s02_ac7_demo_builds_the_fake_specialist_and_no_http(
    settings_factory: Callable[..., Any], policy: PolicySettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[int] = []
    real = httpx2.AsyncClient

    class Spy(real):  # type: ignore[valid-type, misc]
        def __init__(self, *a: Any, **k: Any) -> None:
            built.append(1)
            super().__init__(*a, **k)

    monkeypatch.setattr(httpx2, "AsyncClient", Spy)
    ctx = context("demo", settings_factory(WorkerSettings), policy)
    wiring = await wire_valuation.provide(ctx)
    assert isinstance(wiring.value.specialist, fakes.FakeSpecialist)
    assert isinstance(wiring.value.classical, fakes.FakeClassicalPricer)
    assert isinstance(wiring.value.stackers, fakes.InMemoryStackerStore)
    assert not built


async def test_s02_ac7_decider_spawns_nothing(
    settings_factory: Callable[..., Any], policy: PolicySettings
) -> None:
    ctx = context("decider", settings_factory(SlackSettings), policy, pools=Forbidden())
    wiring = await wire_valuation.provide(ctx)
    with pytest.raises(m.EstimatorUnavailable) as caught:
        await wiring.value.specialist.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code == "not_wired"
    with pytest.raises(m.EstimatorUnavailable):
        await wiring.value.comparables.search(vd.normalised(1), 5, vd.allowance())
    with pytest.raises(m.StoreUnavailable):
        await wiring.value.stackers.current("phones")
    with pytest.raises(m.StoreUnavailable):
        await wiring.sold_history.meta()


async def test_s02_ac7_worker_policy_and_pools(settings_factory: Callable[..., Any]) -> None:
    custom = settings_factory(PolicySettings, comparables_k=3, rag_max_tokens=700)
    spawned: list[tuple[str, dict[str, str]]] = []
    stack = AsyncExitStack()

    async def spawn(kind: str, extra: Mapping[str, str]) -> Any:
        spawned.append((kind, dict(extra)))
        deps = ValuationServerDeps(
            specialist=fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
            comparables=fakes.InMemoryComparables(fakes.InMemoryBacking()),
            classical=fakes.FakeClassicalPricer(),
            k_max=10,
            now=lambda: vd.NOW,
        )
        return await stack.enter_async_context(Client(build_server(deps)))

    app_pool, other_pool = object(), object()
    async with stack:
        ctx = context(
            "worker",
            settings_factory(WorkerSettings),
            custom,
            pools={"app": app_pool, "checkpoint": other_pool},
            spawn=spawn,
        )
        wiring = await wire_valuation.provide(ctx)
        assert spawned == [("valuation", {})]
        assert wiring.value_policy == m.ValuePolicy(
            k=3, est_max_ratio=Decimal("3.0"), rag_max_tokens=700
        )
        assert isinstance(wiring.value.stackers, PostgresStackerStore)
        assert isinstance(wiring.value.valuations, PostgresValuationStore)
        assert wiring.value.stackers._pool is app_pool  # type: ignore[attr-defined]
        assert wiring.value.valuations._pool is app_pool  # type: ignore[attr-defined]
        assert wiring.sold_history._pool is app_pool  # type: ignore[attr-defined]
        assert isinstance(wiring.value.comparables, McpValuation)
        priced = await wiring.value.specialist.price(vd.normalised(1), vd.allowance())
        assert priced.price is not None and priced.price > 0
    slack_ctx = context("decider", settings_factory(SlackSettings), custom, pools=Forbidden())
    assert (await wire_valuation.provide(slack_ctx)).value_policy.k == 3
    assert (await wire_valuation.provide(slack_ctx)).value_policy.rag_max_tokens == 700


def test_s02_ac7_child_env_is_the_valuation_allow_list(
    settings_factory: Callable[..., Any], policy: PolicySettings
) -> None:
    worker = settings_factory(
        WorkerSettings,
        anthropic_api_key=SecretStr("ak-planted"),
        openai_api_key=SecretStr("ok-planted"),
        slack_bot_token=SecretStr("xoxb-planted"),
        langsmith_api_key=SecretStr("ls-planted"),
    )
    secrets = ChildSecrets(
        valuation_database_url=SecretStr("postgresql://relay_valuation@127.0.0.1/relay"),
        factory_proxy_key=SecretStr("fk-planted"),
        factory_proxy_secret=SecretStr("fs-planted"),
    )
    env = child_env("valuation", {}, settings=worker, policy=policy, secrets=secrets)
    assert set(env) <= CHILD_ENV_KEYS["valuation"] | {"PATH", "LANG", "LC_ALL", "TZ", "PYTHONPATH"}
    assert (
        env["RELAY_FACTORY_PROXY_KEY"] == "fk-planted"
        and env["RELAY_OPENAI_API_KEY"] == "ok-planted"
    )
    joined = " ".join(env)
    for forbidden in ("ANTHROPIC", "SLACK", "LANGSMITH", "DECIDER", "OPS"):
        assert forbidden not in joined
    assert "ak-planted" not in env.values() and "xoxb-planted" not in env.values()
