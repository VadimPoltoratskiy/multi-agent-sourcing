"""P06-T3: realised sales import and synthetic generator (S06-AC-5..8, S06-AC-33)."""

import logging
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import sales
from relay_sourcing.bootstrap.sales import SalesDeps, run_sales
from relay_sourcing.domain import models as m
from relay_sourcing.ml import realised_sales as rs

from . import _support as sp

NOW = sp.NOW
LATER = NOW + timedelta(days=30)
HEADER = "offer_id,sold_at,units_sold,units_returned,unit_sale_price"


def draw(candidate: m.SaleCandidate, at: datetime, rng: random.Random) -> Decimal:
    return Decimal(100 + int(rng.random() * 100)).quantize(Decimal("0.01"))


def make_deps(
    backing: fakes.InMemoryBacking, *, now: datetime = LATER, **overrides: Any
) -> SalesDeps:
    values: dict[str, Any] = {
        "learning": fakes.InMemoryLearningStore(backing),
        "now": lambda: now,
        "seed": 7,
        "fees": fakes.demo_fee_table(),
        "draw_price": draw,
        "max_unit_price": Decimal("20000.00"),
        "lag_min_days": 7,
        "lag_max_days": 60,
        "import_max_rows": 100,
        "import_max_bytes": 100_000,
    }
    values.update(overrides)
    return SalesDeps(**values)


async def seed_approved(backing: fakes.InMemoryBacking, count: int) -> list[m.Opportunity]:
    store = fakes.InMemoryLearningStore(backing)
    opps = [sp.opportunity(n) for n in range(1, count + 1)]
    for opp in opps:
        dec = sp.decision(opp.offer.offer_id, "approve")
        await sp.seed_fake_pipeline(backing, opp, dec)
        await store.record_run([sp.learn_row(opp, dec)], sp.run_outcome())
    return opps


def write(tmp_path: Path, *lines: str, header: str = HEADER) -> str:
    path = tmp_path / "sales.csv"
    path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    return str(path)


def line(offer_id: str, **cells: str) -> str:
    row = {
        "sold_at": "2026-12-30T00:00:00Z",
        "units_sold": "10",
        "units_returned": "1",
        "unit_sale_price": "205.00",
    }
    row.update(cells)
    return ",".join([offer_id, *row.values()])


class Out:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, text: str) -> None:
        self.lines.append(text)

    def text(self) -> str:
        return "\n".join(self.lines)


async def test_s06_ac5_realised_sales_join_by_offer_id(
    backing: fakes.InMemoryBacking, tmp_path: Path
) -> None:
    opps = await seed_approved(backing, 2)
    a, b = (o.offer.offer_id for o in opps)
    deps, out = make_deps(backing), Out()
    assert await run_sales(["import", write(tmp_path, line(a))], deps, out) == 0
    assert (
        out.lines[0] == "sales import: batch sales-2027-01-16-01 accepted=1 rejected=0 conflicts=0"
    )
    assert await run_sales(["synth"], deps, out) == 0
    assert out.lines[-1].startswith("sales synth: batch ")
    joined = await deps.learning.realised_joined(sp.window(1000))
    by_id = {j.learn_row.offer_id: j for j in joined}
    assert set(by_id) == {a, b}
    assert by_id[a].realised.origin == "import" and by_id[b].realised.origin == "synthetic"
    for item in joined:
        assert item.learn_row.draft_po and item.learn_row.action == "approve"
        assert item.learn_row.specialist == Decimal("455.00")  # the stored estimates


