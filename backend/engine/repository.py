"""PostgreSQL repository for the governed deterministic-rule lifecycle."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any

from log import get_logger
from store.pg import get_pool

from .learning import (
    admission_conflicts,
    pattern_conflict_warnings,
    promotion_advice,
    same_candidate_key,
    validate_pattern,
)
from .explain import explain_pattern

_log = get_logger(__name__)

MIN_CANDIDATE_CONFIDENCE = 0.8

# Bound evidence growth: merge/feedback paths append one entry per event.
_EVIDENCE_CAP = 50


def _evidence_append_sql(param: int) -> str:
    """SQL fragment: append a jsonb array, keeping only the newest entries."""
    return f"""(
        SELECT COALESCE(jsonb_agg(elem ORDER BY ord), '[]'::jsonb)
        FROM (
            SELECT elem, ord
            FROM jsonb_array_elements(evidence || ${param}::jsonb)
              WITH ORDINALITY AS t(elem, ord)
            OFFSET GREATEST(
                jsonb_array_length(evidence || ${param}::jsonb) - {_EVIDENCE_CAP}, 0)
        ) s
    )"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rule_candidates (
    id                   SERIAL PRIMARY KEY,
    pattern              TEXT NOT NULL,
    source_tool          TEXT NOT NULL DEFAULT '',
    reason               TEXT NOT NULL DEFAULT '',
    confidence           REAL NOT NULL DEFAULT 0,
    rule_type            TEXT NOT NULL DEFAULT 'static',
    created_at           TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'candidate',
    host_id              TEXT NOT NULL DEFAULT '',
    origin_group_id      TEXT NOT NULL DEFAULT '',
    suggested_scope_type TEXT NOT NULL DEFAULT 'group',
    suggested_scope_id   TEXT NOT NULL DEFAULT '',
    action               TEXT NOT NULL DEFAULT 'deny',
    severity             TEXT NOT NULL DEFAULT 'high',
    evidence             JSONB NOT NULL DEFAULT '[]'::jsonb,
    shadow_hits          INTEGER NOT NULL DEFAULT 0,
    false_positives      INTEGER NOT NULL DEFAULT 0,
    support_count        INTEGER NOT NULL DEFAULT 1,
    reviewed_by          TEXT NOT NULL DEFAULT '',
    updated_at           TEXT NOT NULL DEFAULT ''
);

ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS origin_group_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS suggested_scope_type TEXT NOT NULL DEFAULT 'group';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS suggested_scope_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS action TEXT NOT NULL DEFAULT 'deny';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS severity TEXT NOT NULL DEFAULT 'high';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS evidence JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS shadow_hits INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS false_positives INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS support_count INTEGER NOT NULL DEFAULT 1;
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS reviewed_by TEXT NOT NULL DEFAULT '';
ALTER TABLE rule_candidates ADD COLUMN IF NOT EXISTS updated_at TEXT NOT NULL DEFAULT '';
UPDATE rule_candidates SET status = 'candidate' WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS rules_active (
    id            SERIAL PRIMARY KEY,
    pattern       TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL DEFAULT '',
    confidence    REAL NOT NULL DEFAULT 0,
    rule_type     TEXT NOT NULL DEFAULT 'static',
    created_at    TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    tool_selector TEXT NOT NULL DEFAULT '*',
    action        TEXT NOT NULL DEFAULT 'deny',
    severity      TEXT NOT NULL DEFAULT 'high',
    scope_type    TEXT NOT NULL DEFAULT 'global',
    scope_id      TEXT NOT NULL DEFAULT '',
    mandatory     BOOLEAN NOT NULL DEFAULT FALSE,
    status        TEXT NOT NULL DEFAULT 'active',
    version       INTEGER NOT NULL DEFAULT 1,
    evidence      JSONB NOT NULL DEFAULT '[]'::jsonb,
    reviewed_by   TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL DEFAULT '',
    expires_at    TEXT
);

ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS name TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS tool_selector TEXT NOT NULL DEFAULT '*';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS action TEXT NOT NULL DEFAULT 'deny';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS severity TEXT NOT NULL DEFAULT 'high';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS scope_type TEXT NOT NULL DEFAULT 'global';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS scope_id TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS mandatory BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS evidence JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS reviewed_by TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS updated_at TEXT NOT NULL DEFAULT '';
ALTER TABLE rules_active ADD COLUMN IF NOT EXISTS expires_at TEXT;

DROP INDEX IF EXISTS idx_rules_active_pattern;
CREATE UNIQUE INDEX IF NOT EXISTS idx_rules_active_scope_pattern
ON rules_active(pattern, scope_type, scope_id) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_rule_candidates_status ON rule_candidates(status);
CREATE INDEX IF NOT EXISTS idx_rules_active_scope ON rules_active(status, scope_type, scope_id);

