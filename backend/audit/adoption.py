"""One-time adoption of audit chains that predate external anchoring."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from store.pg import get_pool

from . import queries_pg as Q

if TYPE_CHECKING:
    from .store import AuditStore


async def adopt_unanchored_history(store: "AuditStore", actor: str) -> dict:
    """Anchor verified migration-time tips without claiming original provenance."""
    actor = actor.strip()
    if not actor:
        raise ValueError("audit anchor adoption requires an actor")
    async with store._shared_anchor_guard():
        internal = await store._verify_integrity(require_external=False)
        if not internal.get("ok"):
            raise RuntimeError(
                "database audit chains are invalid: "
                + str(internal.get("reason") or "unknown failure")
            )
        external, external_error = store._read_external_anchors()
        if external_error:
            raise RuntimeError(external_error)
        pool = await get_pool()
        async with pool.acquire() as conn:
            tips = await conn.fetch(Q.Q_AUDIT_TIPS_ALL)
        tip_map = {str(row["session_id"]): row for row in tips}

        for sid, event in external.items():
            if event["type"] in {"tip", "adopted_tip"} and sid not in tip_map:
                raise RuntimeError(
                    f"externally anchored session {sid!r} is missing from the database"
                )
            if event["type"] == "retention_tombstone" and sid in tip_map:
                raise RuntimeError(f"retention tombstone exists for live session {sid!r}")

        adopted = 0
        for sid, row in tip_map.items():
            count = int(row["count"])
            tip = str(row["tip"] or "")
            event = external.get(sid)
            if event is not None:
                if event["type"] not in {"tip", "adopted_tip"}:
                    raise RuntimeError(f"live session {sid!r} has a retention tombstone")
                if int(event.get("count", -1)) != count \
                        or str(event.get("tip", "")) != tip:
                    raise RuntimeError(f"external anchor mismatch for session {sid!r}")
                continue
            await store._append_anchor({
                "v": 1,
                "type": "adopted_tip",
                "ts": datetime.now(timezone.utc).isoformat(),
                "session_id": sid,
                "count": count,
                "tip": tip,
                "actor": actor[:128],
            })
            adopted += 1

        verified = await store._verify_integrity(require_external=True)
        if not verified.get("ok"):
            raise RuntimeError(
                "audit anchor adoption did not produce a valid state: "
                + str(verified.get("reason") or "unknown failure")
            )
        return {"adoptedSessions": adopted, "integrity": verified}
