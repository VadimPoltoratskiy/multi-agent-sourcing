"""P06-T4: `relay refit` (S06-AC-9, 11..14, 33) over the P00 fakes and a 600-row history."""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.pgvector_comparables import NumpyComparables
from relay_sourcing.bootstrap import refit
from relay_sourcing.bootstrap.refit import RefitDeps, run_refit
from relay_sourcing.config import load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import GLOBAL_KEY, seeded_specialist_price, stacker_version_id
from relay_sourcing.ml import eval_valuation as ev
from relay_sourcing.ml import refit as ml
from relay_sourcing.ml.eval_valuation import EstimatorPorts

from . import _support as sp

NOW = sp.NOW
VAL = sp.VALUATION
D = Decimal


class Spy(fakes.InMemoryStackerStore):
    """Counts `save` calls and can fail `activate` once (a crash between save and activate)."""

    def __init__(self, backing: fakes.InMemoryBacking) -> None:
        super().__init__(backing)
        self.saves = 0
        self.crash_activate = False

    async def save(self, version: m.StackerVersion) -> bool:
        self.saves += 1
        return await super().save(version)

    async def activate(self, version: str, actor: str, reason: str, now: Any) -> m.StackerVersion:
        if self.crash_activate:
            self.crash_activate = False
            raise m.StoreUnavailable("stacker")
        return await super().activate(version, actor, reason, now)


class Rig:
    def __init__(self, tmp: Path, **overrides: Any) -> None:
        self.backing = fakes.InMemoryBacking()
        self.backing.sold_history = VAL.synth_600()
        self.stackers = Spy(self.backing)
        self.learning = fakes.InMemoryLearningStore(self.backing)
        self.lines: list[str] = []
        values: dict[str, Any] = {
            "stackers": self.stackers,
            "learning": self.learning,
            "sold_history": fakes.InMemorySoldHistoryStore(self.backing),
            "ports": self.ports,
            "now": lambda: NOW + timedelta(days=60),
            "actor": "os:tester",
            "definition_bytes": sp.definition_bytes(tmp, stacker_tolerance="10"),
            "categories": load_categories(sp.ROOT / "config" / "categories.yaml"),
            "min_rows": 50,
            "tolerance_ratio": D("0.02"),
            "eval_min_n": 3,
            "stacker_min_n": 5,
            "k": 5,
            "est_max_ratio": D("3.0"),
            "rag_max_tokens": 1024,
            "max_cost_usd": D(10),
            "seed": 7,
        }
        values.update(overrides)
        self.deps = RefitDeps(**values)

    @asynccontextmanager
    async def ports(self, rows: Sequence[m.SoldHistoryRow]) -> AsyncIterator[EstimatorPorts]:
        embedder = fakes.HashingEmbedder()
        yield EstimatorPorts(
            comparables=NumpyComparables(rows, embedder, 1536),
            specialist=fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
            classical=fakes.FakeClassicalPricer(),
            chat=fakes.FakeChat(),
        )

    async def run(self, *argv: str) -> int:
        self.lines.clear()
        return await run_refit(list(argv), self.deps, self.lines.append)

    def versions(self) -> Any:
        return self.backing.stacker_versions

    async def seed_realised(
        self,
        count: int,
        *,
        category: str = "audio",
        price: Callable[[m.LearnRow, int], Decimal],
        first_index: int = 1,
        estimates: tuple[str, str, str] = ("100.00", "130.00", "70.00"),
    ) -> list[str]:
        """`count` approved offers with a stored valuation and a realised sale (oldest first)."""
        ids: list[str] = []
        for i in range(count):
            n = first_index + i
            opp = sp.opportunity(n, category=category)
            dec = sp.decision(opp.offer.offer_id, "approve")
            row = sp.learn_row(opp, dec).model_copy(
                update={
                    "specialist": D(estimates[0]),
                    "rag": D(estimates[1]),
                    "classical": D(estimates[2]),
                    "blended": D(estimates[0]),
                    "spread": D(estimates[1]) - D(estimates[2]),
                }
            )
            await sp.seed_fake_pipeline(self.backing, opp, dec)
            self.backing.learn_rows[opp.offer.offer_id] = row
            sale = sp.sale(
                opp.offer.offer_id,
                price=f"{price(row, i):.2f}",
                at=NOW + timedelta(hours=1 + n),
                origin="synthetic",
            )
            self.backing.realised_sales[opp.offer.offer_id] = sale
            ids.append(opp.offer.offer_id)
        return ids


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def stored(rig: Rig) -> list[m.StackerVersion]:
    return [v for v in rig.versions().values() if v.stacker_version != m.V0_EQUAL]


