"""Watcher 调用诊断：进程内环形缓冲 + 发送字段脱敏。

只保留最近 N 条，不落库；记录实际使用模型、耗时预算、结构化错误、降级原因和
脱敏后的发送字段摘要，供系统设置页排查 Watcher 行为（DESIGN §15 第 6 项）。
"""

from __future__ import annotations

import re
from collections import deque
from typing import Any

DEFAULT_LIMIT = 200

# 常见密钥形态 → ***（用于"脱敏后的发送字段"，避免诊断里回显敏感内容）。
_SECRET_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"(sk-[A-Za-z0-9_-]{8,})", re.I),
    re.compile(r"(ghp_[A-Za-z0-9]{20,})", re.I),
    re.compile(r"(github_pat_[A-Za-z0-9_]{20,})", re.I),
    re.compile(r"(AKIA[0-9A-Z]{16})"),
    re.compile(r"(xox[baprs]-[0-9A-Za-z-]{10,})"),
    re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{0,200})", re.I),
    re.compile(r"(\b(?:authorization|api[_-]?key|password|secret|token)\b\s*[:=]\s*\S+)", re.I),
    # 常见环境变量形态(export DB_PASSWORD=... / AWS_SECRET_ACCESS_KEY=...)与裸 JWT。
    re.compile(
        r"(?i)(AWS_SECRET_ACCESS_KEY|DB_PASSWORD|MYSQL_PWD|PGPASSWORD|REDIS_PASSWORD|"
        r"SMTP_PASSWORD|FEISHU_WEBHOOK|GITHUB_TOKEN|SLACK_TOKEN)\s*[:=]\s*\S+"
    ),
    re.compile(r"(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"),
)


def mask_secrets(text: Any, max_len: int = 400) -> str:
    """替换常见密钥形态并按长度截断。非字符串输入先转字符串。"""
    value = str(text or "")
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub("***", value)
    if len(value) > max_len:
        value = value[:max_len] + "…"
    return value


class WatcherDiagnostics:
    """进程内最近调用诊断缓冲（最多 DEFAULT_LIMIT 条）。"""

    def __init__(self, limit: int = DEFAULT_LIMIT):
        self._entries: deque[dict] = deque(maxlen=max(10, int(limit)))

    def record(self, entry: dict) -> None:
        if isinstance(entry, dict):
            self._entries.appendleft(entry)

    def recent(self, limit: int = 50) -> list[dict]:
        return list(self._entries)[: max(1, min(DEFAULT_LIMIT * 2, int(limit)))]

    def clear(self) -> None:
        self._entries.clear()
