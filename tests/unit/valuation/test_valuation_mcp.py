"""P02-T9: valuation-mcp over an in-memory MCP client session (no sockets, no subprocess)."""

import asyncio
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client
from pydantic import SecretStr

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.mcp_valuation import McpValuation
from relay_sourcing.adapters.xgb_pricer import save_artifact, write_latest
from relay_sourcing.config import ValuationSettings
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.mcp_servers import valuation as server

from . import valuation_data as vd

D = Decimal
PLANTED = "/etc/secret-path SELECT * FROM sold_history key-planted-7731"


def make_deps(**overrides: Any) -> server.ValuationServerDeps:
    backing = fakes.InMemoryBacking()
    base: dict[str, Any] = {
        "specialist": fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
        "comparables": fakes.InMemoryComparables(backing),
        "classical": fakes.FakeClassicalPricer(),
        "k_max": 10,
        "now": lambda: vd.NOW,
    }
    base.update(overrides)
    return server.ValuationServerDeps(**base)


def args(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "offer": vd.normalised(1).model_dump(mode="json"),
        "k": 5,
        "allowance": vd.allowance().model_dump(mode="json"),
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not ...}


async def test_s02_ac20_exactly_three_read_only_tools() -> None:
    async with Client(server.build_server(make_deps())) as client:
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == ["comparables", "price_classical", "price_specialist"]
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True and tool.annotations.open_world_hint is False


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"k": 0}, "k"),
        ({"k": 11}, "k"),
        ({"k": True}, "k"),
        ({"k": "5"}, "k"),
        ({"sold_before": "2026-12-17T09:00:00"}, "sold_before"),
        ({"exclude_ids": ["sh-0000001", "sh-0000002"]}, "exclude_ids"),
        ({"exclude_ids": ["x; DROP TABLE sold_history"]}, "exclude_ids.0"),
        ({"offer": {**vd.normalised(1).model_dump(mode="json"), "price": "9.99"}}, "offer.price"),
        (
            {"offer": {**vd.normalised(1).model_dump(mode="json"), "category": "toys"}},
            "offer.category",
        ),
        ({"allowance": ...}, "allowance"),
    ],
)
async def test_s02_ac20_invalid_input(overrides: dict[str, Any], field: str) -> None:
    async with Client(server.build_server(make_deps())) as client:
        result = await client.call_tool("comparables", args(**overrides))
    assert result.is_error and result.structured_content is not None
    error = result.structured_content["error"]
    assert error["code"] == "invalid_input" and error["field"] == field
    assert "Traceback" not in json.dumps(result.structured_content)


async def test_s02_ac20_price_tools_validate_too() -> None:
    async with Client(server.build_server(make_deps())) as client:
        for tool in ("price_specialist", "price_classical"):
            bad = await client.call_tool(tool, {"offer": {"title": "x"}, "allowance": None})
            assert bad.is_error and bad.structured_content is not None
            assert bad.structured_content["error"]["code"] == "invalid_input"


class Exploding:
    async def search(self, *a: Any, **k: Any) -> Any:
        raise RuntimeError(PLANTED)

    async def price(self, *a: Any, **k: Any) -> Any:
        raise RuntimeError(PLANTED)


async def test_s02_ac20_unavailable_hides_internals() -> None:
    deps = make_deps(comparables=Exploding(), specialist=Exploding(), classical=Exploding())
    async with Client(server.build_server(deps)) as client:
        for tool in ("comparables", "price_specialist", "price_classical"):
            payload = {k: v for k, v in args().items() if tool == "comparables" or k != "k"}
            result = await client.call_tool(tool, payload)
            assert result.is_error and result.structured_content is not None
            text = json.dumps(result.structured_content) + str(result.content)
            assert result.structured_content["error"]["code"] == "unavailable"
            for planted in (
                "/etc/secret-path",
                "SELECT",
                "key-planted",
                "Traceback",
                "RuntimeError",
            ):
                assert planted not in text


async def test_s02_ac7_fake_no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[Any] = []
    real = httpx2.AsyncClient

    class Spy(real):  # type: ignore[valid-type, misc]
        def __init__(self, *a: Any, **k: Any) -> None:
            built.append(1)
            super().__init__(*a, **k)

    monkeypatch.setattr(httpx2, "AsyncClient", Spy)
    async with Client(server.build_server(make_deps())) as client:
        mcp = McpValuation(client)
        offer = vd.normalised(1)
        estimate = await mcp.specialist.price(offer, vd.allowance())
        assert estimate.price == seeded_specialist_price(7)(offer)
        assert estimate.usage.model == "fake/specialist"
        found = await mcp.search(offer, 5, vd.allowance(), sold_before=vd.NOW)
        assert found.comparables is not None and 1 <= len(found.comparables) <= 5
        classical = await mcp.classical.price(offer, vd.allowance())
        assert (
            classical.price is not None and classical.classical_model_version == "fake-classical-v0"
        )
    assert not built


