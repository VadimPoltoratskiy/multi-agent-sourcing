"""`relay sales import <file> [--replace]` and `relay sales synth` (A12, SPEC-06 S06-AC-5..8).

`run_sales` is the testable core (ports injected); `main` builds settings, the `relay_learn` pool
and the fee table. No ops client, Slack client or model is ever built here (S06-AC-33). Output
never echoes a cell other than `offer_id`. Exit codes: 0 processed (rejected rows and conflicts
are counted, not failures), 1 store unavailable, 2 usage error or the whole file refused.
"""

import asyncio
import csv
import io
import random
import sys
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import yaml

from relay_sourcing.adapters.postgres.learn import PostgresLearningStore
from relay_sourcing.adapters.postgres.pool import open_pool
from relay_sourcing.bootstrap.common import configure_logging, make_clock
from relay_sourcing.bootstrap.synth import load_holdout
from relay_sourcing.config import LearnSettings, PolicySettings, load_categories, load_settings
from relay_sourcing.domain.margin import load_fee_table
from relay_sourcing.domain.models import (
    Clock,
    Condition,
    FeeTable,
    InsertResult,
    RowRejection,
    SaleCandidate,
    StoreUnavailable,
    Window,
)
from relay_sourcing.ml import synth_sold_history
from relay_sourcing.ml.realised_sales import (
    IMPORT_COLUMNS,
    DrawPrice,
    batch_id,
    synth_sales,
    validate_rows,
)
from relay_sourcing.ports import LearningStore

_FAR_PAST = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class SalesDeps:
    learning: LearningStore
    now: Clock
    seed: int
    fees: FeeTable
    draw_price: DrawPrice
    max_unit_price: Decimal
    lag_min_days: int
    lag_max_days: int
    import_max_rows: int
    import_max_bytes: int


@dataclass(frozen=True)
class SalesArgs:
    command: str
    file: str | None = None
    replace: bool = False


def parse_args(argv: Sequence[str]) -> SalesArgs | None:
    items = list(argv)
    if not items:
        return None
    if items[0] == "synth" and len(items) == 1:
        return SalesArgs("synth")
    if items[0] == "import":
        rest = items[1:]
        replace = "--replace" in rest
        files = [a for a in rest if a != "--replace"]
        if len(files) == 1 and not files[0].startswith("-"):
            return SalesArgs("import", files[0], replace)
    return None


def _usage(out: Callable[[str], None]) -> int:
    out("usage: relay sales import <file> [--replace] | relay sales synth")
    return 2


def _read_import(path: str, deps: SalesDeps) -> list[dict[str | None, object]] | str:
    """The data rows, or the reason the whole file is refused (nothing stored)."""
    try:
        size = Path(path).stat().st_size
    except OSError:
        return "file not readable"
    if size > deps.import_max_bytes:
        return "file over the byte cap"
    try:
        with open(path, "rb") as handle:
            raw = handle.read(deps.import_max_bytes + 1)
        text = raw.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return "file not readable"
    if len(raw) > deps.import_max_bytes:
        return "file over the byte cap"
    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        header = next(reader, None)
    except csv.Error:
        return "malformed csv"
    if header is None or tuple(h.strip() for h in header) != IMPORT_COLUMNS:
        return "header must be exactly " + ",".join(IMPORT_COLUMNS)
    rows: list[dict[str | None, object]] = []
    try:
        for cells in reader:
            if not cells:
                continue
            if len(rows) >= deps.import_max_rows:
                return "file over the row cap"
            entry: dict[str | None, object] = dict(zip(IMPORT_COLUMNS, cells, strict=False))
            if len(cells) > len(IMPORT_COLUMNS):
                entry[None] = cells[len(IMPORT_COLUMNS) :]
            rows.append(entry)
    except csv.Error:
        return "malformed csv"
    return rows


async def _eligibility(
    deps: SalesDeps, offer_ids: Sequence[str]
) -> tuple[dict[str, SaleCandidate], set[str]]:
    """Candidates (unsold and already sold) and the known offer ids."""
    candidates = {c.offer_id: c for c in await deps.learning.sales_candidates()}
    window = Window(start=_FAR_PAST, end=deps.now() + timedelta(days=1))
    for joined in await deps.learning.realised_joined(window):
        row = joined.learn_row
        if row.offer_id not in candidates and row.decided_quantity is not None:
            candidates[row.offer_id] = SaleCandidate(
                offer_id=row.offer_id,
                source=row.source,
                category=row.category,
                brand="unknown",
                condition=joined.margin.condition,
                quantity=row.decided_quantity,
                decided_at=row.decided_at,
            )
    known = set(await deps.learning.offer_titles(list(offer_ids)))
    return candidates, known


def _print_import(
    out: Callable[[str], None],
    batch: str,
    result: InsertResult,
    rejected: Sequence[RowRejection],
) -> None:
    out(
        f"sales import: batch {batch} accepted={result.accepted} rejected={len(rejected)} "
        f"conflicts={result.conflicts}"
    )
    if rejected:
        out("rejected: " + "; ".join(f"row {r.row} {r.reason}" for r in rejected))


