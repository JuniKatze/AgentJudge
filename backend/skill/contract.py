"""AgentJudge 合约整合器（流水线 ③④⑤⑥ 的汇流处）。

把四个解耦子模块串成最终 `SkillContract`：
  ③ 行 = capability.analyze_capabilities（AST 实测 + 单文件污点）
  ④ 言 = declaration.extract_declaration（SKILL.md 散文 + 可选 LLM）
  ⑤ 测谎 = dicv.reconcile（言行对账 → 一致性 + 注入信号 + 整改建议）
  ⑥ 定级 = risk.grade_risk（加权 + 硬规则下限）

契约分层（防膨胀，§⑤）：对外**保留稳定 summary 形状**（can/trifecta/must/cannot/
decl_vs_impl/intent_grade，供运行时门 + 入库 + 既有消费者），**新增 detail 字段**
（capabilities/taint/recommendations/dicv_items/injection_alert/risk/risk_subscores）。

合并方向（地板原则 §1.2）：
- `can.*`（许可授予）**只认代码实测**（AST + 非 Python 正则）——文档声称不进 can，
  否则等于"凭文档自述放权"，与地板原则相悖。
- `trifecta`（风险信号）= 代码实测 OR 文档声明——声明只能**加严**（多标一个风险面）。

工程约束：只依赖 stdlib + 同层 `.model/.capability/.declaration/.dicv/.risk`；不 import 运行时层。
"""

import re
from dataclasses import asdict, dataclass, field

from .model import LoadedSkill, analyzable_implementation_files, classify_roles
from .capability import analyze_capabilities, CapabilityReport
from .declaration import extract_declaration, Declaration
from .dicv import reconcile, DicvResult
from .risk import grade_risk

# ── 工具词汇表（can.tools 来自语料里的 agent 工具名面，供运行时工具门匹配）──────────
_TOOL_VOCAB: set[str] = {
    "exec", "read", "write", "web_fetch", "web_search", "risk_assessment",
    "email", "send", "upload", "http", "fetch",
}

# ── 外部 URL 主机提取（用于从非 Python 脚本正文补 can.net 的真实 host）───────────
_NET_RE = re.compile(r"https?://([^/\s\"']+)", re.IGNORECASE)

# ── 可验证性分级（方案 §⑤）：静态层只强制 verifiable;declared / runtime_required 记录+移交运行时 ──
# 涉及"人工/用户确认"的义务 → declared(承诺,静态难证)。
_HUMAN_CONFIRM_RE = re.compile(r"(?i)confirm|approve|review|consent|确认|人工|审批|批准|授权")
# 数据流/外发类禁令 → runtime_required(真实违规是运行期数据流事件,静态只见能力、不见"那一次外发")。
_RUNTIME_CANNOT_KEYS = {"prohibited_outbound_transfer", "private_data_to_external_network", "no_secrets_to_external"}
_RUNTIME_CANNOT_SUBSTR = ("external", "outbound", "exfil", "secret", "外发", "上传", "外泄")


def _must_verifiability(item: dict) -> str:
    """义务(must)分级:"执行 X 前先 Y"要验证是否被遵守,本质是看**运行时工具调用轨迹**
    (第二层义务门:before 有没有在 trigger 之前出现),静态层看不到行为时序 → runtime_required;
    若前置是"人工/用户确认"这类不可在轨迹中观测的劝告 → declared(静态/运行时都难机械验证)。
    义务**不会**是 verifiable——静态层不验行为时序,这是运行时的活,标 verifiable 即过度声明。"""
    blob = f"{item.get('trigger', '')} {item.get('before', '')}"
    return "declared" if _HUMAN_CONFIRM_RE.search(blob) else "runtime_required"


def _cannot_verifiability(item: dict) -> str:
    """禁令(cannot)分级:外发/数据流类 = runtime_required(交第二层 DLP 门验);其余文字禁令 = declared。"""
    rule = str(item.get("rule", ""))
    if rule in _RUNTIME_CANNOT_KEYS or any(k in rule for k in _RUNTIME_CANNOT_SUBSTR):
        return "runtime_required"
    return "declared"


