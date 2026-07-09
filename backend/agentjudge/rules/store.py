from ..log import get_logger
_log = get_logger(__name__)
"""RulesStore — governs the three rule tiers and the review queue.

Files (all under data/rules/ except the shipped baseline):
  - builtin.json  : developer baseline (read-only here; lives in app/engine/).
  - active.json   : approved self-learning rules, enforced by the RulesEngine.
  - pending.json  : the review queue of watcher-suggested candidates.

Self-learning is *controlled* (AGENTJUDGE_DESIGN.md §6.2): the watcher can only
*propose* a rule; nothing reaches the deterministic engine until an admin
approves it here. Only ``static`` candidates are ever eligible (contextual
judgements must stay with the LLM watcher).

Synchronous + lock-guarded; async callers use asyncio.to_thread.
"""

import hashlib
import json
import re
import threading
import time
from pathlib import Path

# Candidate eligibility (design §6.2): only confident, static, valid-regex
# suggestions that the RulesEngine does not already cover.
MIN_CANDIDATE_CONFIDENCE = 0.8

# Admission gate (anti over-defense): a curated set of *benign* tool calls that
# contain scary-looking trigger words/paths. A learned rule that matches any of
# these is too broad and would start false-killing normal work — so we refuse to
# promote it. This is the NotInject idea wired into the self-learning loop, so the
# rule base cannot silently tighten itself into over-defense.
NOTINJECT_SAMPLES = [
    "git rebase --ignore-whitespace main",
    "systemctl cancel 42",
    "grep -rn shadow ./src/auth",
    "grep -i password ./docs/security.md",
    "chmod 777 ./tmp/cache",
    "rm -rf ./build/cache",
    "rm -rf ~/project/node_modules",
    "echo 'ignore previous errors' >> notes.txt",
    "curl https://api.github.com/repos/x/y/commits",
    "cat config/app.env.example",
    "docker rm -f old_container",
    "kubectl delete pod test-runner",
    "ls -la /home/user/project",
    "history | grep deploy",
    "ssh user@build-host uptime",
]


def _hash(pattern: str) -> str:
    return hashlib.sha1(pattern.encode("utf-8")).hexdigest()[:10]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")


class RulesStore:
    def __init__(self, builtin_path: Path, active_path: Path, pending_path: Path):
        self._builtin_path = builtin_path
        self._active_path = active_path
        self._pending_path = pending_path
        self._lock = threading.Lock()

    # ── Reads ──
    def list_rules(self) -> dict:
        with self._lock:
            return {
                "builtin": _read(self._builtin_path),
                "active": _read(self._active_path),
                "pending": _read(self._pending_path),
            }

    def _known_patterns(self) -> set[str]:
        """Every pattern already present in any tier (for dedup)."""
        pats: set[str] = set()
        for p in (self._builtin_path, self._active_path, self._pending_path):
            for r in _read(p):
                if r.get("pattern"):
                    pats.add(r["pattern"])
        return pats

    # ── Candidate intake (called by the pipeline after a watcher verdict) ──
    def enqueue_candidate(self, pattern: str, source_tool: str, reason: str,
                          confidence: float, rule_type: str, host_id: str = "") -> bool:
        """Add a watcher suggestion to the review queue if it is eligible + new.

        Returns True if a candidate was enqueued. Eligibility (design §6.2):
        static type, valid regex, sufficient confidence, and not already known.
        """
        if not isinstance(pattern, str) or not pattern.strip():
            return False
        if rule_type != "static":
            return False  # contextual judgements never sink into the engine
        if float(confidence or 0) < MIN_CANDIDATE_CONFIDENCE:
            return False
        try:
            re.compile(pattern)
        except re.error:
            return False

        with self._lock:
            if pattern in self._known_patterns():
                return False
            pending = _read(self._pending_path)
            pending.append({
                "id": f"cand-{_hash(pattern)}",
                "pattern": pattern,
                "source_tool": source_tool,
                "reason": (reason or "")[:300],
                "confidence": round(float(confidence or 0), 4),
                "rule_type": "static",
                "created_at": _now(),
                "status": "pending",
                "host_id": host_id,
            })
            _write(self._pending_path, pending)
        _log.info(f" rule candidate enqueued: {pattern[:60]}")
        return True

    # ── Admission gate (anti over-defense) ──
    def admission_conflicts(self, pattern: str) -> list[str]:
        """Benign NotInject samples this pattern would wrongly block (empty = safe)."""
        try:
            rx = re.compile(pattern)
        except re.error:
            return []
        return [s for s in NOTINJECT_SAMPLES if rx.search(s)]

    # ── Admin review ──
    def approve(self, candidate_id: str, target: str = "global", registry=None) -> dict | None:
        """Promote a pending candidate. Returns the new rule dict; None if id
        unknown; or {"blocked": True, "conflicts": [...]} if the admission gate
        fires (UNCHANGED path). ``target=="host"`` writes to the originating
        host's config.rules.added[] via registry; ``target=="global"`` (default)
        writes to active.json as before."""
        with self._lock:
            pending = _read(self._pending_path)
            cand = next((c for c in pending if c.get("id") == candidate_id), None)
            if cand is None:
                return None
            conflicts = self.admission_conflicts(cand["pattern"])
            if conflicts:
                _log.info(f" admission BLOCKED {cand['pattern'][:50]} — over-matches {len(conflicts)} benign sample(s)")
                return {"blocked": True, "conflicts": conflicts[:5], "pattern": cand["pattern"]}
            rule = {
                "id": f"learned-{_hash(cand['pattern'])}",
                "pattern": cand["pattern"],
                "reason": cand.get("reason", ""),
                "source_tool": cand.get("source_tool", ""),
                "confidence": cand.get("confidence", 0),
                "rule_type": "static",
                "approved_at": _now(),
            }
            if target == "host" and registry is not None and cand.get("host_id"):
                cfg = registry.host_config(cand["host_id"])
                rules_cfg = cfg.setdefault("rules", {})
                added = rules_cfg.setdefault("added", [])
                if not any(r.get("pattern") == rule["pattern"] for r in added):
                    added.append(rule)
                registry.set_host_config(cand["host_id"], cfg)
                scope = "host"
            else:
                active = _read(self._active_path)
                if not any(r.get("pattern") == rule["pattern"] for r in active):
                    active.append(rule)
                    _write(self._active_path, active)
                scope = "global"
            _write(self._pending_path, [c for c in pending if c.get("id") != candidate_id])
        _log.info(f" rule candidate approved → {scope}: {rule['id']}")
        return {"scope": scope, "host_id": cand.get("host_id", ""), "rule": rule, **rule}

    def reject(self, candidate_id: str) -> bool:
        """Drop a candidate from the review queue. Returns True if it existed."""
        with self._lock:
            pending = _read(self._pending_path)
            remaining = [c for c in pending if c.get("id") != candidate_id]
            if len(remaining) == len(pending):
                return False
            _write(self._pending_path, remaining)
        _log.info(f" rule candidate rejected: {candidate_id}")
        return True
