"""Shared strict request contracts for HTTP boundary modules."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReviewResolution(ContractModel):
    resolution: Literal[
        "confirmed", "rejected", "false_positive", "suggest_rule",
    ] = "confirmed"
    note: str = Field(default="", max_length=2000)


class RetentionPurge(ContractModel):
    confirm: Literal["PURGE"]
    days: int | None = Field(default=None, ge=1, le=36500)
    limit: int = Field(default=1000, ge=1, le=1000)


class ManualRule(ContractModel):
    group_id: str = Field(min_length=1, max_length=128)
    pattern: str = Field(min_length=1, max_length=1000)
    source_tool: str = Field(default="*", max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    action: Literal["deny", "inspect"] = "deny"
    severity: Literal["low", "medium", "high", "critical"] = "high"


class RuleShadow(ContractModel):
    scope_id: str = Field(default="", max_length=128)


class RuleApproval(ContractModel):
    scope: Literal["global", "group"] = "group"
    scope_id: str = Field(default="", max_length=128)
    mandatory: bool = False


class RuleReview(ContractModel):
    pass


class FalsePositive(ContractModel):
    note: str = Field(default="", max_length=2000)
    tool_call_id: str = Field(default="", max_length=256)


class RuleException(ContractModel):
    scope_type: Literal["global", "group", "host"] = "group"
    scope_id: str = Field(default="", max_length=128)
    reason: str = Field(min_length=1, max_length=2000)
    expires_at: str = Field(default="", max_length=64)


class RuleRollback(ContractModel):
    to_version: int = Field(ge=1)


class TrialRequest(ContractModel):
    host_id: str = Field(default="", max_length=128)
    group_id: str = Field(default="", max_length=128)
    tool_name: str = Field(min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    intent: str = Field(default="", max_length=8000)
    include_watcher: bool = True


class SkillScanRequest(ContractModel):
    root: str = Field(min_length=1, max_length=4096)
