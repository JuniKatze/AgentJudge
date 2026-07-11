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