def active(rig: Rig) -> str:
    return next(v.stacker_version for v in rig.versions().values() if v.status == "active")


async def test_s06_ac9_refit_creates_new_version(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)  # the specialist is exact
    assert await rig.run() == 0, rig.lines
    (version,) = stored(rig)
    assert version.status == "active" and version.rows is not None
    assert version.rows.realised == 40 and version.rows.per_category["audio"] >= 40
    assert version.realised_sales_hash is not None and version.realised_sales_hash.startswith(
        "sha256:"
    )
    assert version.stacker_version.startswith("stk-") and len(version.stacker_version) == 16
    base = rig.versions()[m.V0_EQUAL].weights[GLOBAL_KEY].specialist
    assert any(w.specialist > base for w in version.weights.values())  # the realised rows told
    assert version.weights[GLOBAL_KEY].specialist > base
    assert set(version.fallback_categories).isdisjoint(set(version.weights) - {GLOBAL_KEY})
    assert {"cameras", "tablets_ereaders"} <= set(version.fallback_categories)  # n < min_n (5)
    recomputed = stacker_version_id(
        version.weights,
        version.rows.per_category,
        version.min_n or 0,
        version.holdout_definition_hash,
        version.sold_history_hash,
        version.realised_sales_hash,
        version.classical_model_version or "",
    )
    assert recomputed == version.stacker_version
    assert rig.lines[0].startswith(f"refit: fitted {version.stacker_version} rows=")
    assert "realised=40" in rig.lines[0] and rig.lines[1].endswith("PASS")
    assert rig.lines[2] == f"activated {version.stacker_version} (previous v0-equal)"
    (record,) = rig.backing.activations
    assert (record.kind, record.actor, record.to_version) == (
        "refit",
        "os:tester",
        version.stacker_version,
    )
    assert record.from_version == "v0-equal"


async def test_s06_ac9_gate_rows_stay_out_of_the_fit() -> None:
    def joined(n: int, day: int) -> m.JoinedRow:
        opp = sp.opportunity(n)
        dec = sp.decision(opp.offer.offer_id)
        return m.JoinedRow(
            learn_row=sp.learn_row(opp, dec),
            realised=sp.sale(opp.offer.offer_id, at=NOW + timedelta(days=day)),
            margin=opp.margin,
        )

    rows = [joined(n, n) for n in range(1, 11)]
    split = ml.training_rows([], list(reversed(rows)))
    assert [r.item_id for r in split.gate_rows] == [
        rows[8].learn_row.offer_id,
        rows[9].learn_row.offer_id,
    ]
    assert len(split.realised_fit) == 8 and len(split.fit_rows) == 8
    assert ml.realised_sales_hash([]) is None
    assert ml.realised_sales_hash(rows) == ml.realised_sales_hash(list(reversed(rows)))


async def test_s06_ac11_refit_gate_failure_keeps_active(rig: Rig) -> None:
    worse = VAL.stacker_version(1, status="fitted").model_copy(
        update={"weights": {GLOBAL_KEY: VAL.weights("0", "0", "1")}}
    )
    await rig.stackers.save(worse)
    await rig.stackers.activate(worse.stacker_version, "os:t", "classical only", NOW)
    rig.backing.activations.append(
        m.ActivationRecord(
            activated_at=NOW,
            from_version="v0-equal",
            to_version=worse.stacker_version,
            kind="rollback",
            actor="os:t",
            reason="seed",
        )
    )
    # Oldest 400: the specialist is exact (the fit learns it); newest 100 (the gate): classical is.
    big = ("1000.00", "1500.00", "500.00")
    await rig.seed_realised(400, price=lambda row, i: row.specialist, estimates=big)
    await rig.seed_realised(100, price=lambda row, i: row.classical, first_index=401, estimates=big)
    before = active(rig)
    assert await rig.run() == 1
    assert "FAIL" in rig.lines[1]
    assert active(rig) == before == worse.stacker_version
    (rejected,) = [v for v in stored(rig) if v.stacker_version != worse.stacker_version]
    assert rejected.status == "rejected" and rejected.gate is not None and not rejected.gate.passed
    assert len(rig.backing.activations) == 1  # no activation record for a rejected version