"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rule_name(pattern: str, source_tool: str) -> str:
    digest = hashlib.sha1(pattern.encode("utf-8")).hexdigest()[:10]
    return f"{source_tool or 'tool'}-{digest}"


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return []
    return value


class RulesStore:
    """Central rule repository with scoped activation and shadow validation."""

    def __init__(self):
        self._active: list[dict[str, Any]] = []
        self._shadow: list[dict[str, Any]] = []

    async def init(self) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)
            await self._reload(conn)

    async def _reload(self, conn) -> None:
        active = await conn.fetch(
            "SELECT * FROM rules_active WHERE status = 'active' ORDER BY mandatory DESC, id"
        )
        shadow = await conn.fetch(
            "SELECT * FROM rule_candidates WHERE status = 'shadow' ORDER BY id"
        )
        self._active = [self._normalise_active(dict(row)) for row in active]
        self._shadow = [self._normalise_candidate(dict(row)) for row in shadow]

    @staticmethod
    def _normalise_active(row: dict) -> dict:
        row["evidence"] = _json(row.get("evidence")) or []
        row["id"] = str(row["id"])
        return row

    @staticmethod
    def _normalise_candidate(row: dict) -> dict:
        row["evidence"] = _json(row.get("evidence")) or []
        row["id"] = str(row["id"])
        return row

    def effective_rules(self, group_id: str) -> list[dict]:
        """Return active global + matching group rules from the in-memory cache."""
        now = _now()
        result = []
        for rule in self._active:
            expires = rule.get("expires_at")
            if expires and str(expires) <= now:
                continue
            scope = rule.get("scope_type", "global")
            if scope == "global" or (scope == "group" and rule.get("scope_id") == group_id):
                result.append({
                    "id": rule["id"],
                    "name": rule.get("name") or _rule_name(rule["pattern"], rule.get("source", "")),
                    "tool_selector": rule.get("tool_selector") or "*",
                    "pattern": rule["pattern"],
                    "action": rule.get("action") or "deny",
                    "severity": rule.get("severity") or "high",
                    "source": scope,
                    "scope_id": rule.get("scope_id") or "",
                    "mandatory": bool(rule.get("mandatory")),
                    "version": int(rule.get("version") or 1),
                    "reason": rule.get("reason") or "",
                })
        return result

    def shadow_rules(self, group_id: str) -> list[dict]:
        result = []
        for rule in self._shadow:
            scope_id = rule.get("suggested_scope_id") or rule.get("origin_group_id") or ""
            if scope_id and scope_id != group_id:
                continue
            result.append({
                "id": rule["id"],
                "tool_selector": rule.get("source_tool") or "*",
                "pattern": rule["pattern"],
                "action": rule.get("action") or "deny",
                "severity": rule.get("severity") or "high",
                "source": "shadow",
                "reason": rule.get("reason") or "",
            })
        return result

    async def enqueue_candidate(
        self,
        pattern: str,
        source_tool: str,
        reason: str,
        confidence: float,
        rule_type: str,
        host_id: str = "",
        group_id: str = "",
        evidence: list[dict] | None = None,
        action: str = "deny",
        severity: str = "high",
    ) -> bool:
        valid, _ = validate_pattern(pattern)
        if not valid or rule_type != "static":
            return False
        if float(confidence or 0) < MIN_CANDIDATE_CONFIDENCE:
            return False
        action = action if action in ("deny", "ask") else "deny"

        pool = await get_pool()
        async with pool.acquire() as conn:
            known = await conn.fetchrow(
                "SELECT 1 FROM rules_active WHERE pattern=$1 AND status='active' LIMIT 1",
                pattern,
            )
            if known:
                return False
            now = _now()
            # Merge similar candidates: same tool selector + normalised pattern
            # skeleton (exact duplicates included) bumps support count and
            # appends provenance evidence instead of inserting a duplicate row.
            peers = await conn.fetch(
                "SELECT id, pattern, source_tool, action FROM rule_candidates "
                "WHERE status IN ('candidate','shadow')"
            )
            entry = {
                "type": "support",
                "hostId": host_id,
                "groupId": group_id,
                "reason": (reason or "")[:300],
                "at": now,
            }
            for peer in peers:
                if same_candidate_key(
                    source_tool, pattern, peer["source_tool"], peer["pattern"]
                ):
                    await conn.execute(
                        "UPDATE rule_candidates SET support_count=support_count+1, "
                        f"evidence={_evidence_append_sql(2)}, updated_at=$3 "
                        "WHERE id=$1",
                        peer["id"], json.dumps([entry], ensure_ascii=False), now,
                    )
                    await self._reload(conn)
                    _log.info(
                        "rule candidate merged into #%s: %s", peer["id"], pattern[:60]
                    )
                    return False
            # Containment / semantic conflicts are advisory: record them as
            # evidence so a reviewer sees the overlap, never block intake.
            active_peers = await conn.fetch(
                "SELECT id, pattern, tool_selector, action FROM rules_active "
                "WHERE status='active'"
            )
            warnings = pattern_conflict_warnings(
                pattern, source_tool or "*", action,
                [dict(row) for row in peers] + [dict(row) for row in active_peers],
            )
            items = list(evidence or [])
            if warnings:
                items.append({
                    "type": "conflict_warning",
                    "warnings": warnings,
                    "at": now,
                })
            await conn.execute(
                "INSERT INTO rule_candidates "
                "(pattern, source_tool, reason, confidence, rule_type, created_at, status, "
                " host_id, origin_group_id, suggested_scope_type, suggested_scope_id, "
                " action, severity, evidence, updated_at) "
                "VALUES ($1,$2,$3,$4,'static',$5,'candidate',$6,$7,'group',$7,$8,$9,$10::jsonb,$5)",
                pattern, source_tool, (reason or "")[:500], round(float(confidence), 4),
                now, host_id, group_id, action, severity,
                json.dumps(items, ensure_ascii=False),
            )
            await self._reload(conn)
        _log.info("rule candidate enqueued for group %s: %s", group_id, pattern[:60])
        return True

    async def list_rules(self, group_id: str = "") -> dict:
        pool = await get_pool()
        async with pool.acquire() as conn:
            candidates = await conn.fetch("SELECT * FROM rule_candidates ORDER BY id")
            active = await conn.fetch("SELECT * FROM rules_active ORDER BY id")
        candidate_rows = [self._normalise_candidate(dict(row)) for row in candidates]
        active_rows = [self._normalise_active(dict(row)) for row in active]
        if group_id:
            candidate_rows = [
                row for row in candidate_rows
                if not row.get("origin_group_id") or row.get("origin_group_id") == group_id
            ]
            active_rows = [
                row for row in active_rows
                if row.get("scope_type") == "global" or row.get("scope_id") == group_id
            ]
        result = {
            "candidate": [r for r in candidate_rows if r.get("status") == "candidate"],
            "shadow": [r for r in candidate_rows if r.get("status") == "shadow"],
            "active": [r for r in active_rows if r.get("status") == "active"],
            "rejected": [r for r in candidate_rows if r.get("status") == "rejected"],
            "retired": [r for r in active_rows if r.get("status") == "retired"],
        }
        # Quantified promotion advice (advisory only) rides on pending rows.
        for row in result["candidate"] + result["shadow"]:
            row["advice"] = promotion_advice(
                row.get("confidence"),
                row.get("shadow_hits"),
                row.get("false_positives"),
                corpus_hits=len(admission_conflicts(row.get("pattern") or "")),
            )
            row["explanation"] = explain_pattern(row)
        result["pending"] = result["candidate"] + result["shadow"]
        return result

    @staticmethod
    def admission_conflicts(pattern: str) -> bool:
        return bool(admission_conflicts(pattern))

    async def start_shadow(
        self, candidate_id: int | str, scope_id: str = "", reviewer: str = ""
    ) -> dict | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE rule_candidates SET status='shadow', "
                "suggested_scope_type='group', "
                "suggested_scope_id=COALESCE(NULLIF($2,''), origin_group_id), "
                "reviewed_by=$3, updated_at=$4 "
                "WHERE id=$1 AND status='candidate' RETURNING *",
                int(candidate_id), scope_id, reviewer, _now(),
            )
            if row:
                await self._reload(conn)
        return self._normalise_candidate(dict(row)) if row else None

    async def record_shadow_hit(self, candidate_id: int | str, false_positive: bool = False) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE rule_candidates SET shadow_hits=shadow_hits+1, "
                "false_positives=false_positives+$2, updated_at=$3 "
                "WHERE id=$1 AND status='shadow'",
                int(candidate_id), 1 if false_positive else 0, _now(),
            )
            await self._reload(conn)

    async def record_false_positive(
        self,
        candidate_id: int | str,
        source: str = "operator",
        note: str = "",
        tool_call_id: str = "",
    ) -> dict | None:
        """Operator feedback: atomically bump false_positives + log provenance."""
        now = _now()
        entry = {
            "type": "false_positive_feedback",
            "source": (source or "operator")[:100],
            "note": (note or "")[:300],
            "toolCallId": tool_call_id,
            "at": now,
        }
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE rule_candidates SET false_positives=false_positives+1, "
                f"evidence={_evidence_append_sql(2)}, updated_at=$3 "
                "WHERE id=$1 AND status='shadow' RETURNING *",
                int(candidate_id), json.dumps([entry], ensure_ascii=False), now,
            )
            if row:
                await self._reload(conn)
        return self._normalise_candidate(dict(row)) if row else None

    async def approve(
        self,
        candidate_id: int | str,
        scope: str = "global",
        scope_id: str = "",
        reviewer: str = "",
        mandatory: bool = False,
    ) -> dict | None:
        """Activate a reviewed shadow rule in a global or group scope."""
        scope = scope if scope in ("global", "group") else "group"
        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                cand = await conn.fetchrow(
                    "SELECT * FROM rule_candidates WHERE id=$1 "
                    "AND status='shadow' FOR UPDATE",
                    int(candidate_id),
                )
                if not cand:
                    return None
                conflicts = admission_conflicts(cand["pattern"])
                if conflicts:
                    return {
                        "id": int(candidate_id),
                        "pattern": cand["pattern"],
                        "blocked": True,
                        "conflicts": conflicts,
                    }
                active_peers = await conn.fetch(
                    "SELECT id, pattern, tool_selector, action FROM rules_active "
                    "WHERE status='active'"
                )
                warnings = pattern_conflict_warnings(
                    cand["pattern"], cand["source_tool"] or "*", cand["action"],
                    [dict(row) for row in active_peers],
                )
                resolved_scope_id = ""
                if scope == "group":
                    resolved_scope_id = (
                        scope_id or cand["suggested_scope_id"] or cand["origin_group_id"]
                    )
                    if not resolved_scope_id:
                        return {
                            "id": int(candidate_id),
                            "pattern": cand["pattern"],
                            "blocked": True,
                            "conflicts": ["group scope requires scope_id"],
                        }
                now = _now()
                row = await conn.fetchrow(
                    "INSERT INTO rules_active "
                    "(pattern, source, reason, confidence, rule_type, created_at, name, "
                    " tool_selector, action, severity, scope_type, scope_id, mandatory, "
                    " status, version, evidence, reviewed_by, updated_at) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,'active',1,$14::jsonb,$15,$6) "
                    "ON CONFLICT (pattern, scope_type, scope_id) WHERE status='active' "
                    "DO UPDATE SET version=rules_active.version+1, reason=EXCLUDED.reason, "
                    "confidence=EXCLUDED.confidence, action=EXCLUDED.action, "
                    "severity=EXCLUDED.severity, mandatory=EXCLUDED.mandatory, "
                    "reviewed_by=EXCLUDED.reviewed_by, updated_at=EXCLUDED.updated_at "
                    "RETURNING *",
                    cand["pattern"], cand["source_tool"], cand["reason"], cand["confidence"],
                    cand["rule_type"], now, _rule_name(cand["pattern"], cand["source_tool"]),
                    cand["source_tool"] or "*", cand["action"], cand["severity"],
                    scope, resolved_scope_id, bool(mandatory),
                    json.dumps(_json(cand["evidence"]) or [], ensure_ascii=False), reviewer,
                )
                await conn.execute(
                    "UPDATE rule_candidates SET status='retired', reviewed_by=$2, updated_at=$3 "
                    "WHERE id=$1",
                    int(candidate_id), reviewer, now,
                )
                await self._reload(conn)
        rule = self._normalise_active(dict(row))
        rule["warnings"] = warnings
        # Carry the candidate-stage stats so callers can quantify the decision.
        rule["shadow_hits"] = int(cand["shadow_hits"] or 0)
        rule["false_positives"] = int(cand["false_positives"] or 0)
        _log.info("rule activated scope=%s scope_id=%s id=%s", scope, resolved_scope_id, rule["id"])
        return rule

    async def reject(self, candidate_id: int | str, reviewer: str = "") -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                "UPDATE rule_candidates SET status='rejected', reviewed_by=$2, updated_at=$3 "
                "WHERE id=$1 AND status IN ('candidate','shadow')",
                int(candidate_id), reviewer, _now(),
            )
            await self._reload(conn)
        return int(result.split()[-1]) > 0

    async def retire(self, rule_id: int | str, reviewer: str = "") -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                "UPDATE rules_active SET status='retired', reviewed_by=$2, updated_at=$3 "
                "WHERE id=$1 AND status='active'",
                int(rule_id), reviewer, _now(),
            )
            await self._reload(conn)
        return int(result.split()[-1]) > 0
