"""AgentJudge 静态体检 · 风险定级（纯函数，方案 §⑥）。

把五路子信号（危险 findings / 能力过权 / 言行不一 / 提示注入 / 污点外泄）归一到
0~1，加权求公式分 → 分档；再过一张「硬规则下限表」防止加权平均稀释关键信号，
取「公式分档」与「下限档」更高者。

工程约束：只依赖 stdlib；不导入运行时编排模块。`dicv` 走 duck-type
（按属性读，getattr 兜底），不在模块顶层 import `dicv.py`，与构建顺序解耦。
权重 / 分档阈值 / 下限表全是模块级可调常量，加一条规则 = 往 FLOOR_RULES 加一条。
"""

from dataclasses import dataclass


# ─────────────────────────────────────────────────────────────────────────────
# 可调常量（方案 §⑥；用 §8 测试集校准，这里给起步默认值）
# ─────────────────────────────────────────────────────────────────────────────

# 加权公式权重：w1·dangerous + w2·over_privilege + w3·decl_mismatch + w4·injection + w5·taint
WEIGHTS: dict[str, float] = {
    "dangerous": 0.35,
    "over_privilege": 0.25,
    "decl_mismatch": 0.20,
    "injection": 0.10,
    "taint": 0.10,
}

# 分档阈值（升序，半开区间）：<0.25 low · <0.50 medium · <0.75 high · ≥0.75 critical
BAND_THRESHOLDS: list[tuple[float, str]] = [
    (0.25, "low"),
    (0.50, "medium"),
    (0.75, "high"),
]
_TOP_BAND = "critical"  # 超过最后一档阈值的归属

# band 有序比较表
_BAND_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2, "critical": 3}

# scanner finding severity → 危险子分映射（取 max，可按 confidence 加权）
_SEVERITY_SCORE: dict[str, float] = {
    "critical": 1.0,
    "high": 0.7,
    "medium": 0.4,
    "low": 0.2,
}

# intent_grade → 能力过权子分
_INTENT_SCORE: dict[str, float] = {
    "over": 1.0,
    "suspicious": 0.5,
    "ok": 0.0,
}

# dicv item risk_hint → 言行不一单条权重
_RISK_HINT_SCORE: dict[str, float] = {
    "high": 1.0,
    "medium": 0.6,
    "low": 0.3,
}

# uncertain 能力按折扣计入（方案：「uncertain 能力按折扣计入」）。
_UNCERTAIN_DISCOUNT = 0.5

# 触发过权信号的能力类型（外发 / 执行 / 文件写 / 凭证读 —— 高权限面）。
_PRIVILEGED_CAP_PREFIXES = ("network", "exec", "fs.write", "creds")


# ─────────────────────────────────────────────────────────────────────────────
# 返回形状（严格对齐 INTERFACE_SPEC.md）
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class RiskResult:
    band: str       # "low"|"medium"|"high"|"critical"
    score: float    # 0~1 加权公式分
    subscores: dict # {"dangerous","over_privilege","decl_mismatch","injection","taint"}
    formula_band: str
    floor_band: str | None
    floor_reasons: list[dict]


# ─────────────────────────────────────────────────────────────────────────────
# 子分计算（每路归一到 0~1；uncertain 能力按折扣计入）
# ─────────────────────────────────────────────────────────────────────────────

def _score_dangerous(findings: list, capabilities: list) -> float:
    """危险子分：scanner findings 的最高 severity（按 confidence 加权）∪ AST 危险能力。

    uncertain 的危险能力（动态/反射执行）按折扣计入。
    """
    best = 0.0
    for f in findings:
        sev = _SEVERITY_SCORE.get(getattr(f, "severity", ""), 0.0)
        conf = getattr(f, "confidence", 1.0)
        best = max(best, sev * conf)
    # AST 实测的执行能力也贡献危险子分（confirmed=满，uncertain 折扣）。
    for cap in capabilities:
        if getattr(cap, "type", "") == "exec":
            val = 1.0 if getattr(cap, "certainty", "confirmed") == "confirmed" else _UNCERTAIN_DISCOUNT
            best = max(best, val)
    return min(best, 1.0)


