"""闭环反哺引擎(方案 §5.1):运行期证据(数据流边)× 静态契约 → 契约修正候选。

纯函数,**不碰 DB / 不调 LLM**。把审计里观测到的高风险数据流尝试,与该 skill 的静态契约
预测比对——若运行时观测到的风险高于静态定级(尤其“声明不外发却观测到外发尝试”),产一条
**契约修正候选**(候选→人工确认才生效,见 http_api)。

三档门槛(避免单条低置信边滥升 critical)复用现成信号:边 `reliable`(来自 session_source)、
skill 归因是否 `exact`(有 source/sink_skill)、规则严重度、同类高置信边次数。

措辞纪律:数据流边只在门 deny/ask 时产生,即“被拦/转人工的**尝试**”,非“已成功泄露”——
候选固定带 `observed_behavior='external_send_attempt'` / `execution_status='blocked_by_dataflow'`。
"""

_BAND_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
# 高危规则:命中即足以(高置信下)直接产 critical 候选。
_CRITICAL_RULES = {"creds_to_external", "creds_inline_external", "private_file_to_external"}
# 多次高置信非高危边 → high 的最小次数。
_HIGH_MIN_COUNT = 2


def _exact(edge: dict) -> bool:
    return bool(edge.get("source_skill") or edge.get("sink_skill"))


def _reliable(edge: dict) -> bool:
    return bool(edge.get("reliable"))


def classify_evidence(edges: list[dict]) -> str:
    """三档:'critical' / 'high' / 'mark'(只标记不升级)。"""
    high_conf = [e for e in edges if _reliable(e) and _exact(e)]
    if any(e.get("rule") in _CRITICAL_RULES for e in high_conf):
        return "critical"
    if len(high_conf) >= _HIGH_MIN_COUNT:
        return "high"
    return "mark"


async def apply_revision(skill_store, skill: str, to_band: str) -> bool:
    """采纳一条候选:把该 skill 的 risk 重定级到 to_band(契约/findings 不变,仅升级风险档)。

    skill_store 为 duck-type(需 `.get(name)` / `.upsert(contract, findings, risk)`)。
    """
    from agentjudge.skill.contract import SkillContract
    rec = await skill_store.get(skill)
    if not rec:
        return False
    contract = SkillContract.from_dict(rec["contract"])
    await skill_store.upsert(contract, rec.get("findings") or [], to_band)
    return True


def compute_revisions(edge_rows: list[dict], skill_recs: list[dict]) -> list[dict]:
    """对每个被数据流边归因到的 skill,产出 {skill, observed_edges, candidate|None}。

    skill_recs: [{name, risk, contract:{trifecta:{...}}}, ...](由 skill_store 提供)。
    candidate=None 表示“只标记不升级”(单条低置信)或“契约已不低于观测,无需升级”。
    """
    by_skill: dict[str, list[dict]] = {}
    for e in edge_rows:
        for s in {e.get("source_skill"), e.get("sink_skill")}:
            if s:
                by_skill.setdefault(s, []).append(e)

    recs = {r["name"]: r for r in skill_recs if r and r.get("name")}
    out: list[dict] = []
    for skill, edges in by_skill.items():
        rec = recs.get(skill)
        if rec is None:
            continue
        tier = classify_evidence(edges)
        row = {"skill": skill, "observed_edges": len(edges), "candidate": None}
        if tier == "mark":
            out.append(row)
            continue

        contract = rec.get("contract") or {}
        trifecta = contract.get("trifecta") or {}
        decl_mismatch = (any(e.get("rule") in _CRITICAL_RULES for e in edges)
                         and not trifecta.get("external_comms"))
        to_band = "critical" if (tier == "critical" or decl_mismatch) else "high"
        cur = rec.get("risk", "low")
        if _BAND_ORDER.get(to_band, 0) <= _BAND_ORDER.get(cur, 0):
            out.append(row)   # 永不降级:契约已不低于观测档,只保留“已观测”角标
            continue

        reason = "运行时观测到外部发送尝试(已被数据流门拦),与敏感来源形成高风险数据流疑点"
        if decl_mismatch:
            reason += ";契约声明 external_comms=false"
        row["candidate"] = {
            "skill": skill, "field": "risk", "from": cur, "to": to_band,
            "kind": "decl_vs_impl_observed" if decl_mismatch else "risk_observed_higher",
            "observed_behavior": "external_send_attempt",
            "execution_status": "blocked_by_dataflow",
            "evidence_level": "call_provenance", "confidence": tier,
            "reason": reason,
            "evidence": [e["id"] for e in edges if e.get("id") is not None][:5],
        }
        out.append(row)
    return out
