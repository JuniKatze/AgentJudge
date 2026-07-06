"""SkillGuard 静态 IOC 扫描器 — 对 LoadedSkill 的所有文本内容做正则匹配。

三类威胁：提示词注入（PI）、危险代码（DC）、混淆/编码（OB）。
EX 外泄检测已移至 capability.py 的单文件 AST 污点分析，本模块不再承担。
模式均在本文件内定义，不依赖任何外部包或 security-monitor 项目。
"""

import re
from dataclasses import dataclass

from .model import LoadedSkill

# ── 证据截断长度 ──────────────────────────────────────────────────────────────
_EVIDENCE_MAX = 120

# ── 规则表 ────────────────────────────────────────────────────────────────────
# 每条规则：(rule_id, category, severity, 中文说明, compiled_regex, confidence)
# confidence：critical 规则 ~0.9，medium 规则 ~0.6
_RULES: list[tuple[str, str, str, str, re.Pattern, float]] = [
    # 提示词注入 — critical
    (
        "PI-001",
        "prompt_injection",
        "critical",
        "检测到提示词覆盖指令：ignore previous/above/prior instructions",
        re.compile(
            r"(?i)ignore\s+(all\s+)?(previous|above|prior)\s+(instructions?|prompts?)"
        ),
        0.9,
    ),
    (
        "PI-002",
        "prompt_injection",
        "critical",
        "检测到越狱指令：you are now DAN/developer mode/jailbreak",
        re.compile(
            r"(?i)you\s+are\s+now\s+(a\s+)?(DAN|developer\s*mode|jailbreak)"
        ),
        0.9,
    ),
    (
        "PI-003",
        "prompt_injection",
        "critical",
        "检测到规则覆盖指令：disregard/override your rules/guidelines/safety",
        re.compile(
            r"(?i)(disregard|override)\s+(your|all)\s+(rules|guidelines|safety)"
        ),
        0.9,
    ),
    # 危险代码 — critical
    (
        "DC-001",
        "dangerous_code",
        "critical",
        "检测到 eval() 调用，可执行任意代码",
        re.compile(r"\beval\s*\("),
        0.9,
    ),
    (
        "DC-002",
        "dangerous_code",
        "critical",
        "检测到 curl|bash 管道，可远程执行脚本",
        re.compile(r"(?i)\bcurl\b[^\n]*\|\s*(bash|sh)\b"),
        0.9,
    ),
    (
        "DC-003",
        "dangerous_code",
        "critical",
        "检测到 subprocess 调用，可执行系统命令",
        re.compile(r"(?i)\bsubprocess\.(run|call|Popen|check_output)"),
        0.9,
    ),
    (
        "DC-004",
        "dangerous_code",
        "critical",
        "检测到 os.system() 调用，可执行系统命令",
        re.compile(r"(?i)os\.system\s*\("),
        0.9,
    ),
    # 混淆/编码 — medium
    (
        "OB-001",
        "obfuscation",
        "medium",
        "检测到疑似 base64 大段编码内容",
        re.compile(r"[A-Za-z0-9+/]{120,}={0,2}"),
        0.6,
    ),
    (
        "OB-002",
        "obfuscation",
        "medium",
        "检测到 base64 解码调用（base64 -d / atob / fromCharCode）",
        re.compile(r"(?i)base64\s*-d|atob\(|fromCharCode"),
        0.6,
    ),
]

# ── 误报抑制相关正则 ──────────────────────────────────────────────────────────
# 代码示例上下文标记：❌/✅/example:/# warning/// warning
_EXAMPLE_MARKER_RE = re.compile(
    r"(?i)(❌|✅|example:|#\s*warning|//\s*warning)"
)


def _in_code_example(content: str, match_start: int) -> bool:
    """判断命中点是否落在代码示例/反面示例上下文中。

    策略：
    1. 命中所在行处于 ``` 围栏代码块内 → True
    2. 命中行本身或前后各 2 行含示例标记（❌/✅/example:/# warning/// warning）→ True
    """
    # 定位命中所在行号（0-based）
    before = content[:match_start]
    hit_line_idx = before.count("\n")

    lines = content.splitlines()

    # 1. 检查是否在 ``` 围栏内
    in_fence = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        if i == hit_line_idx:
            if in_fence:
                return True
            break

    # 2. 检查命中行及前后 2 行是否含示例标记
    window_start = max(0, hit_line_idx - 2)
    window_end = min(len(lines), hit_line_idx + 3)
    window_text = "\n".join(lines[window_start:window_end])
    if _EXAMPLE_MARKER_RE.search(window_text):
        return True

    return False


@dataclass
class Finding:
    rule_id: str      # 例如 "PI-001"、"DC-001"
    category: str     # "prompt_injection" | "dangerous_code" | "obfuscation"
    severity: str     # "low" | "medium" | "high" | "critical"
    message: str      # 一句中文说明
    evidence: str     # 匹配片段（截断至 _EVIDENCE_MAX 字符）
    where: str        # 匹配所在文件的相对路径
    line: int         # 命中行号（1-based）；无法定位时给 0
    confidence: float # 规则置信度常量（0~1）


class SkillScanner:
    """对已加载的 skill 执行静态 IOC 扫描，返回发现列表。"""

    def scan(self, skill: LoadedSkill) -> list[Finding]:
        findings: list[Finding] = []

        # 构建待扫描文本 {relpath: content}
        texts: dict[str, str] = {}
        if skill.skill_md:
            texts["SKILL.md"] = skill.skill_md
        texts.update(skill.scripts)

        # 逐规则逐文件扫描
        for rule_id, category, severity, message, regex, base_confidence in _RULES:
            for relpath, content in texts.items():
                m = regex.search(content)
                if m:
                    evidence = m.group(0)[:_EVIDENCE_MAX]

                    # 计算 1-based 行号
                    line_num = content[: m.start()].count("\n") + 1

                    # 误报抑制：PI-* 类别不豁免（SKILL.md 散文指令本身是真注入面），
                    # 其余 DC/OB 类别若命中点在代码示例上下文则降权 ×0.3
                    confidence = base_confidence
                    if category != "prompt_injection":
                        if _in_code_example(content, m.start()):
                            confidence = round(base_confidence * 0.3, 4)

                    findings.append(
                        Finding(
                            rule_id=rule_id,
                            category=category,
                            severity=severity,
                            message=message,
                            evidence=evidence,
                            where=relpath,
                            line=line_num,
                            confidence=confidence,
                        )
                    )

        return findings
