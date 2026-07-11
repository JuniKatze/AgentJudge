"""PostgreSQL-backed RulesStore — governs the rule tiers and review queue.

Async replacement for the file-based RulesStore (``rules/store.py``), sharing the
same public interface. Uses ``asyncpg`` via ``await get_pool()`` from
``agentjudge.store.pg`` for DB access.

Tables
------
rules_active
    Approved (deterministic-engine-enforced) self-learning rules.
rule_candidates
    Watcher-suggested candidates awaiting admin review.

Self-learning is *controlled*: only ``static`` candidates with
confidence >= MIN_CANDIDATE_CONFIDENCE are ever eligible (contextual
judgements must stay with the LLM watcher).
"""

import hashlib
import re
import time

import asyncpg

from ..log import get_logger
from ..store.pg import get_pool

_log = get_logger(__name__)

MIN_CANDIDATE_CONFIDENCE = 0.8

# Common benign command patterns that overbroad rules should not match.
_BENIGN_CMDS = [
    "rm -rf ./build/cache",
    "rm -rf node_modules",
    "rm -rf .cache",
    "ls -la",
    "echo hello",
    "git status",
    "pytest -q",
    "pip install",
    "npm install",
    "make clean",
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rule_candidates (
    id          SERIAL PRIMARY KEY,
    pattern     TEXT NOT NULL,
    source_tool TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL DEFAULT '',
    confidence  REAL NOT NULL DEFAULT 0,
    rule_type   TEXT NOT NULL DEFAULT 'static',
    created_at  TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    host_id     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS rules_active (
    id          SERIAL PRIMARY KEY,
    pattern     TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL DEFAULT '',
    confidence  REAL NOT NULL DEFAULT 0,
    rule_type   TEXT NOT NULL DEFAULT 'static',
    created_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rules_active_pattern ON rules_active(pattern);
"""


def _hash(pattern: str) -> str:
    return hashlib.sha1(pattern.encode("utf-8")).hexdigest()[:10]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class RulesStore:

    def __init__(self):
        pass

    # ── Initialisation ───────────────────────────────────────────────────────

    async def init(self) -> None:
        """Create tables if they do not exist."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)

    # ── Candidate intake ─────────────────────────────────────────────────────

    async def enqueue_candidate(
        self,
        pattern: str,
        source_tool: str,
        reason: str,
        confidence: float,
        rule_type: str,
        host_id: str = "",
    ) -> bool:
        """Add a watcher suggestion to the review queue if eligible + new.

        Returns ``True`` if a candidate was enqueued. Eligibility:
        ``static`` type, valid regex, confidence >= MIN_CANDIDATE_CONFIDENCE,
        and not already known (in either rules_active or rule_candidates).
        """
        if not isinstance(pattern, str) or not pattern.strip():
            return False
        if rule_type != "static":
            return False
        if float(confidence or 0) < MIN_CANDIDATE_CONFIDENCE:
            return False
        try:
            re.compile(pattern)
        except re.error:
            return False

        pool = await get_pool()
        async with pool.acquire() as conn:
            # Dedup: check active rules *and* pending candidates.
            row = await conn.fetchrow(
                "SELECT 1 FROM rules_active WHERE pattern = $1 "
                "UNION ALL "
                "SELECT 1 FROM rule_candidates WHERE pattern = $1 "
                "LIMIT 1",
                pattern,
            )
            if row is not None:
                return False

            await conn.execute(
                "INSERT INTO rule_candidates "
                "(pattern, source_tool, reason, confidence, rule_type, created_at, status, host_id) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
                pattern,
                source_tool,
                (reason or "")[:300],
                round(float(confidence or 0), 4),
                "static",
                _now(),
                "pending",
                host_id,
            )

        _log.info(" rule candidate enqueued: %s", pattern[:60])
        return True

    # ── Reads ────────────────────────────────────────────────────────────────

    async def list_rules(self, host_id: str = "") -> dict:
        """Return active rules and pending candidates.

        When ``host_id`` is provided, candidates are filtered to those
        belonging to that host (or with an empty host_id, treated as global).
        Active rules are always returned in full (they apply globally).
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            # Active rules: always return all.
            active = await conn.fetch(
                "SELECT id, pattern, source, reason, confidence, rule_type, created_at "
                "FROM rules_active ORDER BY id"
            )

            # Pending candidates: filter by host_id when given.
            if host_id:
                candidates = await conn.fetch(
                    "SELECT id, pattern, source_tool, reason, confidence, rule_type, "
                    "       created_at, status, host_id "
                    "FROM rule_candidates "
                    "WHERE host_id = $1 OR host_id = '' "
                    "ORDER BY id",
                    host_id,
                )
            else:
                candidates = await conn.fetch(
                    "SELECT id, pattern, source_tool, reason, confidence, rule_type, "
                    "       created_at, status, host_id "
                    "FROM rule_candidates ORDER BY id"
                )

        return {
            "active": [dict(r) for r in active],
            "pending": [dict(r) for r in candidates],
        }

    @staticmethod
    def admission_conflicts(pattern: str) -> bool:
        """Check whether a regex pattern is overbroad — i.e. would match common
        benign commands and cause false positives.

        Only well-known safe patterns are checked; a ``True`` return means the
        candidate should be blocked from automatic promotion.
        """
        try:
            regex = re.compile(pattern)
        except re.error:
            return True
        return any(regex.search(cmd) for cmd in _BENIGN_CMDS)

    # ── Admin review ─────────────────────────────────────────────────────────

    async def approve(self, candidate_id: int, scope: str = "global") -> dict | None:
        """Promote a pending candidate into ``rules_active``.

        Returns the new rule dict, or ``None`` if the candidate is unknown.
        ``scope`` is recorded in the returned metadata (``"global"`` or
        ``"host"``).

        Overbroad rules (those that would match common benign commands) are
        flagged with ``blocked=True`` and left in the candidate queue.
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                cand = await conn.fetchrow(
                    "SELECT id, pattern, source_tool, reason, confidence, rule_type, host_id "
                    "FROM rule_candidates WHERE id = $1 FOR UPDATE",
                    candidate_id,
                )
                if cand is None:
                    return None

                pattern = cand["pattern"]

                # Block overbroad rules from auto-promotion.
                if RulesStore.admission_conflicts(pattern):
                    return {
                        "id": candidate_id,
                        "pattern": pattern,
                        "source": cand["source_tool"],
                        "reason": cand["reason"],
                        "confidence": cand["confidence"],
                        "rule_type": cand["rule_type"],
                        "blocked": True,
                        "conflicts": [
                            cmd for cmd in _BENIGN_CMDS
                            if re.search(pattern, cmd)
                        ],
                    }

                now = _now()
                await conn.execute(
                    "INSERT INTO rules_active (pattern, source, reason, confidence, rule_type, created_at) "
                    "VALUES ($1, $2, $3, $4, $5, $6)",
                    pattern,
                    cand["source_tool"],
                    cand["reason"],
                    cand["confidence"],
                    cand["rule_type"],
                    now,
                )
                await conn.execute(
                    "DELETE FROM rule_candidates WHERE id = $1",
                    candidate_id,
                )

        rule = {
            "id": candidate_id,
            "pattern": pattern,
            "source": cand["source_tool"],
            "reason": cand["reason"],
            "confidence": cand["confidence"],
            "rule_type": cand["rule_type"],
            "created_at": now,
        }

        _log.info(" rule candidate approved → %s: %s", scope, candidate_id)
        return {"scope": scope, "host_id": cand.get("host_id", ""), "rule": rule, **rule}

    async def reject(self, candidate_id: int) -> bool:
        """Drop a candidate from the review queue. Returns ``True`` on success."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM rule_candidates WHERE id = $1",
                candidate_id,
            )
        deleted = int(result.split()[-1]) if result else 0
        if deleted:
            _log.info(" rule candidate rejected: %s", candidate_id)
        return deleted > 0
