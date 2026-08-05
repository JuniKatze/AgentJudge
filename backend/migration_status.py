"""Read-only migration drift/pending check for deployment gates."""

import asyncio
import json
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

from store.migrations import migration_status
from store.pg import close_pool


async def _main() -> int:
    if load_dotenv is not None:
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    try:
        status = await migration_status()
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 1 if any(item["status"] == "drift" for item in status) else 0
    finally:
        await close_pool()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