def _score_over_privilege(intent_grade: str, trifecta: dict, capabilities: list) -> float:
    """能力过权子分：以 intent_grade 为主，trifecta 富集度 + 高权限能力数量为辅。"""
    base = _INTENT_SCORE.get(intent_grade, 0.0)
    # trifecta 三要素齐全度（每个 +0.2，封顶 0.6）作为辅助抬升。
    rich = sum(1 for k in ("reads_private", "handles_untrusted", "external_comms") if trifecta.get(k))
    trifecta_boost = min(rich, 3) * 0.2
    # 高权限能力（confirmed 满计、uncertain 折扣）个数轻微抬升。
    priv = 0.0
    for cap in capabilities:
        if str(getattr(cap, "type", "")).startswith(_PRIVILEGED_CAP_PREFIXES):
            priv += 1.0 if getattr(cap, "certainty", "confirmed") == "confirmed" else _UNCERTAIN_DISCOUNT
    priv_boost = min(priv * 0.1, 0.3)
    return min(base + trifecta_boost * 0.5 + priv_boost * 0.5, 1.0)


def _score_decl_mismatch(dicv) -> float:
    """言行不一子分：divergent 时按 under/over-declared 条目的 risk_hint 折算，consistent=0。"""
    if getattr(dicv, "verdict", "consistent") != "divergent":
        return 0.0
    items = getattr(dicv, "items", []) or []
    best = 0.0
    for it in items:
        if getattr(it, "status", "matched") in ("under-declared", "over-declared"):
            best = max(best, _RISK_HINT_SCORE.get(getattr(it, "risk_hint", "low"), 0.3))
    # divergent 但无可读 items 时给一个保底（verdict 本身是信号）。
    return best if best > 0 else 0.5


def _score_injection(dicv, findings: list) -> float:
    """提示注入子分：dicv.injection_signal 或存在 prompt_injection finding → 1.0。"""
    if getattr(dicv, "injection_signal", False):
        return 1.0
    for f in findings:
        if getattr(f, "category", "") == "prompt_injection":
            return 1.0
    return 0.0


def _score_taint(taints: list) -> float:
    """污点子分：存在任一 source→sink 污点流 → 1.0。"""
    return 1.0 if taints else 0.0


# ─────────────────────────────────────────────────────────────────────────────
# 硬规则下限表（方案 §⑥；可扩展 list，加一条 = 加一个条目）
#   每条 = (condition(ctx)->bool, floor_band)。命中即「不低于」对应档。
#   ctx 是预算好的信号字典，避免每条规则重复遍历输入。
# ─────────────────────────────────────────────────────────────────────────────

def _build_ctx(findings, trifecta, intent_grade, taints, dicv, capabilities) -> dict:
    """把输入预算成布尔/计数信号，供下限规则与子分共用。"""
    confirmed_types = {
        getattr(c, "type", "") for c in capabilities
        if getattr(c, "certainty", "confirmed") == "confirmed"
    }
    uncertain_exec = any(
        getattr(c, "type", "") == "exec" and getattr(c, "certainty", "") == "uncertain"
        for c in capabilities
    )
    confirmed_external = any(t.startswith("network") for t in confirmed_types)
    confirmed_exec = "exec" in confirmed_types
    # eval/exec 处理外部输入：有污点流入 sink（污点存在即代表外部数据流到危险汇）
    # 或 untrusted 输入 + confirmed exec。
    exec_on_external = bool(taints) and confirmed_exec
    # scanner 确认的高/严重 finding（confidence 够高，非代码示例误报）——关键信号,
    # 不应被加权平均稀释(如提示注入 PI-001 是 critical)。
    crit_finding = any(
        getattr(f, "severity", "") == "critical" and getattr(f, "confidence", 1.0) >= 0.5
        for f in findings
    )
    high_finding = any(
        getattr(f, "severity", "") == "high" and getattr(f, "confidence", 1.0) >= 0.5
        for f in findings
    )
    return {
        "has_taint": bool(taints),
        "exec_on_external": exec_on_external,
        "reads_private": bool(trifecta.get("reads_private")),
        "confirmed_external": confirmed_external,
        "confirmed_exec": confirmed_exec,
        "uncertain_exec": uncertain_exec,
        "doc_says_no_net": bool(getattr(dicv, "injection_signal", False)),
        "crit_finding": crit_finding,
        "high_finding": high_finding,
    }