class RefusingSpecialist:
    async def price(self, offer: Any, allowance: Any) -> m.SpecialistEstimate:
        return m.SpecialistEstimate(price=None, usage=m.Usage.refusal("cost", "fake/specialist"))


class RefusingClassical:
    async def price(self, offer: Any, allowance: Any) -> m.ClassicalEstimate:
        return m.ClassicalEstimate(price=None, usage=m.Usage.refusal("tokens", "fake/classical"))


async def test_s02_ac18_budget_refused_mapped() -> None:
    deps = make_deps(specialist=RefusingSpecialist(), classical=RefusingClassical())
    async with Client(server.build_server(deps)) as client:
        mcp = McpValuation(client)
        offer = vd.normalised(1)
        specialist = await mcp.specialist.price(offer, vd.allowance())
        assert specialist.price is None and specialist.usage.refused == "cost"
        classical = await mcp.classical.price(offer, vd.allowance())
        assert classical.price is None and classical.usage.refused == "tokens"
        found = await mcp.search(offer, 5, vd.allowance(tokens=1))  # the embedder refuses
        assert found.comparables is None and found.usage.refused == "tokens"
        raw = await client.call_tool(
            "comparables", args(allowance=vd.allowance(tokens=1).model_dump(mode="json"))
        )
        assert raw.structured_content is not None
        assert raw.structured_content["error"]["code"] == "budget_refused"


class Failing:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def price(self, *a: Any, **k: Any) -> Any:
        raise self._exc

    async def search(self, *a: Any, **k: Any) -> Any:
        raise self._exc


async def test_s02_ac28_errors_mapped() -> None:
    cases = [
        ("specialist", Failing(m.EstimatorUnavailable("specialist", "engine_unavailable"))),
        ("classical", Failing(m.EstimatorUnavailable("classical", "model_unavailable"))),
        ("comparables", Failing(m.EmbeddingMismatch("width", "comparables"))),
        ("comparables", Failing(m.StoreUnavailable("sold_history"))),
        ("specialist", Failing(m.ModelTimeout())),
    ]
    for component, failing in cases:
        deps = make_deps(**{component: failing})
        async with Client(server.build_server(deps)) as client:
            mcp = McpValuation(client)
            offer = vd.normalised(1)
            with pytest.raises(m.EstimatorUnavailable) as caught:
                if component == "specialist":
                    await mcp.specialist.price(offer, vd.allowance())
                elif component == "classical":
                    await mcp.classical.price(offer, vd.allowance())
                else:
                    await mcp.search(offer, 5, vd.allowance())
            assert caught.value.component == component
            assert PLANTED not in str(caught.value)
    async with Client(server.build_server(make_deps())) as client:
        session = client
    with pytest.raises(m.EstimatorUnavailable) as closed:
        await McpValuation(session).specialist.price(vd.normalised(1), vd.allowance())
    assert closed.value.component == "specialist" and closed.value.reason_code == "transport"


async def test_s02_ac28_invalid_input_error_is_unavailable_for_the_node() -> None:
    class Garbage:
        async def call_tool(self, name: str, arguments: Any = None) -> Any:
            return type(
                "R",
                (),
                {
                    "is_error": True,
                    "structured_content": {
                        "error": {"code": "invalid_input", "field": "k", "message": "x"}
                    },
                },
            )()

    with pytest.raises(m.EstimatorUnavailable) as caught:
        await McpValuation(Garbage()).search(vd.normalised(1), 5, vd.allowance())
    assert caught.value.reason_code == "invalid_input"


async def test_s02_ac32_rejected_mapped() -> None:
    deps = make_deps(specialist=Failing(m.SpecialistRejected("unknown_field")))
    async with Client(server.build_server(deps)) as client:
        with pytest.raises(m.SpecialistRejected) as caught:
            await McpValuation(client).specialist.price(vd.normalised(1), vd.allowance())
    assert caught.value.reason_code == "unknown_field"


# --- startup (S02-AC-6, S02-AC-31) -------------------------------------------------------------


def settings(**overrides: Any) -> ValuationSettings:
    return ValuationSettings(_env_file=None, **overrides)  # type: ignore[call-arg]


FACTORY = {
    "specialist_provider": "factory",
    "factory_gateway_url": "https://gw.factory.test",
    "factory_proxy_key": SecretStr("key-planted-1"),
    "factory_proxy_secret": SecretStr("secret-planted-2"),
}


