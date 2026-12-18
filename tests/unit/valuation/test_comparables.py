"""P02-T4: comparables search semantics (S02-AC-4..6, S02-AC-18) for the numpy reference and the
P00 fake, plus the pgvector adapter's pre-SQL checks (no database here)."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.pgvector_comparables import (
    OTHER_CATEGORY_SQL,
    SAME_CATEGORY_SQL,
    NumpyComparables,
    PgvectorComparables,
    check_index,
)
from relay_sourcing.domain import models as m
from relay_sourcing.ml.eval_valuation import offer_from_row, slice_of

from . import valuation_data as vd


class _NoSql:
    """A pool that fails the test when a connection is requested."""

    def __init__(self) -> None:
        self.requests = 0

    def connection(self) -> Any:
        self.requests += 1
        raise AssertionError("no SQL may run")


class _Embedder:
    model = "stub/embedder"

    def __init__(self, vector: tuple[float, ...]) -> None:
        self._vector = vector

    async def embed(self, texts: Sequence[str], allowance: m.Allowance) -> m.Embeddings:
        return m.Embeddings(
            vectors=tuple(self._vector for _ in texts),
            model=self.model,
            usage=m.Usage.zero(self.model),
        )


@pytest.fixture(params=["numpy", "fake"])
def search(request: pytest.FixtureRequest, rows600: list[m.SoldHistoryRow]) -> Any:
    if request.param == "numpy":
        return NumpyComparables(rows600, fakes.HashingEmbedder(), 1536)
    backing = fakes.InMemoryBacking()
    backing.sold_history = list(rows600)
    return fakes.InMemoryComparables(backing)


def _same_before(rows: list[m.SoldHistoryRow], category: str, how_many: int) -> datetime:
    own = sorted(r.sold_at for r in rows if r.category == category)
    return own[how_many]


async def test_s02_ac4_contract(search: Any, rows600: list[m.SoldHistoryRow]) -> None:
    probe = next(r for r in rows600 if r.category == "phones")
    offer = offer_from_row(probe)
    cutoff = vd.NOW
    result = await search.search(offer, 5, vd.allowance(), sold_before=cutoff)
    found = result.comparables
    assert found is not None and len(found) == 5
    assert all(c.category == "phones" and c.sold_at < cutoff for c in found)
    sims = [c.similarity for c in found]
    assert sims == sorted(sims, reverse=True)
    # A category with 2 eligible rows: 2 own, then 3 filled from other categories.
    early = _same_before(rows600, "phones", 2)
    thin = (await search.search(offer, 5, vd.allowance(), sold_before=early)).comparables
    assert thin is not None and len(thin) == 5
    assert [c.category for c in thin[:2]] == ["phones", "phones"]
    assert all(c.category != "phones" for c in thin[2:])
    assert all(c.sold_at < early for c in thin)
    assert [c.similarity for c in thin[2:]] == sorted(
        (c.similarity for c in thin[2:]), reverse=True
    )
    # `other` searches every category by similarity.
    other = offer.model_copy(update={"category": "other"})
    everything = (await search.search(other, 5, vd.allowance(), sold_before=cutoff)).comparables
    assert everything is not None and len(everything) == 5
    assert len({c.category for c in everything}) >= 1
    assert [c.similarity for c in everything] == sorted(
        (c.similarity for c in everything), reverse=True
    )


async def test_s02_ac5_no_self_no_later(
    search: Any, rows600: list[m.SoldHistoryRow], definition600: Any
) -> None:
    definition, _ = definition600
    validation = [r for r in rows600 if slice_of(r.sold_at, definition.split) == "validation"]
    assert len(validation) > 50
    for row in validation:
        result = await search.search(
            offer_from_row(row),
            5,
            vd.allowance(),
            sold_before=row.sold_at,
            exclude_ids=[row.sold_id],
        )
        assert result.comparables is not None
        for c in result.comparables:
            assert c.sold_at < row.sold_at and c.sold_id != row.sold_id


async def test_s02_ac4_numpy_agrees_with_fake_on_similarities(
    rows600: list[m.SoldHistoryRow],
) -> None:
    backing = fakes.InMemoryBacking()
    backing.sold_history = list(rows600)
    fake = fakes.InMemoryComparables(backing)
    reference = NumpyComparables(rows600, fakes.HashingEmbedder(), 1536)
    for row in rows600[::37]:
        offer = offer_from_row(row)
        a = await fake.search(offer, 5, vd.allowance(), sold_before=row.sold_at)
        b = await reference.search(offer, 5, vd.allowance(), sold_before=row.sold_at)
        assert a.comparables is not None and b.comparables is not None
        assert [c.similarity for c in a.comparables] == [c.similarity for c in b.comparables]


async def test_s02_ac6_bad_embedding_raises_without_sql(rows600: list[m.SoldHistoryRow]) -> None:
    offer = vd.normalised(1)
    pool = _NoSql()
    for vector in (
        tuple(0.1 for _ in range(1535)),
        (float("nan"), *tuple(0.1 for _ in range(1535))),
    ):
        adapter = PgvectorComparables(pool, _Embedder(vector), 1536)  # type: ignore[arg-type]
        with pytest.raises(m.EmbeddingMismatch):
            await adapter.search(offer, 5, vd.allowance())
        reference = NumpyComparables(rows600, _Embedder(vector), 1536)
        with pytest.raises(m.EmbeddingMismatch):
            await reference.search(offer, 5, vd.allowance())
    assert pool.requests == 0


def test_s02_ac6_check_index_refuses_other_model_or_width() -> None:
    ok = m.SoldHistoryMeta(count=3, seeds=(7,), embed_models=("fake/hashing-1536",), dims=(1536,))
    check_index(ok, "fake/hashing-1536", 1536)
    check_index(m.SoldHistoryMeta(count=0, seeds=(), embed_models=(), dims=()), "x", 1536)
    with pytest.raises(m.EmbeddingMismatch):
        check_index(ok, "text-embedding-3-small", 1536)
    with pytest.raises(m.EmbeddingMismatch):
        check_index(ok, "fake/hashing-1536", 768)
    mixed = ok.model_copy(update={"embed_models": ("a", "b")})
    with pytest.raises(m.EmbeddingMismatch):
        check_index(mixed, "a", 1536)


async def test_s02_ac18_comparables_refusal(rows600: list[m.SoldHistoryRow]) -> None:
    tiny = vd.allowance(tokens=1)
    pool = _NoSql()
    for adapter in (
        PgvectorComparables(pool, fakes.HashingEmbedder(), 1536),  # type: ignore[arg-type]
        NumpyComparables(rows600, fakes.HashingEmbedder(), 1536),
    ):
        result = await adapter.search(vd.normalised(1), 5, tiny)
        assert result.comparables is None and result.usage.refused == "tokens"
    assert pool.requests == 0


def test_s02_ac4_sql_is_parameterised() -> None:
    for sql in (SAME_CATEGORY_SQL, OTHER_CATEGORY_SQL):
        assert sql.count("%s") >= 7
        assert not any(ch.isdigit() for ch in sql)
        assert "phones" not in sql and "[" not in sql.replace("text[]", "")
        assert "sold_id <> ALL" in sql and "ORDER BY embedding <=>" in sql
    assert Decimal("0.0001") == Decimal("1e-4")
