"""SQL migration runner (ADR-013, A9.1): numbered files, sha256 checksums, advisory lock.

Files are `NNN_name.sql`; each runs in its own transaction with its `schema_migrations` row.
Gaps are allowed; an applied file edited afterwards raises `ChecksumMismatch` before anything
is applied. `CREATE INDEX CONCURRENTLY` cannot run in these transactions: never use it.
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from pydantic import SecretStr

from relay_sourcing.adapters.postgres.pool import conninfo
from relay_sourcing.domain.models import ChecksumMismatch

_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


@dataclass(frozen=True)
class MigrateResult:
    applied: tuple[str, ...]
    skipped: tuple[str, ...]


def discover(directory: Path) -> list[Path]:
    """Validated migration files in numeric order; bad names and duplicate numbers refuse."""
    files: list[Path] = []
    numbers: dict[str, str] = {}
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or path.is_dir():
            continue
        match = _NAME.match(path.name)
        if match is None:
            raise ValueError(f"bad migration file name: {path.name}")
        number = match.group(1)
        if number in numbers:
            raise ValueError(f"duplicate migration number {number}: {numbers[number]}, {path.name}")
        numbers[number] = path.name
        files.append(path)
    return files


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def migrate(
    url: SecretStr | str,
    directory: Path,
    *,
    only: Sequence[str] | None = None,
    lock_key: int = 727001,
) -> MigrateResult:
    all_files = discover(directory)
    files = all_files
    if only is not None:
        wanted = set(only)
        missing = wanted - {f.stem for f in files}
        if missing:
            raise FileNotFoundError(f"migration file missing: {sorted(missing)[0]}")
        files = [f for f in all_files if f.stem in wanted]
    async with await psycopg.AsyncConnection.connect(conninfo(url), autocommit=True) as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
        try:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version text PRIMARY KEY, checksum text NOT NULL, "
                "applied_at timestamptz NOT NULL DEFAULT now())"
            )
            cursor = await conn.execute("SELECT version, checksum FROM schema_migrations")
            applied_rows = {row[0]: row[1] for row in await cursor.fetchall()}
            for path in all_files:
                recorded = applied_rows.get(path.stem)
                if recorded is not None and recorded != checksum(path):
                    raise ChecksumMismatch(path.stem)
            applied: list[str] = []
            skipped: list[str] = []
            for path in files:
                if path.stem in applied_rows:
                    skipped.append(path.stem)
                    continue
                script = path.read_text(encoding="utf-8")
                async with conn.transaction():
                    await conn.execute(script)
                    await conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (path.stem, checksum(path)),
                    )
                applied.append(path.stem)
            return MigrateResult(applied=tuple(applied), skipped=tuple(skipped))
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
