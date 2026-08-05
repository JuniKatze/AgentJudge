"""Bounded regular-expression matching for administrator/Watcher rules.

Compilation is limited separately by rule length/admission checks. Every match
uses ``regex``'s native timeout so a pattern that evades those conservative
checks still cannot monopolise the event-loop thread.
"""

from __future__ import annotations

import regex

MATCH_TIMEOUT_SECONDS = 0.02


class RegexMatchTimeout(RuntimeError):
    pass


def compile_pattern(pattern: str, flags: int = 0) -> regex.Pattern:
    return regex.compile(pattern, flags)


def search_with_timeout(
    compiled: regex.Pattern, text: str, timeout: float = MATCH_TIMEOUT_SECONDS,
):
    try:
        return compiled.search(text, timeout=max(0.000001, float(timeout)))
    except TimeoutError as exc:
        raise RegexMatchTimeout("regular expression match exceeded its time budget") from exc


RegexError = regex.error
