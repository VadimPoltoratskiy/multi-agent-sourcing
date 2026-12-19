"""`relay db migrate | provision-local | reset-seen` (A12, A9). Messages never contain a URL."""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.sql import SQL, Identifier
from pydantic import TypeAdapter, ValidationError

from relay_sourcing.adapters.postgres.checkpointer import setup_checkpointer
from relay_sourcing.adapters.postgres.migrate import migrate
from relay_sourcing.adapters.postgres.pool import conninfo
from relay_sourcing.bootstrap.common import configure_logging, is_local_database_url
from relay_sourcing.config import MigrateSettings, load_settings
from relay_sourcing.domain.models import ChecksumMismatch, SourceId


def migrations_dir() -> Path:
    cwd = Path("migrations")
    return cwd if cwd.is_dir() else Path(__file__).resolve().parents[3] / "migrations"


def is_local(url: str) -> bool:
    return is_local_database_url(url)


async def provision_local(url: str) -> list[str]:
    """Create `<group>_login` LOGIN users (no password) IN ROLE each existing relay group."""
    if not is_local(url):
        raise PermissionError("provision-local refuses a non-local host")
    created: list[str] = []
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        cursor = await conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname LIKE 'relay\\_%' AND NOT rolcanlogin "
            "AND rolname NOT LIKE '%\\_login' ORDER BY rolname"
        )
        groups = [row[0] for row in await cursor.fetchall()]
        for group in groups:
            login = f"{group}_login"
            exists = await conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,))
            if await exists.fetchone() is None:
                await conn.execute(
                    SQL("CREATE ROLE {} LOGIN IN ROLE {}").format(
                        Identifier(login), Identifier(group)
                    )
                )
                created.append(login)
    return created


# An offer with any row here reached a buyer or the learning loop: a reset never forgets it, so
# it can never be carded twice, lose its audit trail or break a paused run (INV-AC10, IDEM-01).
HISTORY_TABLES = (
    "opportunities",
    "approval_cards",
    "decisions",
    "draft_po",
    "approval_log",
    "learn_rows",
    "realised_sales",
)
_SOURCE = TypeAdapter(SourceId)


class SourceBusy(Exception):
    """The source has a run in progress; resetting under it would break that run."""


@dataclass(frozen=True)
class ResetResult:
    offers: int  # forgotten: the next run treats them as new
    valuations: int  # deleted with them (one valuation per offer)
    kept: int  # offers with approval or learning history, still seen
    applied: bool


async def reset_seen(url: str, source: str, *, dry_run: bool) -> ResetResult:
    """Forget a source's seen offers that never reached a buyer, so the next run of the source
    surfaces them again. Drop records stay as run history; they never block a new run."""
    history = SQL(" OR ").join(
        SQL("EXISTS (SELECT 1 FROM {} h WHERE h.offer_id = o.offer_id)").format(Identifier(t))
        for t in HISTORY_TABLES
    )
    async with await psycopg.AsyncConnection.connect(url) as conn, conn.transaction():
        # Blocks concurrent offer inserts until commit, so no run can start using an offer the
        # reset is about to delete.
        await conn.execute("LOCK TABLE offers IN SHARE ROW EXCLUSIVE MODE")
        busy = await conn.execute(
            "SELECT 1 FROM runs WHERE source = %s AND status = 'running' LIMIT 1", (source,)
        )
        if await busy.fetchone() is not None:
            raise SourceBusy(source)
        cursor = await conn.execute(
            SQL("SELECT o.offer_id, ({}) FROM offers o WHERE o.source = %s").format(history),
            (source,),
        )
        rows = await cursor.fetchall()
        forget = [offer_id for offer_id, has_history in rows if not has_history]
        counted = await conn.execute(
            "SELECT count(*) FROM valuations WHERE offer_id = ANY(%s)", (forget,)
        )
        valuations = int((await counted.fetchone() or (0,))[0])
        if not dry_run and forget:
            await conn.execute("DELETE FROM valuations WHERE offer_id = ANY(%s)", (forget,))
            await conn.execute("DELETE FROM offers WHERE offer_id = ANY(%s)", (forget,))
    return ResetResult(len(forget), valuations, len(rows) - len(forget), not dry_run)


def _reset_args(argv: Sequence[str]) -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(prog="relay db reset-seen")
    parser.add_argument("--source", required=True)
    parser.add_argument("--dry-run", action="store_true")
    try:
        args = parser.parse_args(list(argv))
        _SOURCE.validate_python(args.source)
    except (SystemExit, ValidationError):
        return None
    return args


async def _reset(url: str, args: argparse.Namespace) -> int:
    try:
        result = await reset_seen(url, args.source, dry_run=args.dry_run)
    except SourceBusy:
        print(f"relay db: {args.source} has a run in progress; try again after it", file=sys.stderr)
        return 1
    dry = "false" if result.applied else "true"
    print(
        f"db reset-seen source={args.source} offers={result.offers} "
        f"valuations={result.valuations} kept={result.kept} dry_run={dry}"
    )
    return 0


async def _migrate(url: str) -> int:
    result = await migrate(url, migrations_dir())
    await setup_checkpointer(url)
    applied = ",".join(result.applied) or "-"
    skipped = ",".join(result.skipped) or "-"
    print(f"db migrate applied={applied} skipped={skipped}")
    return 0


USAGE = "usage: relay db migrate | provision-local | reset-seen --source <id> [--dry-run]"


def main(argv: Sequence[str]) -> int:
    if not argv or argv[0] not in ("migrate", "provision-local", "reset-seen"):
        print(USAGE, file=sys.stderr)
        return 2
    reset_args = None
    if argv[0] == "reset-seen":
        reset_args = _reset_args(argv[1:])
        if reset_args is None:
            print(USAGE, file=sys.stderr)
            return 2
    settings = load_settings(MigrateSettings)
    configure_logging(settings.log_level)
    if settings.admin_database_url is None:
        print("relay db: RELAY_ADMIN_DATABASE_URL is required", file=sys.stderr)
        return 2
    url = conninfo(settings.admin_database_url)
    try:
        if argv[0] == "migrate":
            return asyncio.run(_migrate(url))
        if reset_args is not None:
            return asyncio.run(_reset(url, reset_args))
        created = asyncio.run(provision_local(url))
        print(f"db provision-local created={','.join(created) or '-'}")
        return 0
    except PermissionError:
        print("relay db: provision-local refuses a non-local host", file=sys.stderr)
        return 2
    except ChecksumMismatch as exc:
        print(f"relay db: checksum mismatch for {exc.version}", file=sys.stderr)
        return 1
    except psycopg.Error:
        print("relay db: database error (connection or statement failed)", file=sys.stderr)
        return 1
