"""Domain model for deterministic governed rules."""

from dataclasses import dataclass, field
from typing import Any


RULE_STATUSES = {"candidate", "shadow", "active", "rejected", "retired"}
RULE_SCOPES = {"global", "group"}
RULE_ACTIONS = {"deny", "inspect"}


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    tool_selector: str
    pattern: str
    action: str = "deny"
    severity: str = "high"
    scope_type: str = "group"
    scope_id: str = ""
    mandatory: bool = False
    confidence: float = 0.0
    evidence: list[dict[str, Any]] = field(default_factory=list)
    status: str = "candidate"
    version: int = 1
    reason: str = ""

    def as_evaluator_rule(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tool_selector": self.tool_selector,
            "pattern": self.pattern,
            "action": self.action,
            "severity": self.severity,
            "source": self.scope_type,
            "scope_id": self.scope_id,
            "mandatory": self.mandatory,
            "version": self.version,
            "reason": self.reason,
        }
