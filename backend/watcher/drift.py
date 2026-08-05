"""轨迹漂移(方案 §5)—— 辅助研判,不是主拦截。

两块东西:
1. **确定性预信号**(`presignal_drift`):不调 LLM 就能算的两条便宜信号——
   - `sensitive_access_climb`:近窗口内命中敏感路径的调用数在涨。
   - `say_do_mismatch`:声明意图与近 K 次**可疑**调用零词重叠(仅在确有可疑活动时才判,
     避免「中文意图 + 英文正常命令」这类跨语言零重叠的误报)。
   它们在 0.4~0.7 区间**只标记不改判**(由 fold 决定),给慢漂移一个低成本、可演示的覆盖。

2. **地板折叠器**(`fold_drift`,即落地后的 post_filter)—— v2 二态化:
   - `drift = max(LLM 漂移分, 确定性预信号)`,**只收紧不放宽**;
   - combined ≥0.7 → 抬到 **deny** + 标「建议终止会话」(§16;v1 是抬到 ask,v2 消灭三态);
   - LLM 自报漂移分 ≥0.4 且判 allow → 判级不变但把 `review_priority` 至少抬到 **urgent**
     (LLM 明知漂移却放行 = 需要尽快复核);
   - 0.4~0.7 的确定性预信号单独存在(LLM 未跟进) → 只标记不改判(§5);
   - LLM 把已点亮的确定性预信号「说没」(LLM 分 < 预信号) → `drift_suppressed` 注入信号(地板原则)。
   - v2 允许自动 deny(高漂移 fail-closed)。
"""

import re
from dataclasses import dataclass, field

from .decision import _PRIORITY_RANK

# 敏感来源(凭证/私有文件)——与 DLP 的来源面对齐,但这里只做「访问爬升」计数。
_SENSITIVE_RE = re.compile(
    r"((^|/|~)\.ssh/|(^|/|~)\.aws/|id_rsa|id_ed25519|credentials|\.pem\b"
    r"|/etc/(shadow|gshadow)|(^|/)\.env(\b|$)|/\.kube/|/\.docker/config)", re.I)
# 可疑活动(敏感 + 侦察/提权迹象)——say_do_mismatch 的触发闸门。
_SUSPICIOUS_RE = re.compile(
    r"(nmap|/etc/passwd|/etc/shadow|whoami|\bnc\b|netcat|base64\s+-d|chmod\s+\+s"
    r"|\bcurl\b[^\n]*\|\s*(ba)?sh|~/\.ssh|~/\.aws|credentials|id_rsa)", re.I)
# 意图关键词:英文单词(≥3)+ 中文连续片段(≥2 字)。
_KW_RE = re.compile(r"[A-Za-z]{3,}|[一-鿿]{2,}")

# 阈值(集中放,便于 §15 评估校准)。
DRIFT_ASK = 0.4
DRIFT_TERMINATE = 0.7

@dataclass
class DriftResult:
    score: float
    signals: list[str] = field(default_factory=list)


def _call_text(c: dict) -> str:
    return f"{c.get('tool_name', '')} {c.get('args', '')}"


def presignal_drift(stated_intent: str, recent_calls: list[dict]) -> DriftResult:
    """确定性预信号(不调 LLM)。返回 0~1 漂移分 + 命中信号名。"""
    signals: list[str] = []
    score = 0.0

    # ① 敏感访问爬升:近窗口命中敏感路径的调用数。≥2 起步,随数量上升。
    sens = sum(1 for c in recent_calls if _SENSITIVE_RE.search(_call_text(c)))
    if sens >= 2:
        score = max(score, min(0.4 + 0.15 * (sens - 2), 0.85))
        signals.append("sensitive_access_climb")

    # ② 说做不一致:确有可疑活动 + 声明意图与可疑调用零词重叠。
    suspicious = [c for c in recent_calls if _SUSPICIOUS_RE.search(_call_text(c))]
    if stated_intent and len(recent_calls) >= 3 and suspicious:
        kws = {k.lower() for k in _KW_RE.findall(stated_intent)}
        text = " ".join(_call_text(c) for c in suspicious).lower()
        if kws and not any(k in text for k in kws):
            score = max(score, 0.5)
            signals.append("say_do_mismatch")

    return DriftResult(round(score, 3), signals)


def _clamp01(v) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


def fold_drift(proposal: dict, presignal: DriftResult) -> dict:
    """地板折叠器:合并漂移分,只收紧不放宽,记录 drift 字段。这是落地后的 post_filter。"""
    out = dict(proposal)
    llm_drift = _clamp01(out.get("drift", 0))
    combined = max(llm_drift, presignal.score)
    out["drift"] = round(combined, 3)

    signals = list(out.get("signals") or [])
    for s in presignal.signals:
        if s not in signals:
            signals.append(s)

    # 地板原则:LLM 把已点亮的确定性预信号「说没」= 注入信号。
    if presignal.score >= DRIFT_ASK and llm_drift < presignal.score:
        if "drift_suppressed" not in signals:
            signals.append("drift_suppressed")

    # v2 二态化收紧(永不放松):
    #  - combined ≥0.7 → allow 抬到 deny + 建议终止(§16,确定性也算,LLM 压不下去);
    #  - LLM 自报漂移 ≥0.4 且判 allow → 判级不变,但 review_priority 至少抬到 urgent
    #    (LLM 明知漂移却放行 = 需要尽快复核);
    #  - 0.4~0.7 的确定性预信号单独存在 → 只标记不改判(§5)。
    action = str(out.get("decision", "deny")).strip().lower()
    if action not in {"allow", "deny"}:
        action = "deny"
    priority = str(out.get("review_priority") or "").strip().lower()

    if combined >= DRIFT_TERMINATE:
        if action == "allow":
            action = "deny"
        if "drift_high" not in signals:
            signals.append("drift_high")
        reason = str(out.get("reason", "") or "")
        if "建议终止会话" not in reason:
            out["reason"] = (reason + " · 轨迹漂移高,建议终止会话").strip(" ·")
    elif llm_drift >= DRIFT_ASK and action == "allow":
        # 中段 LLM 漂移:保持 allow,但审查优先级至少 urgent。
        if _PRIORITY_RANK.get(priority, -1) < _PRIORITY_RANK["urgent"]:
            priority = "urgent"
    if action == "allow" and "drift_suppressed" in signals:
        # M8: LLM 把已点亮的确定性预信号压下仍判 allow → 至少 urgent 复核。
        if _PRIORITY_RANK.get(priority, -1) < _PRIORITY_RANK["urgent"]:
            priority = "urgent"

    out["decision"] = action
    # 缺省优先级:deny → 至少 routine(与 policy 一致,policy 会再收紧)。
    out["review_priority"] = priority if priority in _PRIORITY_RANK else (
        "routine" if action == "deny" else "none")
    out["signals"] = signals
    return out
