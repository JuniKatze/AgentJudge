"""Policy 策略仲裁 (arbitration layer).

The final arbiter in the decision pipeline. It takes
the Watcher's verdict and applies operator-configured safety thresholds. The one
inviolable rule is **可收紧不可放宽** — Policy may tighten a verdict (allow → ask)
but never loosen it (a deny stays a deny, except a deliberate low-confidence
downgrade to ask to guard against false kills).

Kept transport-free and dependency-light so it is trivially unit-testable.
"""

from dataclasses import dataclass, field

# Severity ordering — higher index = more dangerous.
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}

# Signals the watcher emits when it could not produce a real verdict.
FALLBACK_SIGNALS = {"watcher_disabled", "watcher_parse_failure"}

DEFAULT_POLICY = {
    "maxAutoAllowSeverity": "low",   # auto-allow only when severity <= this; above → ask
    "minAllowConfidence": 0.6,       # allow requires confidence >= this; else → ask
    "fallbackAction": "ask",         # watcher unreachable / unparseable
    "denyDowngrade": False,          # low-confidence deny → ask (guard against false kills)
    "denyDowngradeBelow": 0.4,       # deny with confidence < this may downgrade to ask
    # Ask triage: severity + confidence thresholds for ask_high vs ask_low.
    # ask_high = severity >= askHighSeverity AND confidence >= askHighConfidence.
    # Everything else that lands in "ask" is ask_low.
    "askHighSeverity": "high",
    "askHighConfidence": 0.8,
}


@dataclass
class Decision:
    """The pipeline's final, authoritative verdict for one tool call."""

    action: str        # "allow" | "ask" | "deny"
    reason: str
    source: str        # "watcher" | "policy"  (who set the FINAL action)
    adjusted: bool = False  # True when Policy changed the watcher's action
    ask_level: str = ""     # "low" | "high" — only meaningful when action == "ask"


def _sev_rank(sev: str) -> int:
    return SEVERITY_RANK.get(str(sev or "medium").lower(), SEVERITY_RANK["medium"])


class Policy:
    """Arbitrates a watcher verdict against operator-configured thresholds."""

    def __init__(self, cfg: dict | None = None):
        self._cfg = dict(DEFAULT_POLICY)
        if cfg:
            self.configure(cfg)

    # ── Hot-reloadable configuration ──
    def _normalize(self, cfg: dict) -> dict:
        merged = dict(DEFAULT_POLICY)
        for k in DEFAULT_POLICY:
            if cfg.get(k) is not None:
                merged[k] = cfg[k]
        merged["minAllowConfidence"] = max(0.0, min(1.0, float(merged["minAllowConfidence"])))
        merged["denyDowngradeBelow"] = max(0.0, min(1.0, float(merged["denyDowngradeBelow"])))
        merged["askHighConfidence"] = max(0.0, min(1.0, float(merged["askHighConfidence"])))
        merged["denyDowngrade"] = bool(merged["denyDowngrade"])
        if str(merged["maxAutoAllowSeverity"]).lower() not in SEVERITY_RANK:
            merged["maxAutoAllowSeverity"] = "low"
        if str(merged["askHighSeverity"]).lower() not in SEVERITY_RANK:
            merged["askHighSeverity"] = "high"
        if merged["fallbackAction"] not in ("allow", "ask", "deny"):
            merged["fallbackAction"] = "ask"
        return merged

    def configure(self, cfg: dict) -> None:
        self._cfg = self._normalize(cfg)

    @property
    def config(self) -> dict:
        return dict(self._cfg)

    # ── Ask-level triage ──
    def _ask_level(self, severity: str, confidence: float, cfg: dict) -> str:
        """Classify an 'ask' decision as 'high' or 'low' priority.

        ask_high: operator should act immediately (real-time alert).
        ask_low:  operator can batch-review later (aggregation queue).
        """
        if (_sev_rank(severity) >= _sev_rank(cfg["askHighSeverity"])
                and confidence >= cfg["askHighConfidence"]):
            return "high"
        return "low"

    # ── Arbitration ──
    def arbitrate(self, verdict: dict, cfg: dict | None = None) -> Decision:
        """Turn a watcher verdict dict into a final Decision.

        可收紧不可放宽: allow may be upgraded to ask; deny is never softened to
        allow (only an explicit low-confidence downgrade to ask is permitted).
        """
        decision = str(verdict.get("decision", "ask"))
        severity = str(verdict.get("severity", "medium"))
        confidence = float(verdict.get("confidence", 0) or 0)
        reason = str(verdict.get("reason", "") or "")
        signals = set(verdict.get("signals", []) or [])
        cfg = self._normalize(cfg) if cfg is not None else self._cfg

        # 1) Watcher could not produce a verdict → configured fallback.
        if signals & FALLBACK_SIGNALS or decision not in ("allow", "ask", "deny"):
            return Decision(
                action=cfg["fallbackAction"],
                reason=reason or "Watcher 不可用，应用回退策略",
                source="policy",
                adjusted=True,
                ask_level=self._ask_level(severity, confidence, cfg) if cfg["fallbackAction"] == "ask" else "",
            )

        # 2) deny — cannot be loosened, except a deliberate low-confidence downgrade.
        if decision == "deny":
            if cfg["denyDowngrade"] and confidence < cfg["denyDowngradeBelow"]:
                return Decision(
                    action="ask",
                    reason=f"低置信拒绝(confidence {confidence:.2f})降级为人工复核 · {reason}",
                    source="policy",
                    adjusted=True,
                    ask_level="low",  # downgraded denies are always low priority
                )
            return Decision(action="deny", reason=reason, source="watcher")

        # 3) ask — already the safe middle ground, pass through with triage.
        if decision == "ask":
            return Decision(
                action="ask", reason=reason, source="watcher",
                ask_level=self._ask_level(severity, confidence, cfg),
            )

        # 4) allow — only stands if it clears BOTH thresholds; else tighten to ask.
        if _sev_rank(severity) > _sev_rank(cfg["maxAutoAllowSeverity"]):
            return Decision(
                action="ask",
                reason=f"严重度 {severity} 超过自动放行上限({cfg['maxAutoAllowSeverity']})，升级人工复核 · {reason}",
                source="policy",
                adjusted=True,
                ask_level=self._ask_level(severity, confidence, cfg),
            )
        if confidence < cfg["minAllowConfidence"]:
            return Decision(
                action="ask",
                reason=f"置信度 {confidence:.2f} 低于放行阈值({cfg['minAllowConfidence']:.2f})，升级人工复核 · {reason}",
                source="policy",
                adjusted=True,
                ask_level=self._ask_level(severity, confidence, cfg),
            )
        return Decision(action="allow", reason=reason, source="watcher")