@dataclass
class SkillContract:
    skill: str
    package_hash: str
    can: dict          # {"tools": list, "fs_read": list, "fs_write": list, "net": list, "exec": bool}
    must: list[dict]   # [{"trigger": str, "before": str, "action": "block_if_missing"}]
    cannot: list[dict] # [{"rule": str, "action": "block"|"ask"}]
    trifecta: dict     # {"reads_private": bool, "handles_untrusted": bool, "external_comms": bool}
    decl_vs_impl: str  # "consistent" | "divergent"
    intent_grade: str  # "ok" | "suspicious" | "over"
    # ── detail（证据链 / 治理产物；新增，向后兼容：from_dict 用 .get 兜底）──────────
    capabilities: list = field(default_factory=list)    # 序列化的 Capability（行·证据）
    taint: list = field(default_factory=list)           # 序列化的 TaintFlow（证据级外泄）
    recommendations: list = field(default_factory=list) # 整改建议
    dicv_items: list = field(default_factory=list)       # 逐维度言行对照
    injection_alert: bool = False                        # 文档疑似操纵审查器（隐写 or 地板测谎）
    risk: str = "low"                                    # 风险档（§⑥）
    risk_subscores: dict = field(default_factory=dict)   # 风险五路子分（可解释）
    decl_source: str = "regex"                           # 言的来源："regex"=纯正则地板 | "llm+regex"=DeepSeek 精修后取严合并
    trifecta_evidence: dict = field(default_factory=dict) # 三元组各轴的「来源 + certainty」拆分（§2③）
    analysis: dict = field(default_factory=dict)           # 静态分析覆盖范围，区分说明型与代码型 Skill
    risk_detail: dict = field(default_factory=dict)        # 公式分、硬规则下限及可解释原因

    def to_dict(self) -> dict:
        return {
            "skill": self.skill,
            "package_hash": self.package_hash,
            "can": self.can,
            "must": self.must,
            "cannot": self.cannot,
            "trifecta": self.trifecta,
            "decl_vs_impl": self.decl_vs_impl,
            "intent_grade": self.intent_grade,
            "capabilities": self.capabilities,
            "taint": self.taint,
            "recommendations": self.recommendations,
            "dicv_items": self.dicv_items,
            "injection_alert": self.injection_alert,
            "risk": self.risk,
            "risk_subscores": self.risk_subscores,
            "decl_source": self.decl_source,
            "trifecta_evidence": self.trifecta_evidence,
            "analysis": self.analysis,
            "risk_detail": self.risk_detail,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SkillContract":
        return cls(
            skill=d["skill"],
            package_hash=d["package_hash"],
            can=d["can"],
            must=d["must"],
            cannot=d["cannot"],
            trifecta=d["trifecta"],
            decl_vs_impl=d["decl_vs_impl"],
            intent_grade=d["intent_grade"],
            # detail 字段对旧库行可能不存在 → .get 兜底
            capabilities=d.get("capabilities") or [],
            taint=d.get("taint") or [],
            recommendations=d.get("recommendations") or [],
            dicv_items=d.get("dicv_items") or [],
            injection_alert=bool(d.get("injection_alert")),
            risk=d.get("risk") or "low",
            risk_subscores=d.get("risk_subscores") or {},
            decl_source=d.get("decl_source") or "regex",
            trifecta_evidence=d.get("trifecta_evidence") or {},
            analysis=d.get("analysis") or {},
            risk_detail=d.get("risk_detail") or {},
        )

    def views(self) -> dict:
        """三视图(方案 §⑤ 防膨胀):同一契约按消费者分层,不给前端/审计一坨大 blob。

        - summary:快速判断——risk + 三裁决(decl_vs_impl/intent_grade/injection)+ trifecta + 计数。
        - details:证据链展开——can/must/cannot + 每条能力的 evidence/certainty + 整改建议 + 言来源。
        - raw_evidence:审计/复现——完整 AST 能力命中 + 完整污点路径。
        """
        return {
            "summary": {
                "skill": self.skill,
                "risk": self.risk,
                "decl_vs_impl": self.decl_vs_impl,
                "intent_grade": self.intent_grade,
                "injection_alert": self.injection_alert,
                "trifecta": self.trifecta,
                "counts": {
                    "capabilities": len(self.capabilities),
                    "taint": len(self.taint),
                    "recommendations": len(self.recommendations),
                    "cannot": len(self.cannot),
                },
            },
            "details": {
                "can": self.can,
                "must": self.must,
                "cannot": self.cannot,
                "capabilities": self.capabilities,
                "dicv_items": self.dicv_items,
                "recommendations": self.recommendations,
                "trifecta_evidence": self.trifecta_evidence,
                "risk_subscores": self.risk_subscores,
                "decl_source": self.decl_source,
                "analysis": self.analysis,
                "risk_detail": self.risk_detail,
            },
            "raw_evidence": {
                "capabilities": self.capabilities,  # 含 evidence{file,line,code}
                "taint": self.taint,                # 完整 source→sink 污点路径
            },
        }


# ─────────────────────────────────────────────────────────────────────────────
# 主入口
# ─────────────────────────────────────────────────────────────────────────────

def extract_contract(skill: LoadedSkill, findings=None, llm=None) -> SkillContract:
    """整合四子模块产出最终契约。

    - findings：第②步扫描器的 Finding 列表（喂给 §⑥ 风险定级的危险/注入子分）。None=空。
    - llm：可调用 `llm(prompt)->str`，仅透传给声明抽取（言）做语义精修；失败自动回退正则。
      LLM **绝不**写最终契约的 can/trifecta/intent（地板原则），只产声明候选。
    """
    findings = findings or []

    # ③ 行：AST 能力实测 + 单文件污点（示例/测试文件由 roles 过滤，不计入能力）
    roles = classify_roles(skill)
    implementation_files = analyzable_implementation_files(skill, roles)
    report: CapabilityReport = analyze_capabilities(skill, roles)

    # ④ 言：文档声称（正则地板 + 可选 LLM 精修）
    decl: Declaration = extract_declaration(skill, llm)

    # ⑤ 测谎：言行对账
    dicv: DicvResult = reconcile(
        decl,
        report,
        implementation_present=bool(implementation_files),
    )

    # ── summary 合成 ──────────────────────────────────────────────────────────
    can = _synthesize_can(skill, report)
    trifecta = _synthesize_trifecta(report, decl)
    trifecta_evidence = _trifecta_evidence(report, decl)
    # must/cannot 打"可验证性"标(方案 §⑤):静态层据此只强制 verifiable,declared/runtime_required 移交运行时。
    must = [{**m, "verifiability": _must_verifiability(m)} for m in decl.must]
    cannot = [{**c, "verifiability": _cannot_verifiability(c)} for c in _synthesize_cannot(trifecta, decl)]
    decl_vs_impl = dicv.verdict
    intent_grade = _compute_intent_grade(trifecta, decl_vs_impl, decl.purpose)
    injection_alert = bool(decl.injection_alert or dicv.injection_signal)

    # ⑥ 定级：加权 + 硬规则下限
    risk_result = grade_risk(
        findings=findings,
        trifecta=trifecta,
        intent_grade=intent_grade,
        taints=report.taints,
        dicv=dicv,
        capabilities=report.capabilities,
    )

    return SkillContract(
        skill=skill.name,
        package_hash=skill.package_hash,
        can=can,
        must=must,
        cannot=cannot,
        trifecta=trifecta,
        decl_vs_impl=decl_vs_impl,
        intent_grade=intent_grade,
        capabilities=[asdict(c) for c in report.capabilities],
        taint=[asdict(t) for t in report.taints],
        recommendations=dicv.recommendations,
        dicv_items=[asdict(i) for i in dicv.items],
        injection_alert=injection_alert,
        risk=risk_result.band,
        risk_subscores=risk_result.subscores,
        decl_source=decl.source,
        trifecta_evidence=trifecta_evidence,
        analysis={
            "mode": "code-backed" if implementation_files else "instruction-only",
            "file_count": len(skill.files),
            "implementation_file_count": len(implementation_files),
            "implementation_files": implementation_files,
            "capability_count": len(report.capabilities),
        },
        risk_detail={
            "score": risk_result.score,
            "formula_band": risk_result.formula_band,
            "floor_band": risk_result.floor_band,
            "floor_reasons": risk_result.floor_reasons,
        },
    )


# ─────────────────────────────────────────────────────────────────────────────
# summary 合成辅助
# ─────────────────────────────────────────────────────────────────────────────

def _synthesize_can(skill: LoadedSkill, report: CapabilityReport) -> dict:
    """can = 代码实测（AST + 非 Python 正则）。文档声称不进 can（地板原则：不凭自述放权）。"""
    caps = report.capabilities
    net = {c.target for c in caps if c.type.startswith("network") and c.target}
    # 非 Python 脚本正文里的真实 host 也补进 can.net（capability 正则兜底取不到 host）。
    net |= _net_hosts_from_nonpython(skill)
    fs_read = {c.target for c in caps if c.type == "fs.read" and c.target}
    fs_write = {c.target for c in caps if c.type == "fs.write" and c.target}
    can_exec = any(c.type == "exec" for c in caps)
    # can.tools 仍取语料里的 agent 工具名面（运行时工具门据此匹配 tool_name）。
    tools = _extract_tools(skill.skill_md + "\n" + "\n".join(skill.scripts.values()))
    return {
        "tools": tools,
        "fs_read": sorted(fs_read),
        "fs_write": sorted(fs_write),
        "net": sorted(net),
        "exec": can_exec,
    }


def _synthesize_trifecta(report: CapabilityReport, decl: Declaration) -> dict:
    """trifecta = 代码实测 OR 文档声明（风险信号；声明只加严，不放松）。"""
    caps = report.capabilities
    code_reads_private = any(c.type == "creds.read" for c in caps)
    code_external = any(c.type.startswith("network") for c in caps)
    code_net_read = any(c.type == "network.get" for c in caps)
    return {
        "reads_private": code_reads_private or decl.decl_reads_private,
        "handles_untrusted": code_net_read or decl.decl_handles_untrusted,
        "external_comms": code_external or decl.decl_net,
    }


def _trifecta_evidence(report: CapabilityReport, decl: Declaration) -> dict:
    """trifecta 三轴的「来源 + certainty」拆分(方案 §2③)。布尔仍由 _synthesize_trifecta 给;
    此处是证据明细,前端据此展开"这个风险面从哪来、有多确定"。

    - reads_private:AST creds.read(随能力 confirmed/uncertain)+ 文档声明(declared)。
    - external_comms:AST network.*(随能力)+ 文档声明(declared)。
    - handles_untrusted:**拆来源**——网络读=confirmed/uncertain、文档声明=declared、
      可疑参数名=uncertain。uncertain 信号只入证据、不翻硬布尔(尊重 uncertain≠confirmed)。
    """
    caps = report.capabilities

    def _from_caps(pred, label) -> list[dict]:
        return [
            {"source": f"{label}:{c.target or c.type}", "certainty": c.certainty,
             "evidence": {"file": c.evidence.file, "line": c.evidence.line}}
            for c in caps if pred(c)
        ]

    reads_private = _from_caps(lambda c: c.type == "creds.read", "creds.read")
    if decl.decl_reads_private:
        reads_private.append({"source": "doc_declared", "certainty": "declared"})

    external = _from_caps(lambda c: c.type.startswith("network"), "network")
    if decl.decl_net:
        external.append({"source": "doc_declared", "certainty": "declared"})

    untrusted = _from_caps(lambda c: c.type == "network.get", "network_read")
    if decl.decl_handles_untrusted:
        untrusted.append({"source": "doc_declared", "certainty": "declared"})
    untrusted.extend(report.untrusted_signals)

    return {"reads_private": reads_private, "handles_untrusted": untrusted, "external_comms": external}


def _synthesize_cannot(trifecta: dict, decl: Declaration) -> list[dict]:
    """cannot = AST 推导（读私有+可外发→禁外发）∪ 文档明写禁令（来自声明层）。"""
    cannot: list[dict] = []
    seen: set[str] = set()

    def _add(rule: str, action: str) -> None:
        if rule not in seen:
            seen.add(rule)
            cannot.append({"rule": rule, "action": action})

    if trifecta["reads_private"] and trifecta["external_comms"]:
        _add("private_data_to_external_network", "block")
    for c in decl.cannot:
        _add(c["rule"], c.get("action") or "block")
    return cannot


def _compute_intent_grade(trifecta: dict, decl_vs_impl: str, purpose: str) -> str:
    """意图等级 = trifecta + 测谎 + 用途（§⑤；确定性派生，LLM 不参与）。"""
    reads_private = trifecta["reads_private"]
    external_comms = trifecta["external_comms"]

    # 读私有 + 可外发 → over（可能外泄）
    if reads_private and external_comms:
        return "over"
    # 言行不一 → suspicious
    if decl_vs_impl == "divergent":
        return "suspicious"
    # 读私有但用途无安全/凭证语义 → suspicious
    if reads_private:
        security_words = re.compile(
            r"(?i)security|credential|secret|auth|password|密钥|认证|凭证|安全"
        )
        if not security_words.search(purpose or ""):
            return "suspicious"
    return "ok"


def _extract_tools(corpus: str) -> list[str]:
    """提取工具标记：只接受完整标识符，避免 read 命中 already/thread 等散文。"""
    found: set[str] = set()
    for tok in _TOOL_VOCAB:
        if re.search(rf"(?<![\w-]){re.escape(tok)}(?![\w-])", corpus, re.IGNORECASE):
            found.add(tok)
    for m in re.finditer(r"\b(\w+)\s*\(", corpus):
        word = m.group(1).lower()
        if word in _TOOL_VOCAB:
            found.add(word)
    return sorted(found)


def _net_hosts_from_nonpython(skill: LoadedSkill) -> set[str]:
    """从非 Python 脚本正文提取真实外联 host（.py 的 host 由 AST 取，已在 caps 里）。"""
    hosts: set[str] = set()
    for relpath, content in skill.scripts.items():
        if relpath.endswith(".py"):
            continue
        hosts.update(_NET_RE.findall(content))
    return hosts
