"""规则模式解释（纯函数，无 IO、无 LLM）。

对候选/影子规则生成操作员可读的解释：规则针对什么样的命令形态、依据什么来源、
存在哪些过宽/冲突/误报风险、当前治理建议是什么。

解释只用于辅助人工审核，不改变裁决逻辑，也不自动激活任何规则。
"""

from __future__ import annotations

import re

from .learning import admission_conflicts, promotion_advice, validate_pattern

# pattern 子串/正则 → 可读目标描述（按出现顺序匹配，命中即说明该 pattern 关注的形态）。
_TARGET_HINTS: tuple[tuple[str, str], ...] = (
    (r"/etc/shadow", "读取系统口令哈希（/etc/shadow）"),
    (r"/etc/passwd", "读取系统用户清单（/etc/passwd）"),
    (r"rm\s+-rf", "递归强制删除（rm -rf）"),
    (r"mkfs", "格式化/重建文件系统（mkfs）"),
    (r"chmod\s+777", "放开全部权限（chmod 777）"),
    (r"chown", "修改文件属主（chown）"),
    (r"sudo", "提权执行（sudo）"),
    (r"curl|wget", "从网络拉取内容（curl/wget）"),
    (r"base64", "Base64 编解码（常见混淆手段）"),
    (r"python\s+-c", "内联执行 Python 代码"),
    (r"bash\s+-c", "内联执行 Shell 命令"),
    (r"history", "读取命令历史"),
    (r"\.aws|credentials", "读取云/本地凭据"),
    (r"ssh\b", "SSH 连接/隧道"),
)

_ADVICE_LABEL = {"promote": "建议晋升", "observe": "继续观察", "reject": "建议拒绝"}
_ACTION_LABEL = {"deny": "阻断", "inspect": "交 Watcher 深度检查"}


def _match_targets(pattern: str) -> list[str]:
    targets: list[str] = []
    for hint, label in _TARGET_HINTS:
        try:
            if re.search(hint, pattern, re.IGNORECASE):
                targets.append(label)
        except re.error:
            continue
    return targets


def _shape(pattern: str) -> str:
    """把正则简化成可读的命令形态：去转义/量词/字符类，保留关键字。"""
    text = pattern
    text = re.sub(r"\\(?:[.*+?^${}()|[\]\\])", "", text)
    text = re.sub(r"\(\?:|\)|\{[^}]*\}", "", text)
    text = re.sub(r"[.+*?^$|\[\]()]", " ", text)
    return re.sub(r"\s+", " ", text).strip() or pattern


def explain_pattern(rule: dict) -> dict:
    """为一条候选/影子规则生成解释 dict（结构见返回字段，均可直接 JSON 序列化）。"""
    pattern = str(rule.get("pattern") or "")
    tool = str(rule.get("source_tool") or rule.get("tool_selector") or "*")
    action = str(rule.get("action") or "deny")
    severity = str(rule.get("severity") or "medium")
    reason = str(rule.get("reason") or "").strip()
    confidence = float(rule.get("confidence") or 0)
    evidence = rule.get("evidence") or []
    shadow_hits = int(rule.get("shadow_hits") or 0)
    false_positives = int(rule.get("false_positives") or 0)

    valid, invalid_note = validate_pattern(pattern)
    warnings: list[str] = []
    risk_factors: list[str] = []
    evidence_notes: list[str] = []

    if not valid:
        warnings.append(f"规则模式不合法（{invalid_note}），无法安全匹配，不能进入生效")
        targets: list[str] = []
        conflicts: list[str] = []
    else:
        targets = _match_targets(pattern)
        conflicts = admission_conflicts(pattern)
        if conflicts:
            sample = "、".join(conflicts[:3])
            warnings.append(f"会命中 {len(conflicts)} 条内置良性命令（过宽风险），如：{sample}")
            risk_factors.append("过宽：pattern 可能误伤正常运维命令")

    fp_feedback = 0
    for entry in evidence:
        if not isinstance(entry, dict):
            continue
        etype = entry.get("type")
        if etype == "conflict_warning":
            for warning in entry.get("warnings") or []:
                if isinstance(warning, str):
                    warnings.append(warning)
        elif etype == "false_positive_feedback":
            fp_feedback += 1
            note = str(entry.get("note") or "").strip()
            evidence_notes.append(f"操作员标记误报{('：' + note) if note else ''}")
        elif etype == "support":
            group_id = str(entry.get("groupId") or "").strip()
            evidence_notes.append(f"同类观测支持（来源组 {group_id[:8] or '未知'}）")
        elif entry.get("toolCallId"):
            evidence_notes.append(
                f"来自 Watcher 对工具调用 {str(entry.get('toolCallId'))[:12]} 的研判"
            )

    if fp_feedback or false_positives:
        risk_factors.append(f"已被操作员标记误报（累计 {false_positives} 次）")

    advice = promotion_advice(
        confidence, shadow_hits, false_positives,
        corpus_hits=len(conflicts),
    )
    advice_label = _ADVICE_LABEL.get(advice["recommendation"], "继续观察")

    parts = [f"工具范围 {tool}，命中后执行「{_ACTION_LABEL.get(action, action)}」"]
    if not valid:
        parts.append(f"。规则模式不合法（{invalid_note}），无法安全匹配")
    elif targets:
        parts.append("；主要针对" + "、".join(targets[:3]))
    else:
        parts.append("；未识别出特定敏感目标，需人工确认")
    if reason:
        parts.append(f"。来源理由：{reason[:120]}")
    summary = "".join(parts) + "。"

    plain = summary + "\n"
    if targets:
        plain += "针对：" + "、".join(targets) + "\n"
    if valid:
        plain += f"命令形态 ≈ {_shape(pattern)}\n"
    for warning in warnings:
        plain += "⚠ " + warning + "\n"
    for risk in risk_factors:
        plain += "风险：" + risk + "\n"
    for note in evidence_notes:
        plain += "依据：" + note + "\n"
    plain += f"治理建议：{advice_label}（{advice['score']:.0f} 分）"

    return {
        "summary": summary,
        "targets": targets,
        "matched_shape": _shape(pattern) if valid else "",
        "risk_factors": risk_factors,
        "warnings": warnings,
        "evidence_notes": evidence_notes,
        "advice": {
            "recommendation": advice["recommendation"],
            "label": advice_label,
            "score": advice["score"],
        },
        "plain": plain,
    }
