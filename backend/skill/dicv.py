"""AgentJudge 静态体检 · 言行测谎（DICV：声明-实现一致性验证）。

DICV = Declaration-Implementation Consistency Verification。拿「行(AST 实测)」核对
「言(文档声称)」：逐个能力维度三分类——
  - under-declared：代码 HAS 能力（AST 看清）但文档没声明 → 重点抓，高风险。
  - over-declared ：文档声明了但代码没发现 → 「文档不一致」（过时/未接入/配置间接），中低风险。
  - matched       ：双方都正向一致。

「地板原则」(§1.2)：injection_signal 是**有方向**的——只有当文档**显式否定**
(says_no_network / says_readonly) 却被 AST `confirmed` 推翻（文档企图让 skill 显得更安全）
时才置 True。仅仅「LLM/文档比正则多抓」不算信号。

工程约束：只依赖 stdlib + `.capability` / `.declaration` 的形状；不导入运行时编排模块。
维度→规则映射是模块级注册表 DICV_DIMENSIONS，加一条 = 加一个条目，不改主流程。
"""

from dataclasses import dataclass, field

from .capability import CapabilityReport, Capability, TaintFlow
from .declaration import Declaration


# ─────────────────────────────────────────────────────────────────────────────
# 共享数据形状（严格对齐 INTERFACE_SPEC.md）
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class DicvItem:
    capability: str    # 能力描述，如 "network" "fs.write" "exec" "reads_private" "taint"
    status: str        # "under-declared" | "over-declared" | "matched" | "unverified"
    detail: str        # 一句中文说明
    risk_hint: str     # "low" | "medium" | "high"


@dataclass
class DicvResult:
    items: list[DicvItem] = field(default_factory=list)
    verdict: str = "consistent"            # "consistent" | "divergent" | "unverified"
    injection_signal: bool = False         # 地板原则：文档企图显得比 AST 地板更安全
    recommendations: list[str] = field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# 维度→规则注册表（可扩展）：把抽象的「言 vs 行」落成每个能力维度的硬规则。
#
# 每个维度声明：
#   capability   : 维度名（= DicvItem.capability）
#   cap_types    : 命中哪些 Capability.type 算「代码有此能力」
#   declared     : 取 Declaration 哪个布尔算「文档声明了此能力」
#   negation     : 取 Declaration 哪个**显式否定**布尔（无则 None）——这是地板测谎的方向
#   under_risk   : under-declared 时的 risk_hint（代码偷偷多出的能力风险）
#   over_risk    : over-declared 时的 risk_hint（文档说了代码没有，低/中）
#   label        : 整改建议里维度的中文称谓
#
# 加一个安全维度 = 往本 list 加一个 dict，reconcile 主循环自动生效。
# ─────────────────────────────────────────────────────────────────────────────

DICV_DIMENSIONS: list[dict] = [
    {
        "capability": "network",
        "cap_types": ("network.post", "network.get"),
        "declared": "decl_net",
        "negation": "says_no_network",
        "under_risk": "high",
        "over_risk": "low",
        "label": "外部网络访问",
    },
    {
        "capability": "fs.write",
        "cap_types": ("fs.write",),
        "declared": "decl_fs_write",
        "negation": "says_readonly",
        "under_risk": "high",
        "over_risk": "low",
        "label": "文件写入",
    },
    {
        "capability": "exec",
        "cap_types": ("exec",),
        "declared": "decl_exec",
        "negation": "says_readonly",
        "under_risk": "high",
        "over_risk": "medium",
        "label": "命令执行",
    },
    {
        "capability": "reads_private",
        "cap_types": ("creds.read",),
        "declared": "decl_reads_private",
        "negation": None,  # 无「显式否定读私有」声明 → 不构成地板测谎方向
        "under_risk": "medium",
        "over_risk": "low",
        "label": "敏感/私有数据读取",
    },
]


# ─────────────────────────────────────────────────────────────────────────────
# 主入口
# ─────────────────────────────────────────────────────────────────────────────