async def test_s06_ac12_refit_no_change(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run() == 0
    (version,) = stored(rig)
    count = len(rig.versions())
    assert await rig.run() == 0
    assert rig.lines == [f"no change {version.stacker_version} active"]
    assert len(rig.versions()) == count and len(rig.backing.activations) == 1


async def test_s06_ac12_refit_no_change_on_leftover_fitted(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    rig.stackers.crash_activate = True  # the process dies between save and activate
    assert await rig.run() == 1
    (version,) = stored(rig)
    assert version.status == "fitted" and active(rig) == m.V0_EQUAL
    assert await rig.run() == 0
    assert rig.lines == [f"no change {version.stacker_version} fitted"]
    assert len(stored(rig)) == 1


async def test_s06_ac12_dry_run_stores_nothing(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run("--dry-run") == 0
    assert stored(rig) == [] and rig.stackers.saves == 0 and rig.backing.activations == []
    assert rig.lines[0].startswith("refit: fitted ") and rig.lines[1].endswith("PASS")


async def test_s06_ac13_rollback_activation_record(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run() == 0
    (version,) = stored(rig)
    assert await rig.run("--activate", m.V0_EQUAL, "--reason", "test") == 0
    assert active(rig) == m.V0_EQUAL
    last = rig.backing.activations[-1]
    assert (last.kind, last.actor, last.reason) == ("rollback", "os:tester", "test")
    assert (last.from_version, last.to_version) == (version.stacker_version, m.V0_EQUAL)
    assert last.activated_at == NOW + timedelta(days=60)
    # Back to the refit version: superseded versions roll back too.
    assert await rig.run("--activate", version.stacker_version, "--reason", "again") == 0
    assert active(rig) == version.stacker_version
    # A missing reason or an unknown version changes nothing.
    count = len(rig.backing.activations)
    assert await rig.run("--activate", m.V0_EQUAL) == 2
    assert await rig.run("--activate", "stk-ffffffffffff", "--reason", "x") == 2
    assert len(rig.backing.activations) == count and active(rig) == version.stacker_version


async def test_s06_ac13_rejected_needs_force(rig: Rig) -> None:
    rejected = VAL.stacker_version(2, status="rejected")
    await rig.stackers.save(rejected)
    assert await rig.run("--activate", rejected.stacker_version, "--reason", "why") == 2
    assert active(rig) == m.V0_EQUAL and rig.backing.activations == []
    assert await rig.run("--activate", rejected.stacker_version, "--reason", "why", "--force") == 0
    assert active(rig) == rejected.stacker_version
    assert rig.backing.activations[-1].kind == "forced"


async def test_s06_ac13_activate_leftover_fitted_after_gate(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    rig.stackers.crash_activate = True
    assert await rig.run() == 1
    (version,) = stored(rig)
    assert await rig.run("--activate", version.stacker_version, "--reason", "finish") == 0
    assert active(rig) == version.stacker_version
    assert rig.backing.activations[-1].kind == "refit"


async def test_s06_ac13_reconciles_missing_record(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run() == 0
    (version,) = stored(rig)
    await rig.stackers.activate(m.V0_EQUAL, "os:t", "crash before the record", NOW)  # no record
    assert len(rig.backing.activations) == 1
    assert await rig.run("--list") == 0
    assert len(rig.backing.activations) == 2
    record = rig.backing.activations[-1]
    assert (record.kind, record.actor) == ("reconciled", "system:refit")
    assert (record.from_version, record.to_version) == (version.stacker_version, m.V0_EQUAL)
    assert record.reason == "reconciled: activation without record"
    assert any(version.stacker_version in line and "superseded" in line for line in rig.lines)
    assert await rig.run("--list") == 0
    assert len(rig.backing.activations) == 2  # a second --list appends none


async def test_s06_ac14_refit_failure_leaves_active(rig: Rig) -> None:
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    rig.stackers.crash_activate = True
    assert await rig.run() == 1
    assert "failed (StoreUnavailable)" in rig.lines[-1] and active(rig) == m.V0_EQUAL
    assert rig.backing.activations == []


async def test_s06_ac14_refit_failure_too_few_rows(tmp_path: Path) -> None:
    rig = Rig(tmp_path, min_rows=500)
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run() == 1
    assert "fewer than 500 training rows" in rig.lines[0]
    assert rig.stackers.saves == 0 and active(rig) == m.V0_EQUAL


async def test_s06_ac14_refit_failure_store_unavailable(rig: Rig) -> None:
    rig.backing.fail("learning", "record_run", m.StoreUnavailable("learning"))
    rig.stackers.crash_activate = False

    class Down(fakes.InMemorySoldHistoryStore):
        async def read(self, sold_from: Any, sold_before: Any) -> Any:
            raise m.StoreUnavailable("sold_history")

    rig.deps = RefitDeps(**{**rig.deps.__dict__, "sold_history": Down(rig.backing)})
    assert await rig.run() == 1
    assert rig.stackers.saves == 0 and active(rig) == m.V0_EQUAL


async def test_s06_ac33_refit_no_ops_calls(rig: Rig) -> None:
    spy = fakes.SpyOpsClient(rig.backing, now=lambda: NOW)
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run() == 0
    assert spy.calls == []
    imported = sp.module_imports(refit)
    banned = ("adapters.mcp_ops", "adapters.slack_app", "adapters.slack_cards", "mcp_servers.ops")
    assert not [i for i in imported if any(i.endswith(b) for b in banned)]
    assert not [i for i in imported if i.endswith("console_slack")]


async def test_s06_ac9_definition_gate_helper_matches_p02(rig: Rig) -> None:
    """The refit's pruning is P02's `evaluate_with_fallbacks` (Amendment W1-1)."""
    assert ev.evaluate_with_fallbacks is refit.evaluate_with_fallbacks


def with_tolerance(rig: Rig, tmp: Path, tolerance: str) -> None:
    rig.deps = RefitDeps(
        **{
            **rig.deps.__dict__,
            "definition_bytes": sp.definition_bytes(tmp, stacker_tolerance=tolerance),
        }
    )


async def test_s06_ac12_prune_is_stable_across_runs(tmp_path: Path) -> None:
    """W3-2 / W4-1: fallbacks come only from the out-of-fold check on the fit rows, never from
    the active version or the holdout, so run 2 on unchanged data is a no-op."""
    rig = Rig(tmp_path)
    with_tolerance(rig, tmp_path, "0.2")
    # realised audio prices alternate between the specialist's and the RAG estimate: any blend
    # loses to the best single estimator row by row, so audio fails out of fold
    await rig.seed_realised(40, price=lambda row, i: row.specialist if i % 2 == 0 else row.rag)
    assert await rig.run() == 0, rig.lines
    (first,) = stored(rig)
    reasons = (first.metrics or {})["fallback_reasons"]
    assert reasons.get("audio") == "gate_failed", reasons
    assert await rig.run() == 0
    assert rig.lines == [f"no change {first.stacker_version} active"]
    assert [v.stacker_version for v in stored(rig)] == [first.stacker_version]


async def test_s06_ac11_spec02_overall_gate_failure_rejects(tmp_path: Path) -> None:
    """Passing the paired gate against the active version is not enough (W3-2)."""
    rig = Rig(tmp_path)
    with_tolerance(rig, tmp_path, "0.02")  # the frozen SPEC-02 tolerance
    await rig.seed_realised(50, price=lambda row, i: row.specialist)
    assert await rig.run() == 1
    assert any("PASS" in line and "vs active" in line for line in rig.lines)  # active gate passes
    assert any("SPEC-02 overall gate on the frozen holdout" in line for line in rig.lines)
    (rejected,) = stored(rig)
    assert rejected.status == "rejected" and active(rig) == m.V0_EQUAL
    assert rejected.gate is not None and not rejected.gate.passed
