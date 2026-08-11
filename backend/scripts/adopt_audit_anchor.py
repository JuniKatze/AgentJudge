"""Explicitly adopt verified pre-anchor audit history."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

try:
    from dotenv import load_dotenv
except ImportError:  # environment variables remain the production source
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(ROOT / ".env")

from audit.store import AuditStore
from store.pg import RuntimeLease, close_pool


async def adopt(actor: str) -> dict:
    lease = RuntimeLease()
    if not await lease.acquire():
        raise RuntimeError(
            "active AgentJudge runtime still owns supervision; stop it before adoption"
        )
    try:
        audit = AuditStore()
        await audit.init()
        return await audit.adopt_unanchored_history(actor)
    finally:
        await lease.release()
        await close_pool()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actor", required=True)
    parser.add_argument(
        "--acknowledge-unanchored-history",
        action="store_true",
        help="acknowledge that adopted tips prove migration-time state only",
    )
    args = parser.parse_args()
    if not args.acknowledge_unanchored_history:
        parser.error("--acknowledge-unanchored-history is required")
    try:
        result = asyncio.run(adopt(args.actor))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"adopted {result['adoptedSessions']} historical audit sessions; "
        f"verified {result['integrity']['verified']} signed rows"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
