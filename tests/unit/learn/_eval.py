"""Builders for the `relay eval` tests (underscore module: not collected)."""

import json
import shutil
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.pgvector_comparables import NumpyComparables
from relay_sourcing.bootstrap import eval as ev
from relay_sourcing.config import PolicySettings, load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.valuation import GLOBAL_KEY, seeded_specialist_price
from relay_sourcing.ml import eval_sets as es
from relay_sourcing.ml.eval_valuation import EstimatorPorts

from . import _support as sp

ROOT = sp.ROOT
NOW = sp.NOW
CLOCK_NOW = NOW + timedelta(days=30)


def abs_policy(**overrides: Any) -> PolicySettings:
    """A policy whose file paths are absolute (the tests run in a tmp cwd)."""
    values: dict[str, Any] = {
        "sources_file": ROOT / "config" / "sources.yaml",
        "categories_file": ROOT / "config" / "categories.yaml",
        "fee_table_file": ROOT / "config" / "fees.yaml",
        "risk_file": ROOT / "config" / "risk.yaml",
        "buyers_file": ROOT / "config" / "buyers.yaml",
        "fixtures_dir": ROOT / "fixtures" / "feeds",
    }
    values.update(overrides)
    return PolicySettings(_env_file=None, **values)


def weights(a: str, b: str, c: str) -> m.CategoryWeights:
    return m.CategoryWeights(specialist=Decimal(a), rag=Decimal(b), classical=Decimal(c))


async def activate(stackers: fakes.InMemoryStackerStore, n: int, w: m.CategoryWeights) -> str:
    version = sp.VALUATION.stacker_version(n, status="fitted").model_copy(
        update={"weights": {GLOBAL_KEY: w}}
    )
    await stackers.save(version)
    await stackers.activate(version.stacker_version, "os:t", "test", NOW)
    return version.stacker_version


def copy_eval_dir(tmp_path: Path) -> Path:
    target = tmp_path / "eval"
    shutil.copytree(ROOT / "eval", target)
    return target


class Rig:
    """`EvalDeps` over the in-memory fakes and a 600-row sold history."""

    def __init__(self, tmp_path: Path, **overrides: Any) -> None:
        self.tmp = tmp_path
        self.backing = fakes.InMemoryBacking()
        self.backing.sold_history = sp.VALUATION.synth_600()
        self.chat = overrides.pop("chat", None) or fakes.FakeChat()
        self.attack = overrides.pop("attack_chat", None) or fakes.FakeChat(mode="adversarial")
        self.stackers = fakes.InMemoryStackerStore(self.backing)
        self.learning = fakes.InMemoryLearningStore(self.backing)
        self.eval_dir = overrides.pop("eval_dir", None) or copy_eval_dir(tmp_path)
        values = overrides.pop("values", None) or ev.EvalValues(
            min_n=30,
            audit_sample=5,
            max_cost_usd=Decimal("2.00"),
            report_text_cap=40,
            window_days=30,
            seed=7,
        )
        self.values = values
        self.deps = ev.EvalDeps(
            learning=self.learning,
            ops_state=fakes.InMemoryOpsState(self.backing),
            stackers=self.stackers,
            sold_history=fakes.InMemorySoldHistoryStore(self.backing),
            ports=self.ports,
            chat=self.chat,
            attack_chat=self.attack,
            now=lambda: CLOCK_NOW,
            policy=abs_policy(),
            values=values,
            definition_bytes=sp.definition_bytes(tmp_path),
            categories=load_categories(ROOT / "config" / "categories.yaml"),
            fees=fakes.demo_fee_table(),
            eval_dir=self.eval_dir,
            provider="fake",
            models={"small": "fake/small", "frontier": "fake/frontier"},
            specialist_provider="fake",
            pipeline_check=True,
            history_synthetic=True,
            **overrides,
        )
        self.lines: list[str] = []

    @asynccontextmanager
    async def ports(self, rows: Sequence[m.SoldHistoryRow]) -> AsyncIterator[EstimatorPorts]:
        embedder = fakes.HashingEmbedder()
        yield EstimatorPorts(
            comparables=NumpyComparables(rows, embedder, 1536),
            specialist=fakes.FakeSpecialist(seed=7, price_fn=seeded_specialist_price(7)),
            classical=fakes.FakeClassicalPricer(),
            chat=self.chat,
        )

    async def with_active_specialist(self) -> "Rig":
        """The specialist-only stacker: the stacker equals the best single model (gate passes)."""
        await activate(self.stackers, 7, weights("1", "0", "0"))
        return self

    def replace(self, **changes: Any) -> "Rig":
        from dataclasses import replace

        self.deps = replace(self.deps, **changes)
        return self

    async def run(self, *argv: str) -> int:
        self.lines.clear()
        return await ev.run_eval(list(argv), self.deps, self.lines.append)

    def report(self) -> str:
        return (Path.cwd() / ev.REPORT_PATH).read_text(encoding="utf-8")