@pytest.mark.parametrize(
    ("missing", "name"),
    [
        ("factory_gateway_url", "RELAY_FACTORY_GATEWAY_URL"),
        ("factory_proxy_key", "RELAY_FACTORY_PROXY_KEY"),
        ("factory_proxy_secret", "RELAY_FACTORY_PROXY_SECRET"),
    ],
)
def test_s02_ac31_missing_factory_setting_refused(missing: str, name: str) -> None:
    given = {k: v for k, v in FACTORY.items() if k != missing}
    problem = server.check_factory_settings(settings(**given))
    assert problem is not None and name in problem.message
    for value in ("key-planted-1", "secret-planted-2", "gw.factory.test"):
        assert value not in problem.message
    meta = m.SoldHistoryMeta(count=0, seeds=(), embed_models=(), dims=())
    assert server.startup_checks(settings(**given), meta, [], Path(".")) == problem
    assert server.check_factory_settings(settings(**FACTORY)) is None
    assert server.check_factory_settings(settings()) is None  # fake provider needs none


@pytest.mark.parametrize("url", ["http://gw.factory.test", "https://u:p@gw.factory.test"])
def test_s02_ac31_http_gateway_refused(
    url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[Any] = []

    class Spy:
        def __init__(self, *a: Any, **k: Any) -> None:
            built.append(1)

    async def no_pool(*a: Any, **k: Any) -> Any:
        raise AssertionError("no pool may open")

    monkeypatch.setattr(httpx2, "AsyncClient", Spy)
    monkeypatch.setattr(server, "open_pool", no_pool)
    for name, value in {
        "RELAY_SPECIALIST_PROVIDER": "factory",
        "RELAY_FACTORY_GATEWAY_URL": url,
        "RELAY_FACTORY_PROXY_KEY": "key-planted-1",
        "RELAY_FACTORY_PROXY_SECRET": "secret-planted-2",
        "RELAY_DATABASE_URL": "postgresql://relay_valuation@127.0.0.1:55432/relay",
    }.items():
        monkeypatch.setenv(name, value)
    assert server.main() == 1
    err = capsys.readouterr().err
    assert "RELAY_FACTORY_GATEWAY_URL" in err
    for secret in (url, "gw.factory.test", "key-planted-1", "secret-planted-2"):
        assert secret not in err
    assert not built


def test_s02_ac6_server_start_refused(tmp_path: Path) -> None:
    ok = m.SoldHistoryMeta(count=5, seeds=(7,), embed_models=("fake/hashing-1536",), dims=(1536,))
    save_artifact(tmp_path, version="xgb-00000001", ubj=b"model", metadata={"dims": 1536})
    write_latest(tmp_path, "xgb-00000001")
    versions = [vd.stacker_version(1, status="fitted").model_copy(update={"status": "active"})]
    versions[0] = versions[0].model_copy(update={"classical_model_version": "xgb-00000001"})
    assert server.startup_checks(settings(), ok, versions, tmp_path) is None
    other_model = ok.model_copy(update={"embed_models": ("text-embedding-3-small",)})
    other_width = ok.model_copy(update={"dims": (768,)})
    for meta in (other_model, other_width):
        problem = server.startup_checks(settings(), meta, versions, tmp_path)
        assert problem is not None and "relay synth" in problem.message
    litellm = settings(model_provider="litellm")
    assert (
        server.startup_checks(litellm, ok, versions, tmp_path) is not None
    )  # fake rows, real model


def test_s02_ac6_startup_requires_a_classical_artifact(tmp_path: Path) -> None:
    ok = m.SoldHistoryMeta(count=5, seeds=(7,), embed_models=("fake/hashing-1536",), dims=(1536,))
    v0 = fakes.InMemoryStackerStore(fakes.InMemoryBacking())
    versions = asyncio.run(v0.list_versions())
    problem = server.startup_checks(settings(), ok, versions, tmp_path)
    assert problem is not None and "relay train" in problem.message  # v0-equal, no latest.json
    save_artifact(tmp_path, version="xgb-00000001", ubj=b"model", metadata={"dims": 1536})
    write_latest(tmp_path, "xgb-00000001")
    assert server.startup_checks(settings(), ok, versions, tmp_path) is None
    (tmp_path / "classical" / "xgb-00000001.ubj").write_bytes(b"tampered")
    bad = server.startup_checks(settings(), ok, versions, tmp_path)
    assert bad is not None and "relay train" in bad.message


def test_s02_ac31_child_ignores_a_dotenv_in_its_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text(
        "RELAY_DATABASE_URL=postgresql://u:p@127.0.0.1/x\nRELAY_FACTORY_PROXY_KEY=from-dotenv\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RELAY_ENV_FILE", raising=False)  # the default would read `.env`
    loaded = server.ChildValuationSettings(_env_file=None)
    assert loaded.database_url is None and loaded.factory_proxy_key is None
    assert server.main() == 1  # no database URL: the `.env` value was not picked up
    assert "RELAY_DATABASE_URL" in capsys.readouterr().err
