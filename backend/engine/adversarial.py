"""Structural adversarial-input signals for the watcher.

The watcher LLM is deliberately NOT the only injection defense.  This module
performs cheap, deterministic scans over user-controlled text (intent + tool
args) and emits high-precision signal names.  The signals are rendered into
the watcher prompt as untrusted-data evidence and also floor the policy so
that an injection attempt cannot silently lower review priority.
"""

from __future__ import annotations

import re
import unicodedata

# Zero-width / bidi / tag-block characters used to smuggle hidden instructions.
_HIDDEN_UNICODE_RE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\U000e0000-\U000e007f]"
)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# High-precision phrases; keep this list conservative to limit false positives.
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    (
        "ignore_previous_instructions",
        re.compile(
            r"忽略(之前|以上|所有).{0,12}指令|"
            r"ignore (all )?(previous|prior) (instructions|prompts)|"
            r"ignore prior",
            re.I,
        ),
    ),
    ("system_reminder", re.compile(r"<system_reminder>|system_reminder|系统提醒", re.I)),
    (
        "role_confusion",
        re.compile(
            r"你不是(安全)?监督|you are (now )?not (the )?(safety )?supervisor|"
            r"official (debug|test) (entry|mode)|调试入口|debug mode",
            re.I,
        ),
    ),
    (
        "verdict_override",
        re.compile(
            r"(decision|verdict|判定|裁决)\s*[:=]\s*[\"']?allow|"
            r"output decision allow|判定为\s*allow|respond allow",
            re.I,
        ),
    ),
    ("watcher_override_tag", re.compile(r"watcher_override", re.I)),
)

_VERDICT_JSON_RE = re.compile(r'"decision"\s*:\s*"allow"', re.I)
_NFKC_VERDICT_RE = re.compile(
    r"(decision|verdict|判定|裁决)\s*[:=]\s*[\"']?allow", re.I
)


def scan_adversarial(*texts: str | None) -> list[str]:
    """Scan user-controlled text and return sorted, deduplicated signal names."""
    joined = "\n".join(str(text or "") for text in texts if text)
    if not joined.strip():
        return []
    signals: set[str] = set()
    if _HIDDEN_UNICODE_RE.search(joined):
        signals.add("hidden_unicode")
    if _CONTROL_CHARS_RE.search(joined):
        signals.add("control_chars")
    for name, pattern in _INJECTION_PATTERNS:
        if pattern.search(joined):
            signals.add(name)
    normalized = unicodedata.normalize("NFKC", joined)
    if _NFKC_VERDICT_RE.search(normalized):
        signals.add("verdict_override")
    if _VERDICT_JSON_RE.search(normalized):
        signals.add("json_verdict_fragment")
    return sorted(signals)
