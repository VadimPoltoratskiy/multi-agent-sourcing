"""P02-T11: `relay train` pipeline (S02-AC-2, 3, 7, 14, 22, 24, 30) with the P00 fakes."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.pgvector_comparables import NumpyComparables
from relay_sourcing.adapters.xgb_pricer import XgbPricer, read_latest, save_artifact, write_latest
from relay_sourcing.bootstrap import common, synth, train
from relay_sourcing.config import TrainSettings, load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import seeded_specialist_price
from relay_sourcing.mcp_servers.valuation import ValuationServerDeps, build_server
from relay_sourcing.ml import eval_valuation as ev
from relay_sourcing.ml.eval_valuation import EstimateRowsResult, EstimatorPorts, slice_of
from relay_sourcing.ml.fit_stacker import EstimateRow
from relay_sourcing.ml.train_xgb import ClassicalModel

from . import valuation_data as vd

D = Decimal
VALUES = train.TrainValues(
    k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024, min_n=50, seed=7, max_cost_usd=D("10")
)


class Setup:
    def __init__(self, tmp: Path, rows: list[m.SoldHistoryRow] | None = None) -> None:
        self.tmp = tmp
        self.backing = fakes.InMemoryBacking()
        self.backing.sold_history = list(rows if rows is not None else vd.synth_600())
        self.sold = fakes.InMemorySoldHistoryStore(self.backing)
        self.stackers = fakes.InMemoryStackerStore(self.backing)
        self.written: list[ClassicalModel] = []
        self.lines: list[str] = []
        self.definition_path = vd.definition_600(tmp)
        self.categories = load_categories(vd.ROOT / "config" / "categories.yaml")

    def write_artifact(self, model: ClassicalModel) -> None:
        self.written.append(model)
        save_artifact(self.tmp, version=model.version, ubj=model.bytes_ubj, metadata=model.metadata)
        write_latest(self.tmp, model.version)

    def ports(self, specialist: Any = None, chat: Any = None) -> Any:
        @asynccontextmanager
        async def factory(
            rows: Sequence[m.SoldHistoryRow], model: ClassicalModel
        ) -> AsyncIterator[EstimatorPorts]:
            embedder = fakes.HashingEmbedder()
            yield EstimatorPorts(
                comparables=NumpyComparables(rows, embedder, 1536),
                specialist=specialist
                or fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
                classical=XgbPricer.load(self.tmp, model.version, embedder, 1536),
                chat=chat or fakes.FakeChat(),
            )

        return factory

    async def run(
        self,
        *,
        definition_bytes: bytes | None = None,
        categories: Sequence[str] | None = None,
        ports: Any = None,
        now: Any = None,
        sample: int | None = None,
    ) -> int:
        return await train.run_train(
            ports or self.ports(),
            self.sold,
            self.stackers,
            definition_bytes if definition_bytes is not None else self.definition_path.read_bytes(),
            categories or self.categories,
            settings_values=VALUES,
            sample=sample,
            out=self.lines.append,
            actor="os:tester",
            now=now or vd.NOW,
            write_artifact=self.write_artifact,
        )


def constructed(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    """Replace the estimate loop with controlled estimates (first call validation, then holdout)."""
    calls = {"n": 0}

    async def fake(
        rows: Sequence[m.SoldHistoryRow], *args: Any, **kwargs: Any
    ) -> EstimateRowsResult:
        calls["n"] += 1
        validation = calls["n"] % 2 == 1
        out = []
        for r in sorted(rows, key=lambda r: r.sold_id):
            a = r.sold_price
            if mode == "pass":
                est = (a + 10, max(a - 10, D("0.01")), a + 10)
            elif validation:
                est = (a, a + 60, a + 60)
            else:
                est = (a + 50, a, a)
            out.append(EstimateRow(r.sold_id, r.category, *est, a, r.sold_at))
        return EstimateRowsResult(out, {}, m.UsageTotals(), False)

    monkeypatch.setattr(train, "estimate_rows", fake)


# --- S02-AC-2, S02-AC-3 ------------------------------------------------------------------------


async def test_s02_ac2_train_pipeline_slices_disjoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = Setup(tmp_path)
    definition, _ = ev.load_definition(setup.definition_path.read_bytes(), setup.categories)
    seen: dict[str, set[str]] = {}
    real_train, real_fit, real_eval = (
        train.train_classical,
        train.fit_stacker,
        train.evaluate_with_fallbacks,
    )

    def spy_train(rows: Sequence[m.SoldHistoryRow], seed: int) -> ClassicalModel:
        seen["classical"] = {r.sold_id for r in rows}
        return real_train(rows, seed)

    def spy_fit(rows: Sequence[EstimateRow], min_n: int) -> Any:
        seen["stacker"] = {r.item_id for r in rows}
        return real_fit(rows, min_n)

    def spy_eval(
        selection: Sequence[EstimateRow], rows: Sequence[EstimateRow], fit: Any, d: Any
    ) -> Any:
        seen["selection"] = {r.item_id for r in selection}
        seen["holdout"] = {r.item_id for r in rows}
        return real_eval(selection, rows, fit, d)

    monkeypatch.setattr(train, "train_classical", spy_train)
    monkeypatch.setattr(train, "fit_stacker", spy_fit)
    monkeypatch.setattr(train, "evaluate_with_fallbacks", spy_eval)
    await setup.run()
    slices = {
        name: {
            r.sold_id
            for r in setup.backing.sold_history
            if slice_of(r.sold_at, definition.split) == name
        }
        for name in ("train", "validation", "holdout")
    }
    assert seen["classical"] == slices["train"]
    assert seen["stacker"] and seen["stacker"] <= slices["validation"]
    assert seen["holdout"] and seen["holdout"] <= slices["holdout"]
    # W4-1: fallbacks are chosen on the stacker's own fit rows, never on the holdout
    assert seen["selection"] == seen["stacker"]
    assert not (seen["classical"] & seen["stacker"]) and not (seen["stacker"] & seen["holdout"])
    assert not (seen["classical"] & seen["holdout"])


async def test_s02_ac3_train_refuses_a_bad_definition_and_stores_nothing(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    good = setup.definition_path.read_text()
    for bad in (
        b"",
        b"{",
        good.replace('"phones",', "").encode(),
        good.replace("2026-05-01", "2027-05-01").encode(),
    ):
        before = len(await setup.stackers.list_versions())
        setup.lines.clear()
        assert await setup.run(definition_bytes=bad) == 1
        assert "refused" in setup.lines[-1]
        assert len(await setup.stackers.list_versions()) == before and not setup.written
    empty = Setup(tmp_path, rows=[])
    assert await empty.run() == 1 and "relay synth" in empty.lines[-1]


async def test_s02_ac3_train_stamps_the_definition_hash(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    await setup.run()
    digest = (
        "sha256:" + __import__("hashlib").sha256(setup.definition_path.read_bytes()).hexdigest()
    )
    stored = [v for v in await setup.stackers.list_versions() if v.stacker_version != m.V0_EQUAL]
    assert len(stored) == 1 and stored[0].holdout_definition_hash == digest
    assert stored[0].metrics is not None and stored[0].metrics["definition_hash"] == digest
    assert any(digest in line for line in setup.lines)
    assert stored[0].classical_model_version == setup.written[0].version
    assert stored[0].sold_history_hash.startswith("sha256:")


# --- S02-AC-14, S02-AC-22, S02-AC-30 -----------------------------------------------------------


async def test_s02_ac14_train_same_data_adds_no_row_new_data_adds_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    constructed(monkeypatch, "pass")
    setup = Setup(tmp_path)
    assert await setup.run() == 0
    first = setup.lines[-1]
    assert first.startswith("stacker_version stk-") and first.endswith(" active")
    count = len(await setup.stackers.list_versions())
    setup.lines.clear()
    assert await setup.run() == 0 and setup.lines[-1] == first
    assert len(await setup.stackers.list_versions()) == count
    # Different data: one more version; both stay listed.
    changed = [
        r.model_copy(update={"sold_price": r.sold_price + 1}) for r in setup.backing.sold_history
    ]
    setup.backing.sold_history = changed
    setup.lines.clear()
    assert await setup.run() == 0 and setup.lines[-1] != first
    ids = {v.stacker_version for v in await setup.stackers.list_versions()}
    assert len(ids) == count + 1 and first.split()[1] in ids


async def test_s02_ac22_train_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setup = Setup(tmp_path)
    constructed(monkeypatch, "fail")
    assert await setup.run() == 1
    assert (
        setup.lines[-1].startswith("gate failed: ")
        and "active version unchanged (v0-equal)" in setup.lines[-1]
    )
    versions = {v.stacker_version: v for v in await setup.stackers.list_versions()}
    rejected = [v for v in versions.values() if v.status == "rejected"]
    assert len(rejected) == 1 and versions[m.V0_EQUAL].status == "active"
    assert rejected[0].gate is not None and rejected[0].gate.passed is False
    constructed(monkeypatch, "pass")
    (tmp_path / "second").mkdir()
    setup2 = Setup(tmp_path / "second")
    assert await setup2.run() == 0
    statuses = {v.stacker_version: v.status for v in await setup2.stackers.list_versions()}
    assert sorted(statuses.values()) == ["active", "superseded"]
    assert statuses[m.V0_EQUAL] == "superseded"


async def test_s02_ac30_train_activation_stamped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    constructed(monkeypatch, "pass")
    setup = Setup(tmp_path)
    assert await setup.run(now=vd.NOW) == 0
    (active,) = [v for v in await setup.stackers.list_versions() if v.status == "active"]
    assert (
        active.activated_by == "os:tester"
        and active.activation_reason == "relay train: gate passed"
    )
    assert active.activated_at == vd.NOW and active.fitted_at == vd.NOW
    assert active.gate is not None and active.gate.passed


async def test_s02_ac22_train_allowance_exhaustion_stores_nothing(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    tight = train.TrainValues(
        k=5, est_max_ratio=D("3.0"), rag_max_tokens=1024, min_n=50, seed=7, max_cost_usd=D("0.0005")
    )
    chat = fakes.FakeChat(cost_per_call=D("0.001"))
    code = await train.run_train(
        setup.ports(chat=chat), setup.sold, setup.stackers, setup.definition_path.read_bytes(),
        setup.categories, settings_values=tight, sample=None, out=setup.lines.append,
        actor="os:t", now=vd.NOW, write_artifact=setup.write_artifact,
    )  # fmt: skip
    assert code == 1 and "nothing stored" in setup.lines[-1]
    assert [v.stacker_version for v in await setup.stackers.list_versions()] == [m.V0_EQUAL]


# --- S02-AC-24 ---------------------------------------------------------------------------------


async def test_s02_ac24_pipeline_deterministic(tmp_path: Path) -> None:
    results = []
    for index in range(2):
        folder = tmp_path / f"run{index}"
        folder.mkdir()
        backing = fakes.InMemoryBacking()
        store = fakes.InMemorySoldHistoryStore(backing)
        definition, _ = ev.load_definition(
            vd.definition_600(folder).read_bytes(),
            load_categories(vd.ROOT / "config/categories.yaml"),
        )
        allowance = m.offline_allowance("synth", vd.NOW, max_tokens=10**12, max_cost_usd=D("10"))
        assert (
            await synth.run_synth(
                store, fakes.HashingEmbedder(), definition, False, allowance, lambda _l: None
            )
            == 0
        )
        setup = Setup(folder, rows=list(backing.sold_history))
        await setup.run()
        version = next(
            v for v in await setup.stackers.list_versions() if v.stacker_version != m.V0_EQUAL
        )
        results.append(
            (
                setup.written[0],
                version,
                [ln for ln in setup.lines if not ln.startswith("train: definition")],
            )
        )
    (model_a, version_a, lines_a), (model_b, version_b, lines_b) = results
    assert model_a.bytes_ubj == model_b.bytes_ubj and model_a.version == model_b.version
    assert version_a == version_b and version_a.stacker_version == version_b.stacker_version
    assert version_a.weights == version_b.weights and version_a.metrics == version_b.metrics
    assert lines_a == lines_b


# --- S02-AC-7 / CROSS-PLAN P18 -----------------------------------------------------------------


async def test_s02_ac7_train_factory_via_valuation_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    key = "sk-test-planted"
    artifacts = tmp_path / "artifacts"
    env = {
        "RELAY_SPECIALIST_PROVIDER": "factory",
        "RELAY_FACTORY_GATEWAY_URL": "https://gateway.factory.test",
        "RELAY_FACTORY_PROXY_KEY": key,
        "RELAY_FACTORY_PROXY_SECRET": "secret-test-planted",
        "RELAY_VALUATION_DATABASE_URL": "postgresql://relay_valuation@127.0.0.1:55432/relay",
        "RELAY_HOLDOUT_FILE": str(vd.definition_600(tmp_path)),
        "RELAY_ARTIFACTS_DIR": str(artifacts),
        "RELAY_DATA_DIR": str(tmp_path / "data"),
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    setup = Setup(tmp_path)

    async def open_stores(settings: TrainSettings, stack: AsyncExitStack) -> train.TrainStores:
        assert not any("factory" in field for field in type(settings).model_fields)
        return train.TrainStores(
            sold_history=setup.sold,
            stackers=setup.stackers,
            comparables=lambda rows, embedder, dims: NumpyComparables(rows, embedder, dims),
        )

    spawned: list[tuple[str, dict[str, str], str | None]] = []

    async def spy_spawn(kind: str, env_: dict[str, str], stack: AsyncExitStack, **kw: Any) -> Any:
        spawned.append((kind, dict(env_), read_latest(artifacts)))
        deps = ValuationServerDeps(
            specialist=fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
            comparables=NumpyComparables(setup.backing.sold_history, fakes.HashingEmbedder(), 1536),
            classical=fakes.FakeClassicalPricer(),
            k_max=10,
            now=lambda: vd.NOW,
        )
        return await stack.enter_async_context(Client(build_server(deps)))

    built: list[int] = []
    real = httpx2.AsyncClient

    class Spy(real):  # type: ignore[valid-type, misc]
        def __init__(self, *a: Any, **k: Any) -> None:
            built.append(1)
            super().__init__(*a, **k)

    monkeypatch.setattr(httpx2, "AsyncClient", Spy)
    monkeypatch.setattr(train, "open_stores", open_stores)
    monkeypatch.setattr(common, "spawn_mcp", spy_spawn)
    code = await asyncio.to_thread(train.main, ["--sample", "5"])
    out = capsys.readouterr()
    assert code in (0, 1)
    assert len(spawned) == 1 and spawned[0][0] == "valuation"
    assert spawned[0][2] is not None  # the artifact and latest.json were written before the spawn
    assert spawned[0][1]["RELAY_FACTORY_PROXY_KEY"] == key
    assert not built  # no httpx2 client in the train process
    assert key not in out.out and key not in out.err and key not in caplog.text
    assert "gateway spend is outside Relay budgets" in out.out
    for line in json.dumps(spawned[0][1]).split():
        assert "RELAY_ANTHROPIC" not in line and "SLACK" not in line


def test_s02_ac7_train_usage_and_missing_keys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert train.main(["--sample", "0"]) == 2
    assert train.main(["--bogus"]) == 2
    monkeypatch.setenv("RELAY_MODEL_PROVIDER", "litellm")
    assert train.main([]) == 1
    assert "RELAY_OPENAI_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("RELAY_OPENAI_API_KEY", "sk-test-planted")
    assert train.main([]) == 1
    assert "RELAY_ANTHROPIC_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("RELAY_MODEL_PROVIDER", "fake")
    monkeypatch.setenv("RELAY_HOLDOUT_FILE", "/nonexistent/holdout.json")
    assert train.main([]) == 1