async def test_s06_ac6_sales_import_rejects_invalid_rows(
    backing: fakes.InMemoryBacking, tmp_path: Path
) -> None:
    (good, rejected_offer_opp) = await seed_approved(backing, 2)
    del rejected_offer_opp
    # A rejected offer and an approve without a draft PO.
    rej = sp.opportunity(3)
    await sp.seed_fake_pipeline(backing, rej, sp.decision(rej.offer.offer_id, "reject"))
    nopo = sp.opportunity(4)
    await sp.seed_fake_pipeline(
        backing, nopo, sp.decision(nopo.offer.offer_id, "approve"), draft_po=False
    )
    ok = good.offer.offer_id
    second = sp.opportunity(2).offer.offer_id
    cases = [
        line(ok),  # valid
        line("f" * 64),  # unknown offer
        line(rej.offer.offer_id),  # rejected offer
        line(nopo.offer.offer_id),  # approve without draft PO
        line(second, unit_sale_price="0"),
        line(second, unit_sale_price="20000.01"),
        line(second, units_sold="13", units_returned="0"),  # above the PO quantity (12)
        line(second, units_sold="8", units_returned="5"),  # sum above the PO quantity
        line(second, sold_at="2026-12-16T00:00:00Z"),  # before the decision
        line(second, sold_at="2027-02-01T00:00:00Z"),  # after the injected clock
        line(second, sold_at="2026-12-30T00:00:00"),  # zone-less
        line(second, unit_sale_price="NaN"),
        line(second, unit_sale_price="1e3"),
        line(second, units_sold="-1"),
    ]
    deps, out = make_deps(backing), Out()
    assert await run_sales(["import", write(tmp_path, *cases)], deps, out) == 0
    assert (
        out.lines[0] == "sales import: batch sales-2027-01-16-01 accepted=1 rejected=13 conflicts=0"
    )
    reasons = out.lines[1].removeprefix("rejected: ").split("; ")
    assert reasons == [
        "row 2 offer_id unknown",
        "row 3 no approve/edit decision with draft PO",
        "row 4 no approve/edit decision with draft PO",
        "row 5 unit_sale_price out of range",
        "row 6 unit_sale_price out of range",
        "row 7 units out of range",
        "row 8 units out of range",
        "row 9 sold_at before decision",
        "row 10 sold_at after now",
        "row 11 invalid value",
        "row 12 invalid value",
        "row 13 invalid value",
        "row 14 invalid value",
    ]
    assert list(backing.realised_sales) == [ok]
    assert "205.00" not in out.text() and "NaN" not in out.text()  # no cell content echoed


async def test_s06_ac6_whole_file_refused(backing: fakes.InMemoryBacking, tmp_path: Path) -> None:
    (opp,) = await seed_approved(backing, 1)
    ok = line(opp.offer.offer_id)
    cases: dict[str, tuple[str, dict[str, Any]]] = {
        "rows": (write(tmp_path, ok, ok, ok), {"import_max_rows": 2}),
        "bytes": (write(tmp_path, ok), {"import_max_bytes": 40}),
        "header": (write(tmp_path, ok, header="offer_id,sold_at,units_sold"), {}),
        "extra": (write(tmp_path, ok, header=HEADER + ",note"), {}),
        "missing": (str(tmp_path / "nope.csv"), {}),
    }
    for name, (path, overrides) in cases.items():
        out = Out()
        deps = make_deps(backing, **overrides)
        assert await run_sales(["import", path], deps, out) == 2, name
        assert not backing.realised_sales and "nothing stored" in out.lines[0], name
    assert await run_sales(["import"], make_deps(backing), Out()) == 2
    assert await run_sales([], make_deps(backing), Out()) == 2
    assert await run_sales(["synth", "--replace"], make_deps(backing), Out()) == 2


