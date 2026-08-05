"""Canonical decision model shared by supervision stages."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Decision:
    """The authoritative result for one tool call."""

    action: str
    reason: str
    source: str
    severity: str = "medium"
    confidence: float = 0.0
    review_priority: str = "none"
    evidence: list[dict[str, Any]] = field(default_factory=list)
    adjusted: bool = False
    ask_level: str = ""
    rule_version: str = ""
    config_version: str = ""

    @property
    def decision(self) -> str:
        """与 watcher.Decision.decision 对齐的别名(两层决策模型同名语义)。"""
        return self.action

    def to_payload(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "reason": self.reason,
            "source": self.source,
            "severity": self.severity,
            "confidence": self.confidence,
            "evidence": self.evidence,
            "adjusted": self.adjusted,
            "reviewPriority": self.review_priority,
            "askLevel": self.ask_level,
            "ruleVersion": self.rule_version,
            "configVersion": self.config_version,
        }
