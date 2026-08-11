"""Stable fingerprints for the database state covered by a backup."""

from __future__ import annotations

import hashlib


_QUERIES = {
    "migrations": """
        SELECT row_to_json(t)::text FROM (
          SELECT name, checksum FROM schema_migrations ORDER BY name
        ) t
    """,
    "config": """
        SELECT row_to_json(t)::text FROM (
          SELECT id, config, version FROM config_global ORDER BY id
        ) t
    """,
    "sessions": """
        SELECT row_to_json(t)::text FROM (
          SELECT session_id, host_id, host_name, agent_id, system_prompt,
                 started_at, ended_at FROM sessions ORDER BY session_id
        ) t
    """,
    "decisions": """
        SELECT row_to_json(t)::text FROM (
          SELECT host_id, tool_call_id, state, version, context, request_event,
                 rule, outcome, decided_by, reason, decision_id, delivery_status
          FROM approval_states ORDER BY host_id, tool_call_id
        ) t
    """,
    "decision_history": """
        SELECT row_to_json(t)::text FROM (
          SELECT id, host_id, tool_call_id, from_state, to_state, version,
                 actor, reason FROM approval_state_changes ORDER BY id
        ) t
    """,
    "audit_rows": """
        SELECT row_to_json(t)::text FROM (
          SELECT id, session_id, session_seq, host_id, host_name, ts, tool_name,
                 args, rule_hit, watcher_decision, severity, confidence,
                 watcher_reason, watcher_reasoning, final_action, final_reason,
                 decided_by, tool_call_id, session_source, gate_latency_ms,
                 group_id, config_version, rule_versions, review_priority,
                 agent_trace, hmac, hmac_version
          FROM tool_calls ORDER BY id
        ) t
    """,
    "reviews": """
        SELECT row_to_json(t)::text FROM (
          SELECT id, tool_call_id, host_id, session_id, priority, state,
                 decision, reason, severity, confidence, agent_trace, precontext,
                 resolved_by, resolution, note
          FROM review_items ORDER BY id
        ) t
    """,
    "audit_tips": """
        SELECT row_to_json(t)::text FROM (
          SELECT session_id, count, tip, mac FROM audit_tips ORDER BY session_id
        ) t
    """,
}


async def capture_state(connection) -> dict[str, dict[str, str | int]]:
    state = {}
    for name, query in _QUERIES.items():
        rows = [str(row[0]) for row in await connection.fetch(query)]
        digest = hashlib.sha256()
        for row in rows:
            encoded = row.encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
        state[name] = {"count": len(rows), "sha256": digest.hexdigest()}
    return state


async def capture_drill_fixture(connection) -> dict:
    session_id = "restore-drill-session"
    return {
        "config_marker": await connection.fetchval(
            "SELECT config #>> '{notify,publicBaseUrl}' FROM config_global WHERE id=1"
        ) or "",
        "session_id": session_id,
        "audit_actions": [
            str(row["final_action"])
            for row in await connection.fetch(
                "SELECT final_action FROM tool_calls WHERE session_id=$1 "
                "ORDER BY session_seq", session_id,
            )
        ],
        "decision": await connection.fetchval(
            "SELECT state || ':' || outcome FROM approval_states "
            "WHERE host_id='restore-drill-host' AND tool_call_id='restore-drill-call-2'"
        ) or "",
        "review": await connection.fetchval(
            "SELECT state || ':' || resolution FROM review_items "
            "WHERE tool_call_id='restore-drill-call-2'"
        ) or "",
    }


def require_named_drill_fixture(value: dict) -> None:
    expected = {
        "config_marker": "https://restore-drill.invalid/fixture",
        "session_id": "restore-drill-session",
        "audit_actions": ["allow", "deny", "deny"],
        "decision": "closed:deny",
        "review": "resolved:confirmed",
    }
    if value != expected:
        raise RuntimeError("restored named drill fixture is missing or changed")


def require_nonempty_restore_fixture(state: dict) -> None:
    required = {
        "migrations": 1,
        "config": 1,
        "sessions": 1,
        "decisions": 1,
        "decision_history": 2,
        "audit_rows": 3,
        "reviews": 1,
        "audit_tips": 1,
    }
    missing = [
        f"{name}<{minimum}"
        for name, minimum in required.items()
        if int((state.get(name) or {}).get("count") or 0) < minimum
    ]
    if missing:
        raise RuntimeError("backup lacks required nonempty evidence: " + ", ".join(missing))