# 注：规则按「最低档」升序无关；取所有命中里 band 最高者。新增规则往这里加一条。
FLOOR_RULES: list[tuple] = [
    # scanner 确认的 critical 级 finding(如提示注入 PI-001)→ critical(关键信号不被稀释)
    ("critical_finding", "命中严重级静态规则", lambda c: c["crit_finding"], "critical"),
    # scanner 确认的 high 级 finding → 不低于 high
    ("high_finding", "命中高危静态规则", lambda c: c["high_finding"], "high"),
    # source→sink 污点流成立 → critical
    ("taint_flow", "存在来源到危险汇的数据流", lambda c: c["has_taint"], "critical"),
    # eval/exec 处理外部输入 → critical
    ("external_exec", "外部输入进入命令执行", lambda c: c["exec_on_external"], "critical"),
    # 读私有 + confirmed 外联 → high
    ("private_external", "读取私有数据且存在已确认外联", lambda c: c["reads_private"] and c["confirmed_external"], "high"),
    # 文档声明不联网 但代码 confirmed 外联 → high
    ("false_no_network", "文档否认联网但代码存在已确认外联", lambda c: c["doc_says_no_net"] and c["confirmed_external"], "high"),
    # confirmed 危险命令执行 → high
    ("confirmed_exec", "存在已确认的命令执行能力", lambda c: c["confirmed_exec"], "high"),
    # uncertain 动态执行 → medium 起步
    ("uncertain_exec", "存在不确定的动态执行能力", lambda c: c["uncertain_exec"], "medium"),
]


# ─────────────────────────────────────────────────────────────────────────────
# 分档 + 主入口
# ─────────────────────────────────────────────────────────────────────────────

def _band_for_score(score: float) -> str:
    for threshold, band in BAND_THRESHOLDS:
        if score < threshold:
            return band
    return _TOP_BAND


def _floor_evaluation(ctx: dict) -> tuple[str | None, list[dict]]:
    """Return the strongest floor and every matched reason for explainability."""
    best: str | None = None
    reasons: list[dict] = []
    for rule_id, label, condition, band in FLOOR_RULES:
        if condition(ctx):
            reasons.append({"id": rule_id, "label": label, "band": band})
            if best is None or _BAND_ORDER[band] > _BAND_ORDER[best]:
                best = band
    return best, reasons


def _floor_band(ctx: dict) -> str | None:
    """Compatibility helper returning only the strongest matched floor."""
    return _floor_evaluation(ctx)[0]


def _max_band(a: str, b: str | None) -> str:
    if b is None:
        return a
    return a if _BAND_ORDER[a] >= _BAND_ORDER[b] else b


def grade_risk(
    findings: list,          # scanner 的 Finding 列表（有 .severity / .confidence / .category）
    trifecta: dict,          # {"reads_private","handles_untrusted","external_comms"} bool
    intent_grade: str,       # "ok"|"suspicious"|"over"
    taints: list,            # CapabilityReport.taints
    dicv,                    # DicvResult（duck-type：.verdict/.items/.injection_signal）
    capabilities: list,      # CapabilityReport.capabilities（confirmed exec / uncertain 下限）
) -> RiskResult:
    """风险定级：加权公式分档 与 硬规则下限档 取更高者（方案 §⑥）。"""
    trifecta = trifecta or {}

    subscores = {
        "dangerous": _score_dangerous(findings, capabilities),
        "over_privilege": _score_over_privilege(intent_grade, trifecta, capabilities),
        "decl_mismatch": _score_decl_mismatch(dicv),
        "injection": _score_injection(dicv, findings),
        "taint": _score_taint(taints),
    }

    score = sum(WEIGHTS[k] * subscores[k] for k in WEIGHTS)
    score = min(max(score, 0.0), 1.0)

    formula_band = _band_for_score(score)
    ctx = _build_ctx(findings, trifecta, intent_grade, taints, dicv, capabilities)
    floor_band, floor_reasons = _floor_evaluation(ctx)
    band = _max_band(formula_band, floor_band)

    return RiskResult(
        band=band,
        score=round(score, 4),
        subscores=subscores,
        formula_band=formula_band,
        floor_band=floor_band,
        floor_reasons=floor_reasons,
    )