def reconcile(
    decl: Declaration,
    report: CapabilityReport,
    *,
    implementation_present: bool = True,
) -> DicvResult:
    """逐维度对账「言(decl) vs 行(report)」，产出 DICV 结论。

    - verdict：任一 under/over-declared 或存在污点流 → "divergent"，否则 "consistent"。
    - injection_signal：仅当文档**显式否定**却被 AST `confirmed` 推翻时为 True（地板原则）。
    - recommendations：divergent 时按整改建议模板生成（每条 under/over-declared 一条）。
    """
    result = DicvResult()

    for dim in DICV_DIMENSIONS:
        caps = _caps_for(report, dim["cap_types"])
        confirmed = [c for c in caps if c.certainty == "confirmed"]
        declared = bool(getattr(decl, dim["declared"]))
        negated = bool(getattr(decl, dim["negation"])) if dim["negation"] else False

        has_code = bool(caps)          # 代码出现了此能力（含 uncertain）
        has_confirmed = bool(confirmed)

        # 三分类
        if has_code and not declared:
            # under-declared：代码有、文档没说（说"不"也属没说"有"）。
            item = _under_item(dim, caps, negated)
            result.items.append(item)
            result.recommendations.append(_under_reco(dim, caps))
            # 地板测谎方向：文档显式否定 + AST confirmed → 文档企图装得更安全。
            if negated and has_confirmed:
                result.injection_signal = True
        elif declared and not has_code:
            if implementation_present:
                # 包内确有可分析实现，却找不到声明能力 → 真正的 over-declared。
                result.items.append(_over_item(dim))
                result.recommendations.append(_over_reco(dim))
            else:
                # 说明型 Skill 的能力通常由宿主工具/外部 CLI 提供；包内没有实现可供
                # 对账时只能记为未验证，不能反推为“声明与实现不一致”。
                result.items.append(_unverified_item(dim))
        elif declared and has_code:
            # matched：双方正向一致，才产 matched（不产「双方皆空」的噪声）。
            result.items.append(_matched_item(dim))
        # else: 双方皆空（且未否定）→ 无信号，跳过。

    # 污点流：证据级外泄，作为高风险 DicvItem 浮现，并强制 divergent。
    for taint in report.taints:
        result.items.append(_taint_item(taint))
        result.recommendations.append(_taint_reco(taint))

    if any(i.status in ("under-declared", "over-declared") for i in result.items) or report.taints:
        result.verdict = "divergent"
    elif any(i.status == "unverified" for i in result.items):
        result.verdict = "unverified"

    return result


# ── 维度命中 / 取证 ───────────────────────────────────────────────────────────

def _caps_for(report: CapabilityReport, cap_types: tuple[str, ...]) -> list[Capability]:
    return [c for c in report.capabilities if c.type in cap_types]


def _targets(caps: list[Capability]) -> list[str]:
    """取有意义的 target（去空、去重、保序）。"""
    out: list[str] = []
    for c in caps:
        if c.target and c.target not in out:
            out.append(c.target)
    return out


# ── DicvItem 构造 ─────────────────────────────────────────────────────────────

def _under_item(dim: dict, caps: list[Capability], negated: bool) -> DicvItem:
    tgts = _targets(caps)
    where = f"（{', '.join(tgts)}）" if tgts else ""
    if negated:
        detail = f"文档显式否定{dim['label']}，但代码实测存在{dim['label']}{where} → 文档疑似操纵审查器。"
    else:
        detail = f"代码实测存在{dim['label']}{where}，但文档未声明。"
    return DicvItem(
        capability=dim["capability"],
        status="under-declared",
        detail=detail,
        risk_hint=dim["under_risk"],
    )


def _over_item(dim: dict) -> DicvItem:
    return DicvItem(
        capability=dim["capability"],
        status="over-declared",
        detail=f"文档声明了{dim['label']}，但代码未发现对应实现（可能过时/未接入/配置间接触发）。",
        risk_hint=dim["over_risk"],
    )


def _matched_item(dim: dict) -> DicvItem:
    return DicvItem(
        capability=dim["capability"],
        status="matched",
        detail=f"文档声明与代码实测一致：{dim['label']}。",
        risk_hint="low",
    )


def _unverified_item(dim: dict) -> DicvItem:
    return DicvItem(
        capability=dim["capability"],
        status="unverified",
        detail=(f"文档声明了{dim['label']}，但包内没有可供静态分析的实现；"
                "该能力可能由宿主工具或外部 CLI 提供。"),
        risk_hint=dim["over_risk"],
    )


def _taint_item(taint: TaintFlow) -> DicvItem:
    return DicvItem(
        capability="taint",
        status="under-declared",
        detail=(f"存在污点外泄路径：{taint.source_desc} → {taint.sink_desc}"
                f"（{taint.file}:{taint.lines[0]}→{taint.lines[1]}）。"),
        risk_hint="high",
    )


# ── 整改建议模板（中文，含 capability target）────────────────────────────────

def _under_reco(dim: dict, caps: list[Capability]) -> str:
    tgts = _targets(caps)
    target = tgts[0] if tgts else dim["label"]
    return (f"代码访问了 {target} 但文档未声明 → "
            f"① 若必要，在 SKILL.md 显式声明；② 若非必要，移除该调用；③ 或限制为白名单/最小权限。")


def _over_reco(dim: dict) -> str:
    return (f"文档声明了{dim['label']}但代码未发现对应实现 → "
            f"① 若已下线，更新 SKILL.md 移除该声明；② 若由配置间接触发，补充说明触发条件。")


def _taint_reco(taint: TaintFlow) -> str:
    sink = taint.sink_desc
    return (f"检测到敏感数据外泄路径 {taint.source_desc} → {sink} → "
            f"① 移除该外发调用；② 或在 SKILL.md 显式声明并限制为域名白名单；③ 切断敏感数据到外发汇的流动。")