async def test_s06_ac7_sales_reimport_conflict(
    backing: fakes.InMemoryBacking, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    opps = await seed_approved(backing, 2)
    a, b = (o.offer.offer_id for o in opps)
    deps = make_deps(backing)
    path = write(tmp_path, line(a), line(b))
    out = Out()
    assert await run_sales(["import", path], deps, out) == 0
    first = dict(backing.realised_sales)
    out = Out()
    assert await run_sales(["import", path], deps, out) == 0
    assert out.lines == [
        "sales import: batch sales-2027-01-16-02 accepted=0 rejected=0 conflicts=2"
    ] or (out.lines[0].endswith("accepted=0 rejected=0 conflicts=2"))
    assert backing.realised_sales == first
    changed = write(tmp_path, line(a, unit_sale_price="333.00"), line(b, unit_sale_price="444.00"))
    out = Out()
    with caplog.at_level(logging.INFO):
        assert await run_sales(["import", changed, "--replace"], deps, out) == 0
    assert out.lines[0].endswith("accepted=2 rejected=0 conflicts=0")
    assert backing.realised_sales[a].unit_sale_price == Decimal("333.00")
    records = [r.getMessage() for r in caplog.records if "realised_sale_replaced" in r.getMessage()]
    assert len(records) == 2
    assert all("previous_batch_id=sales-2027-01-16-01" in r for r in records)
    assert {a, b} == {next(o for o in (a, b) if o in r) for r in records}


def _candidates(count: int, *, category: str = "audio") -> list[m.SaleCandidate]:
    return [
        m.SaleCandidate(
            offer_id=f"{n:064x}",
            source=sp.SOURCE,  # type: ignore[arg-type]
            category=category,  # type: ignore[arg-type]
            brand="unknown",
            condition="used",
            quantity=20,
            decided_at=NOW,
        )
        for n in range(1, count + 1)
    ]


RATES: dict[m.Condition, Decimal] = {c: Decimal("0.10") for c in m.CONDITIONS}  # type: ignore[misc]


def run_synth(candidates: list[m.SaleCandidate], now: datetime = LATER) -> rs.SynthResult:
    return rs.synth_sales(candidates, 7, now, 7, 60, RATES, draw, "sales-2027-01-16-01", now)


def test_s06_ac8_synthetic_sales_seeded_and_independent() -> None:
    candidates = _candidates(5)
    first, second = run_synth(candidates), run_synth(list(reversed(candidates)))
    assert first.rows == second.rows and len(first.rows) + first.skipped_not_due == 5
    assert all(r.origin == "synthetic" for r in first.rows)
    assert all(
        r.units_sold + r.units_returned == 20 and NOW + timedelta(days=7) <= r.sold_at <= LATER
        for r in first.rows
    )
    extra = run_synth([*candidates, *_candidates(6)[5:]])
    assert {
        r.offer_id: r for r in extra.rows if r.offer_id in {c.offer_id for c in candidates}
    } == {r.offer_id: r for r in first.rows}  # adding an offer changes no other offer's row
    other_seed = rs.synth_sales(
        candidates, 8, LATER, 7, 60, RATES, draw, "sales-2027-01-16-01", LATER
    )
    assert other_seed.rows != first.rows


def test_s06_ac8_not_due_and_other_category_counted() -> None:
    early = run_synth(_candidates(4), now=NOW + timedelta(days=8))  # most lags exceed 8 days
    assert early.skipped_not_due > 0 and len(early.rows) + early.skipped_not_due == 4
    other = run_synth(_candidates(3, category="other"))
    assert other.rows == [] and other.skipped_category == 3 and other.skipped_not_due == 0


async def test_s06_ac8_synth_ignores_stored_estimates(backing: fakes.InMemoryBacking) -> None:
    await seed_approved(backing, 3)
    deps = make_deps(backing)
    assert await run_sales(["synth"], deps, Out()) == 0
    first = dict(backing.realised_sales)
    backing.realised_sales.clear()
    for offer_id, (opp, at) in list(backing.opportunities.items()):
        valuation = opp.valuation.model_copy(update={"specialist": Decimal("1.00")})
        backing.opportunities[offer_id] = (opp.model_copy(update={"valuation": valuation}), at)
    for offer_id, row in list(backing.learn_rows.items()):
        backing.learn_rows[offer_id] = row.model_copy(update={"specialist": Decimal("1.00")})
    assert await run_sales(["synth"], deps, Out()) == 0
    assert {
        k: v.model_copy(update={"batch_id": ""}) for k, v in backing.realised_sales.items()
    } == {k: v.model_copy(update={"batch_id": ""}) for k, v in first.items()}
    assert first
    out = Out()
    assert await run_sales(["synth"], deps, out) == 0  # everything sold: nothing left
    assert "generated=0" in out.lines[0] and "seed=7" in out.lines[0]


async def test_s06_ac33_sales_no_ops_calls(backing: fakes.InMemoryBacking, tmp_path: Path) -> None:
    opps = await seed_approved(backing, 1)
    spy = fakes.SpyOpsClient(backing, now=lambda: NOW)
    deps = make_deps(backing)
    await run_sales(["import", write(tmp_path, line(opps[0].offer.offer_id))], deps, Out())
    await run_sales(["synth"], deps, Out())
    assert spy.calls == [] and backing.draft_pos.keys() == {opps[0].offer.offer_id}
    imported = sp.module_imports(sales)
    banned = (
        "adapters.mcp_ops",
        "adapters.slack_app",
        "adapters.slack_cards",
        "adapters.console_slack",
        "mcp_servers.ops",
    )
    assert not [i for i in imported if any(i.endswith(b) for b in banned)]
    assert datetime(2026, 1, 1, tzinfo=UTC) < NOW
