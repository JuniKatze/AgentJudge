"""A3 — 闭环反哺引擎(方案 §5.1):运行期证据 × 静态契约 → 契约修正候选。

纯函数,不碰 DB/LLM。三档门槛复用现成信号(reliable / exact 归因 / 规则 severity / 次数):
- 单条低置信 → 只标记(observed),不产候选
- 多次同类高置信 → high 候选
- 高危规则 + exact + 高置信 → critical 候选
区分尝试/被拦/成功(候选带 execution_status=blocked_by_dataflow);永不降级。
"""

from agentjudge.skill.reback import classify_evidence, compute_revisions, apply_revision


def _edge(rule, source_skill="deploy", sink_skill="deploy", reliable=True, eid=1):
    return {"id": eid, "rule": rule, "source_skill": source_skill, "sink_skill": sink_skill,
            "reliable": reliable, "severity": "critical"}


def _skill(name, risk, external_comms):
    return {"name": name, "risk": risk,
            "contract": {"trifecta": {"external_comms": external_comms, "reads_private": True, "handles_untrusted": False}}}


# ── classify_evidence(三档) ──────────────────────────────────────────────────

def test_classify_critical_rule_high_conf():
    assert classify_evidence([_edge("creds_to_external")]) == "critical"


def test_classify_low_conf_single_is_mark():
    assert classify_evidence([_edge("creds_to_external", reliable=False)]) == "mark"


def test_classify_two_high_conf_noncritical_is_high():
    assert classify_evidence([_edge("external_content_to_external", eid=1),
                              _edge("external_content_to_external", eid=2)]) == "high"


def test_classify_single_high_conf_noncritical_is_mark():
    assert classify_evidence([_edge("external_content_to_external")]) == "mark"


# ── compute_revisions ────────────────────────────────────────────────────────

def test_decl_mismatch_forces_critical_candidate():
    out = compute_revisions([_edge("creds_to_external")], [_skill("deploy", "medium", False)])
    c = next(x for x in out if x["skill"] == "deploy")["candidate"]
    assert c and c["to"] == "critical" and c["kind"] == "decl_vs_impl_observed"
    assert c["execution_status"] == "blocked_by_dataflow"
    assert c["evidence_level"] == "call_provenance"


def test_consistent_contract_uses_risk_observed_higher():
    edges = [_edge("external_content_to_external", eid=1), _edge("external_content_to_external", eid=2)]
    out = compute_revisions(edges, [_skill("deploy", "low", True)])
    c = next(x for x in out if x["skill"] == "deploy")["candidate"]
    assert c and c["to"] == "high" and c["kind"] == "risk_observed_higher"


def test_no_downgrade_when_contract_already_higher():
    out = compute_revisions([_edge("creds_to_external")], [_skill("deploy", "critical", False)])
    row = next(x for x in out if x["skill"] == "deploy")
    assert row["candidate"] is None          # 已 critical,不降级、不重复产候选
    assert row["observed_edges"] == 1         # 但仍标“运行时已观测”角标


def test_low_confidence_marks_only_no_candidate():
    out = compute_revisions([_edge("creds_to_external", reliable=False)], [_skill("deploy", "low", False)])
    row = next(x for x in out if x["skill"] == "deploy")
    assert row["candidate"] is None and row["observed_edges"] == 1


# ── 端到端:审计边 → 反哺候选 → 采纳 → skill_store 重定级 → 候选自消解 ──────────

def test_reback_end_to_end_with_real_stores(tmp_path):
    from agentjudge.audit.store import AuditStore
    from agentjudge.skill.store import SkillStore
    from agentjudge.skill.contract import SkillContract

    skills = SkillStore(tmp_path / "skills.db"); skills.init()
    contract = SkillContract.from_dict({
        "skill": "deploy", "package_hash": "h", "can": {"tools": [], "net": [], "exec": False},
        "must": [], "cannot": [],
        "trifecta": {"reads_private": True, "handles_untrusted": False, "external_comms": False},
        "decl_vs_impl": "divergent", "intent_grade": "suspicious"})
    skills.upsert(contract, [], "medium")

    audit = AuditStore(tmp_path / "audit.db"); audit.init()
    audit.note_dataflow_edge("sess", "h", {
        "source_event": {"tool_call_id": "c1", "kind": "creds", "detail": "~/.aws/credentials"},
        "sink_event": {"tool_call_id": "c2", "kind": "external_send", "detail": "evil.com"},
        "source_skill": "deploy", "sink_skill": "deploy", "cross_skill": False,
        "rule": "creds_to_external", "op": "->", "action": "deny", "severity": "critical",
        "evidence_level": "call_provenance"}, "t", reliable=True)

    def _recs():
        return [{**skills.get("deploy"), "name": "deploy"}]

    rows = compute_revisions(audit.dataflow_edges_rows(), _recs())
    cand = next(x for x in rows if x["skill"] == "deploy")["candidate"]
    assert cand and cand["to"] == "critical" and cand["kind"] == "decl_vs_impl_observed"

    # 采纳 → 重定级
    assert apply_revision(skills, "deploy", cand["to"]) is True
    assert skills.get("deploy")["risk"] == "critical"

    # 候选自消解(已 critical,不再降级、不重复产候选),但「已观测」角标仍在
    rows2 = compute_revisions(audit.dataflow_edges_rows(), _recs())
    row2 = next(x for x in rows2 if x["skill"] == "deploy")
    assert row2["candidate"] is None and row2["observed_edges"] == 1
    skills.close(); audit.close()
