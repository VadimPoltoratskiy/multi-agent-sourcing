"""P02-T3: seeded synthetic sold history and `run_synth` (S02-AC-1)."""

import random
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import synth
from relay_sourcing.domain.models import offline_allowance
from relay_sourcing.domain.valuation import SYNTH_CATEGORIES, reference_price
from relay_sourcing.ml import synth_sold_history as ssh
from relay_sourcing.ml.eval_valuation import HoldoutDefinition

from . import valuation_data as vd

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def _allowance(tokens: int = 10**12, cost: str = "10") -> Any:
    return offline_allowance("synth", NOW, max_tokens=tokens, max_cost_usd=Decimal(cost))


def _definition(tmp_path: Any, seed: int = 7) -> HoldoutDefinition:
    definition, _ = vd.load_600(tmp_path)
    if seed == 7:
        return definition
    return definition.model_copy(
        update={"synth": definition.synth.model_copy(update={"seed": seed})}
    )


def test_s02_ac1_generate_is_byte_identical(tmp_path: Any) -> None:
    definition = _definition(tmp_path)
    first, second = ssh.generate(definition), ssh.generate(definition)
    assert len(first) == 600
    assert ssh.canonical_lines(first) == ssh.canonical_lines(second)
    assert ssh.content_hash(first) == ssh.content_hash(second)
    other = ssh.generate(_definition(tmp_path, seed=8))
    assert ssh.content_hash(other) != ssh.content_hash(first)
    assert {r.category for r in first} == set(SYNTH_CATEGORIES) and len(SYNTH_CATEGORIES) == 14
    assert "other" not in {r.category for r in first}
    assert [r.sold_id for r in first[:2]] == ["sh-0000001", "sh-0000002"]
    assert all(
        r.sold_price > 0 and r.sold_price == r.sold_price.quantize(Decimal("0.01")) for r in first
    )
    start, end = ssh.window(definition)
    assert all(start <= r.sold_at <= end and r.sold_at.microsecond == 0 for r in first)
    assert sum(r.release_year is None for r in first) > 0


def test_s02_ac1_hash_ignores_embeddings_and_row_order(tmp_path: Any) -> None:
    rows = ssh.generate(_definition(tmp_path))
    stored = [ssh.to_sold_history_row(r, [0.0] * 1536, "any/model") for r in reversed(rows)]
    assert ssh.content_hash(stored) == ssh.content_hash(rows)


async def test_s02_ac1_run_synth_idempotent_and_seed_guard(tmp_path: Any) -> None:
    definition = _definition(tmp_path)
    backing = fakes.InMemoryBacking()
    store = fakes.InMemorySoldHistoryStore(backing)
    lines: list[str] = []
    assert (
        await synth.run_synth(
            store, fakes.HashingEmbedder(), definition, False, _allowance(), lines.append
        )
        == 0
    )
    assert (
        lines[0].startswith("synth: 600 rows, 14 categories, ") and ", seed 7, sha256 " in lines[0]
    )
    assert len([line for line in lines if line.startswith("  ")]) == 14
    again: list[str] = []
    assert (
        await synth.run_synth(
            store, fakes.HashingEmbedder(), definition, False, _allowance(), again.append
        )
        == 0
    )
    ids = [r.sold_id for r in backing.sold_history]
    assert len(ids) == len(set(ids)) == 600 and lines[0] == again[0]
    # A different seed into a non-empty table is refused without --replace.
    other = _definition(tmp_path, seed=8)
    refused: list[str] = []
    assert (
        await synth.run_synth(
            store, fakes.HashingEmbedder(), other, False, _allowance(), refused.append
        )
        == 1
    )
    assert len(backing.sold_history) == 600 and backing.sold_history[0].synth_seed == 7
    assert (
        await synth.run_synth(
            store, fakes.HashingEmbedder(), other, True, _allowance(), refused.append
        )
        == 0
    )
    assert {r.synth_seed for r in backing.sold_history} == {8}


async def test_s02_ac1_run_synth_stops_when_allowance_exhausted(tmp_path: Any) -> None:
    store = fakes.InMemorySoldHistoryStore(fakes.InMemoryBacking())
    lines: list[str] = []
    code = await synth.run_synth(
        store,
        fakes.HashingEmbedder(),
        _definition(tmp_path),
        False,
        _allowance(tokens=10),
        lines.append,
    )
    assert code == 1 and "allowance" in lines[-1] and (await store.meta()).count == 0


def test_s02_ac1_draw_price_per_item(tmp_path: Any) -> None:
    definition = _definition(tmp_path)
    when = datetime(2026, 6, 1, tzinfo=UTC)

    def draw(rng: random.Random, brand: str = "Apple") -> Decimal:
        return ssh.draw_price("phones", brand, "used", when, rng, definition, release_year=2023)

    first, second = random.Random("7:offer-a"), random.Random("7:offer-a")
    assert draw(first) == draw(second)
    # It consumes the documented number of draws: a second call on the same streams still matches.
    mirror = random.Random("7:offer-a")
    draw(mirror)
    reference = random.Random("7:offer-a")
    for _ in range(ssh.DRAWS_PER_PRICE):
        reference.random()
    assert mirror.getstate() == reference.getstate()
    assert draw(first) == draw(second)
    for seed in range(40):
        price = draw(random.Random(seed))
        assert price > 0 and price == price.quantize(Decimal("0.01"))
    with pytest.raises(ValueError, match="other"):
        ssh.draw_price("other", "Apple", "used", when, random.Random(1), definition)
    known = draw(random.Random(5), "Apple")
    unknown = draw(random.Random(5), "No Such Brand")
    expected = reference_price("phones", "No Such Brand", "used", 2023, 2026) / reference_price(
        "phones", "Apple", "used", 2023, 2026
    )
    assert abs(unknown / known - expected) < Decimal("0.01")


def test_s02_ac1_generate_uses_draw_price(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    definition = _definition(tmp_path)
    definition = definition.model_copy(
        update={"synth": definition.synth.model_copy(update={"outlier_share": 0.0})}
    )
    calls: list[tuple[tuple[Any, ...], dict[str, Any], tuple[Any, ...]]] = []
    real = ssh.draw_price

    def spy(
        category: str,
        brand: str,
        condition: str,
        sold_at: datetime,
        rng: random.Random,
        *rest: Any,
        **kw: Any,
    ) -> Decimal:
        state = rng.getstate()
        price = real(category, brand, condition, sold_at, rng, *rest, **kw)  # type: ignore[arg-type]
        calls.append(((category, brand, condition, sold_at, state, *rest), kw, (price,)))
        return price

    monkeypatch.setattr(ssh, "draw_price", spy)
    rows = ssh.generate(definition, size=25)
    assert len(calls) == 25
    for row, (args, kw, (price,)) in zip(rows, calls, strict=True):
        category, brand, condition, sold_at, state, spec = args
        rng = random.Random()
        rng.setstate(state)
        assert real(category, brand, condition, sold_at, rng, spec, **kw) == price == row.sold_price
    # With outliers on, only some rows move away from the replayed price.
    monkeypatch.setattr(ssh, "draw_price", real)