async def _import(args: SalesArgs, deps: SalesDeps, out: Callable[[str], None]) -> int:
    assert args.file is not None  # noqa: S101 - parse_args guarantees it
    rows = _read_import(args.file, deps)
    if isinstance(rows, str):
        out(f"sales import: refused ({rows}); nothing stored")
        return 2
    now = deps.now()
    offer_ids = [r["offer_id"] for r in rows if isinstance(r.get("offer_id"), str)]
    candidates, known = await _eligibility(deps, [str(i) for i in offer_ids])
    batch = batch_id(now.date(), await deps.learning.next_batch_seq(now.date()))
    accepted, rejected = validate_rows(
        rows,
        candidates,
        now,
        deps.max_unit_price,
        batch,
        now,
        known_offer_ids=known,
    )
    result = await deps.learning.insert_realised_sales(accepted, batch, args.replace)
    store_rejected = [
        RowRejection(row=r.row, offer_id=r.offer_id, reason=r.reason) for r in result.rejected
    ]
    all_rejected = sorted([*rejected, *store_rejected], key=lambda r: r.row)
    _print_import(out, batch, result, all_rejected)
    return 0


async def _synth(deps: SalesDeps, out: Callable[[str], None]) -> int:
    now = deps.now()
    candidates = await deps.learning.sales_candidates()
    batch = batch_id(now.date(), await deps.learning.next_batch_seq(now.date()))
    returns: dict[Condition, Decimal] = {
        condition: rates.returns_rate for condition, rates in deps.fees.conditions.items()
    }
    made = synth_sales(
        candidates,
        deps.seed,
        now,
        deps.lag_min_days,
        deps.lag_max_days,
        returns,
        deps.draw_price,
        batch,
        now,
    )
    result = await deps.learning.insert_realised_sales(made.rows, batch, False)
    out(
        f"sales synth: batch {batch} generated={len(made.rows)} "
        f"skipped_not_due={made.skipped_not_due} skipped_category={made.skipped_category} "
        f"conflicts={result.conflicts} seed={deps.seed}"
    )
    return 0


async def run_sales(argv: Sequence[str], deps: SalesDeps, out: Callable[[str], None]) -> int:
    """The testable core of `relay sales`; returns the exit code."""
    args = parse_args(argv)
    if args is None:
        return _usage(out)
    try:
        if args.command == "import":
            return await _import(args, deps, out)
        return await _synth(deps, out)
    except (StoreUnavailable, psycopg.Error) as exc:
        out(f"sales: store unavailable ({type(exc).__name__})")
        return 1


def load_fees(policy: PolicySettings) -> FeeTable | None:
    """The fee table of `policy.fee_table_file` (None when it is refused)."""
    try:
        categories = load_categories(policy.categories_file)
        return load_fee_table(
            yaml.safe_load(Path(policy.fee_table_file).read_text(encoding="utf-8")), categories
        )
    except (OSError, ValueError, yaml.YAMLError):
        return None


async def _amain(
    argv: Sequence[str], settings: LearnSettings, policy: PolicySettings, fees: FeeTable
) -> int:
    loaded = load_holdout(policy)
    if isinstance(loaded, str):
        print(f"sales: {loaded}", file=sys.stderr)
        return 1
    definition = loaded[0]

    def draw(candidate: SaleCandidate, at: datetime, rng: random.Random) -> Decimal:
        return synth_sold_history.draw_price(
            candidate.category, candidate.brand, candidate.condition, at, rng, definition
        )

    async with AsyncExitStack() as stack:
        assert settings.learn_database_url is not None  # noqa: S101 - checked by main
        try:
            pool = await open_pool(settings.learn_database_url, name="learn")
        except Exception as exc:
            print(f"sales: store unavailable ({type(exc).__name__})")
            return 1
        stack.push_async_callback(pool.close)
        deps = SalesDeps(
            learning=PostgresLearningStore(pool),
            now=make_clock(policy),
            seed=policy.seed,
            fees=fees,
            draw_price=draw,
            max_unit_price=policy.max_unit_price,
            lag_min_days=settings.synth_sale_lag_min_days,
            lag_max_days=settings.synth_sale_lag_max_days,
            import_max_rows=settings.sales_import_max_rows,
            import_max_bytes=settings.sales_import_max_bytes,
        )
        return await run_sales(argv, deps, print)


def main(argv: Sequence[str]) -> int:
    if parse_args(argv) is None:
        return _usage(print)
    policy = load_settings(PolicySettings)
    settings = load_settings(LearnSettings)
    configure_logging(policy.log_level)
    if settings.learn_database_url is None:
        print("sales: store unavailable")
        return 1
    fees = load_fees(policy)
    if fees is None:
        print("sales: fee table refused", file=sys.stderr)
        return 1
    return asyncio.run(_amain(argv, settings, policy, fees))
