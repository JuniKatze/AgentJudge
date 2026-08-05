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


class RuntimeLease:
    """Database-session lease that prevents two active approval runtimes.

    The current transport is intentionally single-owner: browser/API replicas
    cannot safely forward decisions to a Pointer connection owned by another
    process. Holding one PostgreSQL advisory lock makes that limitation
    explicit and fail-fast instead of letting replicas race on live calls.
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
        try:
            await conn.fetchval(
                "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                self._name,
            )
        finally:
            await pool.release(conn)
