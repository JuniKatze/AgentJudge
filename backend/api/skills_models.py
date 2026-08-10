"""Response contracts for the skill boundary.

Every model carries ``extra="allow"`` so an undeclared field is never silently
dropped by response serialisation.  These models are the single contract the
frontend codegen consumes; hand-written mirrors are forbidden.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Tolerant(BaseModel):
    model_config = ConfigDict(extra="allow")


class SkillCapability(_Tolerant):
    type: str = ""
    target: str = ""
    source: str = ""
    evidence: dict[str, Any] | None = None
    confidence: float = 0.0
    certainty: str = ""


class SkillTaint(_Tolerant):
    var: str = ""
    source_desc: str = ""
    sink_desc: str = ""
    file: str = ""
    lines: list[int] = []


class SkillDicvItem(_Tolerant):
    capability: str = ""
    status: str = ""
    detail: str = ""
    risk_hint: str = ""


class TrifectaSource(_Tolerant):
    source: str = ""
    certainty: str = ""
    evidence: dict[str, Any] | None = None


class CanView(_Tolerant):
    tools: list[str] = []
    fs_read: list[str] = []
    fs_write: list[str] = []
    net: list[str] = []
    exec: bool = False


class MustItem(_Tolerant):
    trigger: str
    before: str
    action: str
    verifiability: str | None = None


class CannotItem(_Tolerant):
    rule: str
    action: str
    verifiability: str | None = None


class TrifectaView(_Tolerant):
    reads_private: bool = False
    handles_untrusted: bool = False
    external_comms: bool = False


class TrifectaEvidence(_Tolerant):
    reads_private: list[TrifectaSource] | None = None
    handles_untrusted: list[TrifectaSource] | None = None
    external_comms: list[TrifectaSource] | None = None


class AnalysisView(_Tolerant):
    mode: str | None = None
    file_count: int | None = None
    implementation_file_count: int | None = None
    implementation_files: list[str] | None = None
    capability_count: int | None = None


class FloorReason(_Tolerant):
    id: str = ""
    label: str = ""
    band: str = ""


class RiskDetailView(_Tolerant):
    score: float | None = None
    formula_band: str | None = None
    floor_band: str | None = None
    floor_reasons: list[FloorReason] | None = None


class SkillContract(_Tolerant):
    """完整契约形状（skill/contract.py to_dict 恒产出全部键）。"""

    skill: str
    package_hash: str
    can: CanView
    must: list[MustItem]
    cannot: list[CannotItem]
    trifecta: TrifectaView
    decl_vs_impl: str
    intent_grade: str
    capabilities: list[SkillCapability]
    taint: list[SkillTaint]
    recommendations: list[str]
    dicv_items: list[SkillDicvItem]
    injection_alert: bool
    risk: str
    risk_subscores: dict[str, float]
    decl_source: str
    trifecta_evidence: TrifectaEvidence
    analysis: AnalysisView
    risk_detail: RiskDetailView


class SkillFinding(_Tolerant):
    rule_id: str
    category: str
    severity: str
    message: str
    evidence: str
    where: str
    line: int | None = None
    confidence: float | None = None


class SkillRecord(_Tolerant):
    contract: SkillContract
    findings: list[SkillFinding] = []
    risk: str = ""
    status: str = ""
    hash: str = ""
    scan_id: int | None = None
    scanner_version: str | None = None
    scanned_at: str | None = None


class SkillSummary(_Tolerant):
    scan_id: int | None = None
    name: str = ""
    risk: str = ""
    status: str = ""
    hash: str = ""
    scanner_version: str | None = None
    scanned_at: str | None = None
    deployment_count: int | None = None


class SkillListView(_Tolerant):
    skills: list[SkillSummary]


class SkillDeployment(_Tolerant):
    host_id: str = ""
    skill_name: str = ""
    package_hash: str = ""
    status: str = ""
    last_seen_at: str = ""


class DeploymentListView(_Tolerant):
    deployments: list[SkillDeployment]


class SkillScan(_Tolerant):
    contract: SkillContract
    findings: list[SkillFinding] = []
    risk: str = ""
    status: str = ""
    hash: str = ""
    scan_id: int | None = None
    name: str = ""
    scanner_version: str = ""
    scanned_at: str = ""
    deployments: list[SkillDeployment] = []


class SkillVersionSummary(_Tolerant):
    scan_id: int | None = None
    name: str = ""
    hash: str = ""
    risk: str = ""
    status: str = ""
    scanner_version: str = ""
    scanned_at: str = ""
    deployment_count: int = 0
    deployment_status: str = ""


class SkillVersionListView(_Tolerant):
    versions: list[SkillVersionSummary]


# ── SkillDiff（skill/diff.py diff_scans 恒产出全部键，字段因此必填） ──────────

class SkillScanMeta(_Tolerant):
    scan_id: int | None = None
    hash: str | None = None
    risk: str = ""
    scanner_version: str | None = None
    scanned_at: str | None = None


class ValueDiff(_Tolerant):
    from_value: str | bool | float | int | None = Field(alias="from")
    to: str | bool | float | int | None
    changed: bool


class SubscoreDiff(_Tolerant):
    from_value: float = Field(alias="from")
    to: float
    delta: float


class RiskDiff(ValueDiff):
    direction: str
    subscores: dict[str, SubscoreDiff]


class StringListDiff(_Tolerant):
    added: list[str]
    removed: list[str]


class CanDiff(_Tolerant):
    tools: StringListDiff
    fs_read: StringListDiff
    fs_write: StringListDiff
    net: StringListDiff
    exec: ValueDiff


class FindingChange(_Tolerant):
    key: Any
    before: SkillFinding
    after: SkillFinding


class FindingKeyed(_Tolerant):
    added: list[SkillFinding]
    removed: list[SkillFinding]
    changed: list[FindingChange]
    unchanged_count: int


class MustChange(_Tolerant):
    key: Any
    before: MustItem
    after: MustItem


class MustKeyed(_Tolerant):
    added: list[MustItem]
    removed: list[MustItem]
    changed: list[MustChange]


class CannotChange(_Tolerant):
    key: Any
    before: CannotItem
    after: CannotItem


class CannotKeyed(_Tolerant):
    added: list[CannotItem]
    removed: list[CannotItem]
    changed: list[CannotChange]


class DicvChange(_Tolerant):
    key: Any
    before: SkillDicvItem
    after: SkillDicvItem


class DicvKeyed(_Tolerant):
    added: list[SkillDicvItem]
    removed: list[SkillDicvItem]
    changed: list[DicvChange]


class ContractsDiff(_Tolerant):
    can: CanDiff
    must: MustKeyed
    cannot: CannotKeyed


class DicvDiff(_Tolerant):
    decl_vs_impl: ValueDiff
    intent_grade: ValueDiff
    injection_alert: ValueDiff
    items: DicvKeyed


class SkillDiff(_Tolerant):
    base: SkillScanMeta
    target: SkillScanMeta
    risk: RiskDiff
    findings: FindingKeyed
    contracts: ContractsDiff
    dicv: DicvDiff


class RevisionView(_Tolerant):
    revisions: list[dict[str, Any]] = []


class RevisionApproveView(_Tolerant):
    ok: bool = True
    skill: str = ""
    risk: str = ""
