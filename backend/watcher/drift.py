"""Trajectory drift evidence generation.

This module never changes the final action. It combines deterministic and LLM
drift observations into signals consumed by the single supervision policy.
"""

import re
from dataclasses import dataclass, field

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

# 阈值集中放置,便于统一评估校准。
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
    """Combine drift observations and emit evidence for policy arbitration."""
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

    if combined >= DRIFT_TERMINATE:
        if "drift_high" not in signals:
            signals.append("drift_high")
    if llm_drift >= DRIFT_ASK and "llm_drift_elevated" not in signals:
        signals.append("llm_drift_elevated")
    out["signals"] = signals
    return out
