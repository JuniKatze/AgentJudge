"""统一脱敏工具(展示/广播/日志/导出四通道共用)。

策略:审计数据库保存原始事实(权威),展示/广播/日志/导出按策略脱敏。
``redact_params`` 用于实时广播与导出;``redact_text`` 用于日志;键名敏感或
内容命中密钥形态的值一律掩码,长字符串截断。
"""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEY_HINTS = (
    "api", "key", "token", "password", "secret", "credential",
    "authorization", "private", "passwd",
)

_SECRET_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"(sk-[A-Za-z0-9_-]{8,})", re.I),
    re.compile(r"(ghp_[A-Za-z0-9]{20,})", re.I),
    re.compile(r"(github_pat_[A-Za-z0-9_]{20,})", re.I),
    re.compile(r"(AKIA[0-9A-Z]{16})"),
    re.compile(r"(xox[baprs]-[0-9A-Za-z-]{10,})"),
    re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{0,300})", re.I),
    re.compile(r"(\b(?:authorization|api[_-]?key|password|secret|token|passwd)\b\s*[:=]\s*\S+)", re.I),
    # 常见环境变量形态(export DB_PASSWORD=... / AWS_SECRET_ACCESS_KEY=...,
    # 前缀下划线处无词边界,\b 无法命中)与裸 JWT。
    re.compile(
        r"(?i)(AWS_SECRET_ACCESS_KEY|DB_PASSWORD|MYSQL_PWD|PGPASSWORD|REDIS_PASSWORD|"
        r"SMTP_PASSWORD|FEISHU_WEBHOOK|GITHUB_TOKEN|SLACK_TOKEN)\s*[:=]\s*\S+"
    ),
    re.compile(r"(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"),
)

_LONG_STRING = re.compile(r"[A-Za-z0-9+/_\-]{40,}")


def _key_is_sensitive(key: str) -> bool:
    lowered = str(key or "").lower()
    return any(hint in lowered for hint in _SENSITIVE_KEY_HINTS)


def redact_text(value: Any, max_len: int = 300) -> str:
    """掩码文本中的密钥形态并截断。"""
    text = str(value or "")
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("***", text)
    # 超长连续串（疑似内联密钥/密文）也掩码，避免绕过上述精确形态。
    text = _LONG_STRING.sub(
        lambda m: m.group(0)[:8] + "…" + m.group(0)[-2:], text
    )
    if len(text) > max_len:
        text = text[:max_len] + "…"
    return text


def redact_params(params: Any, depth: int = 0) -> Any:
    """递归脱敏参数结构：敏感键直接掩码，其余按内容脱敏，长串截断。"""
    if depth > 6:
        return "…"
    if isinstance(params, dict):
        out: dict[str, Any] = {}
        for key, value in params.items():
            if _key_is_sensitive(str(key)):
                out[str(key)] = "***"
            else:
                out[str(key)] = redact_params(value, depth + 1)
        return out
    if isinstance(params, list):
        return [redact_params(value, depth + 1) for value in params][:50]
    if isinstance(params, str):
        return redact_text(params)
    return params
