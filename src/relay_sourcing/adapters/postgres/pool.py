"""Async connection pools (psycopg_pool). Pools open explicitly and close with their owner."""

from collections.abc import Awaitable, Callable
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from pydantic import SecretStr


def conninfo(url: SecretStr | str) -> str:
    return url.get_secret_value() if isinstance(url, SecretStr) else url


async def open_pool(
    url: SecretStr | str,
    *,
    name: str,
    min_size: int = 1,
    max_size: int = 5,
    configure: Callable[[AsyncConnection[Any]], Awaitable[None]] | None = None,
    kwargs: dict[str, Any] | None = None,
) -> AsyncConnectionPool[AsyncConnection[Any]]:
    """Open a named pool; `configure` runs on each new connection (e.g. register_vector_async)."""
    pool: AsyncConnectionPool[AsyncConnection[Any]] = AsyncConnectionPool(
        conninfo(url),
        name=name,
        min_size=min_size,
        max_size=max_size,
        open=False,
        configure=configure,
        kwargs=kwargs or {},
    )
    await pool.open(wait=True, timeout=15)
    return pool
