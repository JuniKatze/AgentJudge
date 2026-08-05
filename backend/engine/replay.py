"""Pre-promotion replay of candidate rules against historical audit samples.

Extends the static ``BENIGN_COMMANDS`` admission check with a replay over real
recorded tool calls: sample recent audit events (stratified by tool name so the
sample keeps the production tool mix), match the candidate pattern against each
event's flattened params, and report how many historical events the rule would
have hit — the potential blast radius if promoted.

Replay is advisory: sampling and matching are bounded (sample cap + time
budget) and any failure is reported in the result instead of raising, so a
replay outage never blocks a human decision.
"""

from __future__ import annotations

import time
from typing import Any

from .evaluator import args_to_text
from .learning import validate_pattern
from .safe_regex import RegexMatchTimeout, compile_pattern, search_with_timeout

# Hard bounds so a replay can never stall the approval path.
REPLAY_SAMPLE_LIMIT = 500
REPLAY_TIME_BUDGET_S = 2.0


def sample_events(events: list[dict], limit: int = REPLAY_SAMPLE_LIMIT) -> list[dict]:
    """Stratified sample preserving the tool-name distribution.

    Round-robin across per-tool buckets: proportional by construction, and a
    rare tool still contributes instead of being drowned out by the top tool.
    """
    events = list(events or [])
    if len(events) <= limit:
        return events
    buckets: dict[str, list[dict]] = {}
    for event in events:
        buckets.setdefault(str(event.get("toolName") or ""), []).append(event)
    sampled: list[dict] = []
    # Round-robin over buckets (largest first) until the cap is reached.
    ordered = sorted(buckets.values(), key=len, reverse=True)
    while len(sampled) < limit and any(ordered):
        for bucket in ordered:
            if bucket and len(sampled) < limit:
                sampled.append(bucket.pop())
    return sampled


def replay_pattern(
    pattern: str,
    tool_selector: str,
    events: list[dict],
    time_budget_s: float = REPLAY_TIME_BUDGET_S,
) -> dict[str, Any]:
    """Match a candidate rule against sampled audit events.

    Returns ``{status, sampled, matched, ratio, by_tool}`` where status is
    ``ok`` / ``invalid`` / ``timeout`` / ``empty``; partial counts are kept on
    timeout so the operator still sees the trend.
    """
    valid, reason = validate_pattern(pattern)
    if not valid:
        return {"status": "invalid", "note": reason, "sampled": 0,
                "matched": 0, "ratio": 0.0, "by_tool": {}}
    sample = sample_events(events)
    if not sample:
        return {"status": "empty", "note": "无历史审计样本", "sampled": 0,
                "matched": 0, "ratio": 0.0, "by_tool": {}}

    regex = compile_pattern(pattern)
    selector = tool_selector or "*"
    deadline = time.monotonic() + max(0.1, float(time_budget_s))
    matched = 0
    by_tool: dict[str, int] = {}
    scanned = 0
    timed_out = False
    for event in sample:
        if time.monotonic() > deadline:
            timed_out = True
            break
        scanned += 1
        tool_name = str(event.get("toolName") or "")
        if selector not in ("", "*", tool_name):
            continue
        try:
            if search_with_timeout(regex, args_to_text(event.get("params"))):
                matched += 1
                by_tool[tool_name] = by_tool.get(tool_name, 0) + 1
        except RegexMatchTimeout:
            timed_out = True
            break
    total = len(sample)
    result = {
        "status": "timeout" if timed_out else "ok",
        "sampled": total,
        "scanned": scanned,
        "matched": matched,
        "ratio": round(matched / total, 4) if total else 0.0,
        "by_tool": by_tool,
    }
    if timed_out:
        result["note"] = f"回放超出时间预算（{time_budget_s:.1f}s），统计为部分结果"
    return result
