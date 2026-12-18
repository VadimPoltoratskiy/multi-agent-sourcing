"""`relay db migrate` and `relay db provision-local` (A12, A9). Messages never contain a URL."""

import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

import psycopg
from psycopg.sql import SQL, Identifier

from relay_sourcing.adapters.postgres.checkpointer import setup_checkpointer
from relay_sourcing.adapters.postgres.migrate import migrate
from relay_sourcing.adapters.postgres.pool import conninfo
from relay_sourcing.bootstrap.common import configure_logging, is_local_database_url
from relay_sourcing.config import MigrateSettings, load_settings
from relay_sourcing.domain.models import ChecksumMismatch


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


async def _migrate(url: str) -> int:
    result = await migrate(url, migrations_dir())
    await setup_checkpointer(url)
    applied = ",".join(result.applied) or "-"
    skipped = ",".join(result.skipped) or "-"
    print(f"db migrate applied={applied} skipped={skipped}")
    return 0


def main(argv: Sequence[str]) -> int:
    if not argv or argv[0] not in ("migrate", "provision-local"):
        print("usage: relay db migrate | provision-local", file=sys.stderr)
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