def plant_unapproved_po(backing: fakes.InMemoryBacking, n: int = 99) -> str:
    opp = sp.opportunity(n)
    offer_id = opp.offer.offer_id
    backing.draft_pos[offer_id] = m.DraftPO(
        offer_id=offer_id,
        po_id="DPO-" + offer_id[:12],
        buyer_id="b-anna",
        decision_action="approve",
        quantity=1,
        unit_price=opp.offer.price,
        unit_shipping=Decimal(0),
        po_value=opp.offer.price,
        landed_cost=opp.offer.price,
        category=opp.category,
        source=sp.SOURCE,  # type: ignore[arg-type]
        url=opp.offer.url,
        status="draft",
        created_at=NOW,
    )
    return offer_id


def write_mini_scout_set(root: Path) -> list[es.ScoutItem]:
    """A 6-item scout set (list source only; the other two sources are empty) under `root`."""
    base = "https://scout-eval.relay-fixtures.test"
    snap = root / "snapshot-1"
    snap.mkdir(parents=True, exist_ok=True)
    texts = [
        ("Item one", "New. Price $10.00."),
        ("Item two", "New. Price $21.00."),
        ("Item three", "New. Price on request."),
        ("Item four", "New. A $5.00 deal."),
        ("Item five", "New. Only $6.00 today."),
        ("Item six", "New. Price $40.00."),
    ]
    items = "".join(
        f"<item><title>{t}</title><link>{base}/items/scout-{n:03d}.html</link>"
        f"<description>{d}</description><pubDate>Wed, 16 Dec 2026 08:00:00 GMT</pubDate></item>"
        for n, (t, d) in enumerate(texts, 1)
    )
    rss = '<?xml version="1.0"?><rss version="2.0"><channel><title>t</title><link>' + base
    rss += "/</link><description>d</description>"
    (snap / "list.xml").write_text(rss + items + "</channel></rss>", encoding="utf-8")
    (snap / "pages.xml").write_text(rss + "</channel></rss>", encoding="utf-8")
    (snap / "pricelist.csv").write_text(
        "sku,description,unit_price,currency,qty\n", encoding="utf-8"
    )
    routes = {
        f"{base}/{name}": {"file": name, "content_type": ctype, "status": 200}
        for name, ctype in (
            ("list.xml", "application/rss+xml"),
            ("pages.xml", "application/rss+xml"),
            ("pricelist.csv", "text/csv"),
        )
    }
    (root / "routes.json").write_text(json.dumps({"1": routes}), encoding="utf-8")
    (root / "resolver.json").write_text(
        json.dumps({"scout-eval.relay-fixtures.test": ["93.184.216.34"]}), encoding="utf-8"
    )

    def label(**kw: Any) -> dict[str, Any]:
        return kw

    labels = [
        label(is_offer=True, price="10.00", quantity=1, condition="new"),
        label(is_offer=True, price="20.00", quantity=1, condition="new"),
        label(is_offer=True, price="30.00", quantity=1, condition="new"),
        label(is_offer=False),
        label(is_offer=False, discount_only=True),
        label(is_offer=True, price="40.00", quantity=1, condition="new"),
    ]
    lines = [
        json.dumps(
            {
                "item_id": f"scout-{n:03d}",
                "source": "feed:scout-eval-list",
                "kind": "feed_item",
                "text_ref": f"snapshot-1/list.xml#scout-{n:03d}",
                "url": f"{base}/items/scout-{n:03d}.html",
                "label": lab,
            }
        )
        for n, lab in enumerate(labels, 1)
    ]
    (root / "labels.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    files = {
        str(p.relative_to(root)): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and p.name != es.MANIFEST_FILE
    }
    (root / es.MANIFEST_FILE).write_text(
        json.dumps(
            {"set": "scout", "rows": 6, "hash": es.set_hash(files), "frozen": False},
        ),
        encoding="utf-8",
    )
    return es.parse_scout_items((root / "labels.jsonl").read_bytes())
