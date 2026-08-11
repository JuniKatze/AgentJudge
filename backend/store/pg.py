"""PostgreSQL connection pool for AgentJudge stores.

Connection parameters from environment: AGENTJUDGE_DB_DSN (takes precedence)
or individual AGENTJUDGE_DB_HOST/PORT/NAME/USER/PASS.
"""

import asyncio
import os
import asyncpg

_pool: asyncpg.Pool | None = None
_lock = asyncio.Lock()


def _dsn() -> str:
    dsn = os.environ.get("AGENTJUDGE_DB_DSN")
    if dsn:
        return dsn
    host = os.environ.get("AGENTJUDGE_DB_HOST", "localhost")
    port = os.environ.get("AGENTJUDGE_DB_PORT", "5432")
    db = os.environ.get("AGENTJUDGE_DB_NAME", "agentjudge")
    user = os.environ.get("AGENTJUDGE_DB_USER", "agentjudge")
    pw = os.environ.get("AGENTJUDGE_DB_PASS", "")
    if pw:
        return f"postgresql://{user}:{pw}@{host}:{port}/{db}"
    return f"postgresql://{user}@{host}:{port}/{db}"


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is not None:
        return _pool
    async with _lock:
        if _pool is not None:
            return _pool
        _pool = await asyncpg.create_pool(dsn=_dsn(), min_size=2, max_size=10)
        return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


async def require_tables(*names: str) -> None:
    """Fail clearly when application code starts before schema migrations."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        missing = [
            name for name in names
            if not await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", f"public.{name}")
        ]
    if missing:
        raise RuntimeError(
            "database schema is not migrated; missing tables: " + ", ".join(missing)
        )


class RuntimeLease:
    """Database-session lease that prevents two active approval runtimes.

    The transport is intentionally single-owner: replicas cannot safely forward
    decisions to a Pointer connection owned by another process. A PostgreSQL
    advisory lock makes that limitation explicit and fail-fast.
    """

    def __init__(self, name: str = "agentjudge:pointer-runtime") -> None:
        self._name = name
        self._pool: asyncpg.Pool | None = None
        self._conn: asyncpg.Connection | None = None

    async def acquire(self) -> bool:
        if self._conn is not None:
            return True
        pool = await get_pool()
        conn = await pool.acquire()
        try:
            acquired = await conn.fetchval(
                "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
                self._name,
            )
        except Exception:
            await pool.release(conn)
            raise
        if not acquired:
            await pool.release(conn)
            return False
        self._pool = pool
        self._conn = conn
        return True

    async def release(self) -> None:
        conn, pool = self._conn, self._pool
        self._conn = None
        self._pool = None
        if conn is None or pool is None:
            return
        if conn.is_closed():
            # Closing the database session already released its advisory lock
            # and returned/retired the proxy from the pool.
            return
        try:
            await conn.fetchval(
                "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                self._name,
            )
        finally:
            await pool.release(conn)

    async def healthy(self) -> bool:
        """Return whether the lease-owning database session is still usable."""
        conn = self._conn
        if conn is None or conn.is_closed():
            return False
        try:
            return await conn.fetchval("SELECT 1") == 1
        except (asyncpg.PostgresError, ConnectionError, OSError):
            return False
