"""S02-AC-4 and S02-AC-6 against pgvector: same ids in the same order as the numpy reference, a
thin category still returns k rows, parameterised statements, mismatch refused (R5 databases)."""

import importlib.util
from collections.abc import Callable
from pathlib import Path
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
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.adapters.postgres.sold_history import (
    PostgresSoldHistoryStore,
    configure_vector,
)
from relay_sourcing.domain import models as m
from relay_sourcing.ml.eval_valuation import offer_from_row

_SPEC = importlib.util.spec_from_file_location(
    "valuation_data",
    Path(__file__).resolve().parents[1] / "unit" / "valuation" / "valuation_data.py",
)
assert _SPEC is not None and _SPEC.loader is not None
vd = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(vd)

pytestmark = pytest.mark.integration
ONLY = ["001_core", "002_valuation"]


async def _loaded(url: str) -> tuple[Any, list[m.SoldHistoryRow]]:
    pool = await open_pool(url, name="cmp", configure=configure_vector)
    rows = vd.synth_600()
    await PostgresSoldHistoryStore(pool).write(rows)
    return pool, rows


async def test_s02_ac4_pg_same_ids_same_order_as_numpy(
    postgres_database: Callable[..., Any],
) -> None:
    async with postgres_database(only=ONLY) as url:
        pool, rows = await _loaded(url)
        try:
            embedder = fakes.HashingEmbedder()
            pg = PgvectorComparables(pool, embedder, 1536)
            reference = NumpyComparables(rows, fakes.HashingEmbedder(), 1536)
            for row in rows[::6]:
                offer = offer_from_row(row)
                cutoff = row.sold_at
                a = await pg.search(
                    offer, 5, vd.allowance(), sold_before=cutoff, exclude_ids=[row.sold_id]
                )
                b = await reference.search(
                    offer, 5, vd.allowance(), sold_before=cutoff, exclude_ids=[row.sold_id]
                )
                assert a.comparables is not None and b.comparables is not None
                # Same ordering by similarity; ids are identical except inside exact 4 dp ties,
                # where pgvector's float32 noise (not sold_id) decides which tied row is cut.
                assert [c.similarity for c in a.comparables] == [
                    c.similarity for c in b.comparables
                ]
                everyone = await reference.search(
                    offer, 600, vd.allowance(), sold_before=cutoff, exclude_ids=[row.sold_id]
                )
                assert everyone.comparables is not None
                sizes: dict[Any, int] = {}
                for c in everyone.comparables:
                    sizes[(c.category == row.category, c.similarity)] = (
                        sizes.get((c.category == row.category, c.similarity), 0) + 1
                    )
                for got, want in zip(a.comparables, b.comparables, strict=True):
                    assert got.category == want.category
                    if sizes[(got.category == row.category, got.similarity)] == 1:
                        assert got.sold_id == want.sold_id
                assert all(c.sold_at < cutoff and c.sold_id != row.sold_id for c in a.comparables)
        finally:
            await pool.close()


async def test_s02_ac4_pg_thin_category_still_returns_k(
    postgres_database: Callable[..., Any],
) -> None:
    async with postgres_database(only=ONLY) as url:
        pool, rows = await _loaded(url)
        try:
            pg = PgvectorComparables(pool, fakes.HashingEmbedder(), 1536)
            phone = next(r for r in rows if r.category == "phones")
            early = sorted(r.sold_at for r in rows if r.category == "phones")[2]
            result = await pg.search(offer_from_row(phone), 5, vd.allowance(), sold_before=early)
            assert result.comparables is not None and len(result.comparables) == 5
            assert [c.category for c in result.comparables[:2]] == ["phones", "phones"]
            assert all(c.category != "phones" for c in result.comparables[2:])
            other = offer_from_row(phone).model_copy(update={"category": "other"})
            anything = await pg.search(other, 5, vd.allowance(), sold_before=vd.NOW)
            assert anything.comparables is not None and len(anything.comparables) == 5
        finally:
            await pool.close()


def test_s02_ac4_pg_statements_hold_no_literals() -> None:
    for sql in (SAME_CATEGORY_SQL, OTHER_CATEGORY_SQL):
        assert not any(ch.isdigit() for ch in sql)
        assert "phones" not in sql and "'" not in sql
        assert sql.count("%s") == 7


async def test_s02_ac6_pg_mismatch_refused(postgres_database: Callable[..., Any]) -> None:
    async with postgres_database(only=ONLY) as url:
        pool, _rows = await _loaded(url)
        try:
            meta = await PostgresSoldHistoryStore(pool).meta()
            check_index(meta, "fake/hashing-1536", 1536)
            with pytest.raises(m.EmbeddingMismatch):
                check_index(meta, "text-embedding-3-small", 1536)
            with pytest.raises(m.EmbeddingMismatch):
                check_index(meta, "fake/hashing-1536", 3072)

            class Narrow:
                async def embed(self, texts: Any, allowance: m.Allowance) -> m.Embeddings:
                    return m.Embeddings(
                        vectors=tuple(tuple(0.1 for _ in range(1535)) for _ in texts),
                        model="x",
                        usage=m.Usage.zero("x"),
                    )

            queries = 0
            real = pool.connection

            def counting() -> Any:
                nonlocal queries
                queries += 1
                return real()

            pool.connection = counting
            with pytest.raises(m.EmbeddingMismatch):
                await PgvectorComparables(pool, Narrow(), 1536).search(  # type: ignore[arg-type]
                    vd.normalised(1), 5, vd.allowance()
                )
            assert queries == 0
        finally:
            await pool.close()
