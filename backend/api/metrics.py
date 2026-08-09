"""Low-cardinality operational metric rendering."""

from __future__ import annotations

from typing import Mapping


def _label(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")


def prometheus_text(
    audit_stats: Mapping,
    approval_counts: Mapping,
    host_status: Mapping,
    timeout_counts: Mapping,
    watcher_stats: Mapping,
) -> str:
    lines = [
        "# HELP agentjudge_tool_calls_total Supervised tool calls persisted in the audit log.",
        "# TYPE agentjudge_tool_calls_total counter",
        f"agentjudge_tool_calls_total {int(audit_stats.get('total') or 0)}",
        "# HELP agentjudge_decisions_total Final decisions by action.",
        "# TYPE agentjudge_decisions_total counter",
        f'agentjudge_decisions_total{{action="allow"}} {int(audit_stats.get("allowed") or 0)}',
        f'agentjudge_decisions_total{{action="deny"}} {int(audit_stats.get("denied") or 0)}',
        f'agentjudge_decisions_total{{action="escalate"}} {int(audit_stats.get("escalated") or 0)}',
        "# HELP agentjudge_audit_sessions Current audit session rows.",
        "# TYPE agentjudge_audit_sessions gauge",
        f"agentjudge_audit_sessions {int(audit_stats.get('sessions') or 0)}",
        "# HELP agentjudge_approvals Approval protocol records by state.",
        "# TYPE agentjudge_approvals gauge",
    ]
    for state, count in sorted(approval_counts.items()):
        lines.append(f'agentjudge_approvals{{state="{_label(state)}"}} {int(count)}')

    status_counts: dict[str, int] = {}
    for status in host_status.values():
        key = str(status or "unknown")
        status_counts[key] = status_counts.get(key, 0) + 1
    lines.extend([
        "# HELP agentjudge_pointer_hosts Pointer hosts by connection state.",
        "# TYPE agentjudge_pointer_hosts gauge",
    ])
    for status, count in sorted(status_counts.items()):
        lines.append(f'agentjudge_pointer_hosts{{status="{_label(status)}"}} {count}')

    lines.extend([
        "# HELP agentjudge_timeout_events_total Timeout/escalation events by kind.",
        "# TYPE agentjudge_timeout_events_total counter",
    ])
    for kind, count in sorted(timeout_counts.items()):
        lines.append(f'agentjudge_timeout_events_total{{kind="{_label(kind)}"}} {int(count)}')

    lines.extend([
        "# HELP agentjudge_watcher_outcomes_total Watcher diagnostics by outcome.",
        "# TYPE agentjudge_watcher_outcomes_total counter",
    ])
    for outcome, count in sorted((watcher_stats.get("byOutcome") or {}).items()):
        lines.append(
            f'agentjudge_watcher_outcomes_total{{outcome="{_label(outcome)}"}} {int(count)}'
        )
    avg_latency = float(watcher_stats.get("avgLatencyMs") or 0)
    if avg_latency:
        lines.extend([
            "# HELP agentjudge_watcher_latency_ms Average watcher latency.",
            "# TYPE agentjudge_watcher_latency_ms gauge",
            f"agentjudge_watcher_latency_ms {avg_latency}",
        ])
    return "\n".join(lines) + "\n"
