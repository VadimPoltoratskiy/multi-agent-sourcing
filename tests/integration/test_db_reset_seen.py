"""`relay db reset-seen`: forget a source's seen offers that never reached a buyer."""

import json

import psycopg
import pytest

from relay_sourcing.bootstrap import db
from relay_sourcing.bootstrap.db import ResetResult, SourceBusy, reset_seen

pytestmark = pytest.mark.integration

SOURCE = "feed:demo-deals"
OTHER = "feed:other-deals"
RUN = "run:feed:demo-deals:2026-12-18T10:00:00.000000Z"
OTHER_RUN = "run:feed:other-deals:2026-12-18T10:00:00.000000Z"
AT = "2026-12-18T10:00:00Z"


def oid(n: int) -> str:
    return f"{n:064x}"


async def _plant(url: str) -> None:
    """Source offers: 1 valued, 2 plain, 3 shortlisted (history). Other source: 4 plain."""
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        for run_id, source in ((RUN, SOURCE), (OTHER_RUN, OTHER)):
            await conn.execute(
                "INSERT INTO runs (run_id, source, status, started_at, updated_at) "
                "VALUES (%s, %s, 'completed', %s, %s)",
                (run_id, source, AT, AT),
            )
        for n, run_id, source in ((1, RUN, SOURCE), (2, RUN, SOURCE), (3, RUN, SOURCE),
                                  (4, OTHER_RUN, OTHER)):  # fmt: skip
            await conn.execute(
                "INSERT INTO offers (offer_id, source, first_run_id, url, title, price, quantity, "
                "condition, first_seen_at) VALUES (%s, %s, %s, %s, %s, 50, 1, 'new', %s)",
                (oid(n), source, run_id, f"https://deals.relay-fixtures.test/items/{n}.html",
                 f"Item {n}", AT),
            )  # fmt: skip
        await conn.execute(
            "INSERT INTO valuations (offer_id, run_id, specialist, rag, classical, blended, "
            "spread, confidence, comparables, rag_cited_ids, stacker_version, valued_at) "
            "VALUES (%s, %s, 150, 150, 150, 150, 0, 1, %s, '[\"sh-1\"]', 'v0-equal', %s)",
            (oid(1), RUN, json.dumps([{"sold_id": "sh-1"}]), AT),
        )
        await conn.execute(
            "INSERT INTO opportunities (offer_id, run_id, source, category, rank_position, "
            "rank_score, opportunity, recorded_at) VALUES (%s, %s, %s, 'audio', 1, 1, %s, %s)",
            (oid(3), RUN, SOURCE, json.dumps({}), AT),
        )


async def _offers(url: str) -> set[str]:
    async with await psycopg.AsyncConnection.connect(url) as conn:
        cursor = await conn.execute("SELECT offer_id FROM offers")
        return {row[0] for row in await cursor.fetchall()}


async def test_reset_seen_forgets_only_offers_without_history(pg_db: str) -> None:
    await _plant(pg_db)
    everything = {oid(1), oid(2), oid(3), oid(4)}

    dry = await reset_seen(pg_db, SOURCE, dry_run=True)
    assert dry == ResetResult(offers=2, valuations=1, kept=1, applied=False)
    assert await _offers(pg_db) == everything  # a dry run changes nothing

    done = await reset_seen(pg_db, SOURCE, dry_run=False)
    assert done == ResetResult(offers=2, valuations=1, kept=1, applied=True)
    # the shortlisted offer stays seen; the other source is untouched
    assert await _offers(pg_db) == {oid(3), oid(4)}
    async with await psycopg.AsyncConnection.connect(pg_db) as conn:
        cursor = await conn.execute("SELECT count(*) FROM valuations")
        assert (await cursor.fetchone()) == (0,)

    again = await reset_seen(pg_db, SOURCE, dry_run=False)
    assert again == ResetResult(offers=0, valuations=0, kept=1, applied=True)  # idempotent


async def test_reset_seen_refuses_a_source_with_a_running_run(pg_db: str) -> None:
    await _plant(pg_db)
    async with await psycopg.AsyncConnection.connect(pg_db, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO runs (run_id, source, status, started_at, updated_at) "
            "VALUES (%s, %s, 'running', %s, %s)",
            ("run:feed:demo-deals:2026-12-18T11:00:00.000000Z", SOURCE, AT, AT),
        )
    with pytest.raises(SourceBusy):
        await reset_seen(pg_db, SOURCE, dry_run=False)
    assert len(await _offers(pg_db)) == 4


@pytest.mark.parametrize(
    "argv",
    [
        ["reset-seen"],
        ["reset-seen", "--source", "not a source"],
        ["reset-seen", "--source", "feed:demo-deals", "--force"],
    ],
)
def test_reset_seen_rejects_bad_arguments(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RELAY_ADMIN_DATABASE_URL", "postgresql://relay@127.0.0.1:55432/relay")
    assert db.main(argv) == 2
    assert "reset-seen --source <id>" in capsys.readouterr().err
