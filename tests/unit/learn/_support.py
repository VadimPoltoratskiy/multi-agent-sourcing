"""Builders shared by the learn tests (underscore module: not collected).

Integration files load this module by path (TEST-01: no relative imports across test trees).
"""

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay_sourcing.adapters import fakes
from relay_sourcing.domain import models as m

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
SOURCE = "feed:demo-deals"


def _load(name: str, relative: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


APPROVAL = _load("learn_approval_support", "tests/unit/approval/_support.py")
VALUATION = _load("learn_valuation_data", "tests/unit/valuation/valuation_data.py")
RUN = APPROVAL.RUN


def opportunity(n: int = 1, **kwargs: Any) -> m.Opportunity:
    result: m.Opportunity = APPROVAL.make_opportunity(n, **kwargs)
    return result


def decision(
    offer_id: str,
    action: m.DecisionAction = "approve",
    *,
    via: m.Via = "console",
    quantity: int | None = None,
    reason: str | None = None,
    at: datetime = NOW,
) -> m.Decision:
    buyer = {"system": "system:expiry", "demo": "system:demo"}.get(via, "b-anna")
    if reason is None and action in ("reject", "expired"):
        reason = "not now" if action == "reject" else "effective expiry passed"
    return m.Decision(
        offer_id=offer_id,
        buyer_id=buyer,
        action=action,
        quantity=quantity if action == "edit" else None,
        reason=reason,
        decided_at=at,
        via=via,
    )


def learn_row(
    opp: m.Opportunity,
    dec: m.Decision,
    *,
    draft_po: bool | None = None,
    run_id: str = RUN,
) -> m.LearnRow:
    quantity = opp.offer.quantity if dec.action == "approve" else dec.quantity
    return m.LearnRow(
        offer_id=opp.offer.offer_id,
        run_id=run_id,  # type: ignore[arg-type]
        source=SOURCE,
        category=opp.category,
        rank=opp.rank_position,
        offer_price=opp.offer.price,
        offer_quantity=opp.offer.quantity,
        first_seen_at=NOW,
        card_posted_at=NOW,
        action=dec.action,
        via=dec.via,
        reason=dec.reason,
        decided_at=dec.decided_at,
        decided_quantity=quantity,
        draft_po=dec.action in ("approve", "edit") if draft_po is None else draft_po,
        blended=opp.valuation.blended,
        specialist=opp.valuation.specialist,
        rag=opp.valuation.rag,
        classical=opp.valuation.classical,
        spread=opp.valuation.spread,
        stacker_version=opp.valuation.stacker_version,
        expected_margin_per_unit=opp.margin.expected_margin,
        critic_status=opp.critic.status,
        critic_flags=tuple(f.flag for f in opp.critic.flags),
        recorded_at=NOW,
    )


def run_outcome(run_id: str = RUN, *, surfaced: int = 1) -> m.RunOutcome:
    return m.RunOutcome(
        run_id=run_id,  # type: ignore[arg-type]
        source=SOURCE,
        route="approvals",
        offers_seen=3,
        new_offers=3,
        dropped_by_rule={"min_margin": 1},
        surfaced=surfaced,
        approved=1,
        edited=0,
        rejected=0,
        expired=0,
        draft_pos=1,
        tokens=100,
        cost_usd=Decimal("0.001234"),
        steps=9,
        completed_at=NOW,
    )


def sale(
    offer_id: str,
    *,
    price: str = "205.00",
    sold: int = 9,
    returned: int = 1,
    at: datetime | None = None,
    origin: str = "import",
    batch: str = "sales-2026-12-17-01",
) -> m.RealisedSale:
    return m.RealisedSale(
        offer_id=offer_id,
        sold_at=at or NOW + timedelta(days=10),
        units_sold=sold,
        units_returned=returned,
        unit_sale_price=Decimal(price),
        origin=origin,  # type: ignore[arg-type]
        imported_at=NOW + timedelta(days=11),
        batch_id=batch,
    )


def window(days: int = 400) -> m.Window:
    return m.Window(start=NOW - timedelta(days=days), end=NOW + timedelta(days=days))


async def seed_fake_pipeline(
    backing: fakes.InMemoryBacking,
    opp: m.Opportunity,
    dec: m.Decision | None,
    *,
    draft_po: bool | None = None,
) -> None:
    """Offer, opportunity, card, decision and draft PO as the approval phase leaves them."""
    store = fakes.InMemoryOfferStore(backing)
    await store.record_offers(opp.run_id, [opp.offer], NOW)
    await store.record_opportunity(opp, NOW)
    backing.cards[opp.offer.offer_id] = m.ApprovalCard(
        offer_id=opp.offer.offer_id,
        run_id=opp.run_id,
        thread_id=opp.run_id,
        category=opp.category,
        channel="C-TEST",
        message_ts="1766000000.000100",
        posted_at=NOW,
        effective_expires_at=NOW + timedelta(hours=24),
        status="decided" if dec else "pending",
        offer_quantity=opp.offer.quantity,
        unit_price=opp.offer.price,
        unit_shipping=opp.offer.shipping or Decimal(0),
    )
    if dec is not None:
        backing.decisions[opp.offer.offer_id] = dec
    wants_po = (
        (dec is not None and dec.action in ("approve", "edit")) if draft_po is None else draft_po
    )
    if wants_po:
        quantity = dec.quantity if dec is not None and dec.quantity else opp.offer.quantity
        backing.draft_pos[opp.offer.offer_id] = m.DraftPO(
            offer_id=opp.offer.offer_id,
            po_id="DPO-" + opp.offer.offer_id[:12],
            buyer_id="b-anna",
            decision_action="edit" if dec is not None and dec.action == "edit" else "approve",
            quantity=quantity,
            unit_price=opp.offer.price,
            unit_shipping=opp.offer.shipping or Decimal(0),
            po_value=opp.offer.price * quantity,
            landed_cost=(opp.offer.price + (opp.offer.shipping or 0)) * quantity,
            category=opp.category,
            source=SOURCE,  # type: ignore[arg-type]
            url=opp.offer.url,
            status="draft",
            created_at=NOW,
        )


class Env:
    """A started graph (N opportunities), its ops client spy and a resume runtime."""

    def __init__(self, harness: Any, ops: Any) -> None:
        from relay_sourcing.bootstrap import resume

        a = APPROVAL
        self.h = harness
        self.ops = ops
        self.backing = harness.backing
        self.clock = a.MutableClock()
        self.lock = a.LockSpy()
        self.graph = a.GraphSpy(harness.graph, self.lock)
        self.rt = a.make_rt(harness, clock=self.clock, lock=self.lock, graph=self.graph)
        self.path = resume.make_decision_path(self.rt)
        self.ids = [o.offer.offer_id for o in harness.opportunities]


async def start_env(backing: fakes.InMemoryBacking, client: Any, **kwargs: Any) -> Env:
    ops = APPROVAL.RecordingOpsClient(client)
    harness = await APPROVAL.build_harness(ops, backing, **kwargs)
    await harness.start()
    return Env(harness, ops)


async def seed_pg_pipeline(pool: Any, opp: m.Opportunity, dec: m.Decision | None) -> None:
    """The same rows on Postgres (offer, opportunity, card, decision, draft PO)."""
    from relay_sourcing.adapters.postgres.offers import PostgresOfferStore

    offers = PostgresOfferStore(pool)
    await offers.record_offers(opp.run_id, [opp.offer], NOW)
    await offers.record_opportunity(opp, NOW)
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO approval_cards (offer_id, run_id, thread_id, category, channel, "
            "message_ts, posted_at, effective_expires_at, status) "
            "VALUES (%s, %s, %s, %s, 'C-TEST', '1766000000.000100', %s, %s, 'decided')",
            (
                opp.offer.offer_id,
                opp.run_id,
                opp.run_id,
                opp.category,
                NOW,
                NOW + timedelta(hours=24),
            ),
        )
        if dec is None:
            return
        await conn.execute(
            "INSERT INTO decisions (offer_id, buyer_id, action, quantity, reason, decided_at, "
            "via) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                dec.offer_id,
                dec.buyer_id,
                dec.action,
                dec.quantity,
                dec.reason,
                dec.decided_at,
                dec.via,
            ),
        )
        if dec.action in ("approve", "edit"):
            quantity = dec.quantity or opp.offer.quantity
            await conn.execute(
                "INSERT INTO draft_po (offer_id, po_id, buyer_id, decision_action, quantity, "
                "unit_price, unit_shipping, po_value, landed_cost, category, source, url, "
                "status, created_at) VALUES (%s, %s, %s, %s, %s, %s, 0, 0, 0, %s, %s, %s, "
                "'draft', %s)",
                (
                    dec.offer_id,
                    "DPO-" + dec.offer_id[:12],
                    dec.buyer_id,
                    dec.action,
                    quantity,
                    opp.offer.price,
                    opp.category,
                    SOURCE,
                    opp.offer.url,
                    NOW,
                ),
            )


def module_imports(module: Any) -> set[str]:
    """Every module name a source file imports (AST scan for the no-ops/no-model tests)."""
    import ast

    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
    return names


def definition_bytes(tmp: Path, *, size: int = 600, stacker_tolerance: str | None = None) -> bytes:
    """The frozen holdout definition scaled down for tests (size, resamples and a per-category
    gate floor of 3); written to `tmp/holdout-test.json` so settings can point at it."""
    data: dict[str, Any] = json.loads(VALUATION.FROZEN.read_text())
    data["synth"]["size"] = size
    data["metrics"]["mae_ci"]["resamples"] = 299
    data["metrics"]["mae_ci"]["min_n"] = 3
    if stacker_tolerance is not None:  # the SPEC-02 gate; a loose value lets contrived data pass
        data["metrics"]["stacker_gate"]["tolerance_ratio"] = stacker_tolerance
    path = tmp / "holdout-test.json"
    path.write_text(json.dumps(data, indent=2))
    return path.read_bytes()
