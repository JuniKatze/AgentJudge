"""审计导出（DESIGN §15 第 8 项）：JSON 数据包 + 独立 HTML 报告。

复用核心事实（会话、trace、完整性校验结果），不引入新的领域模型。
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import Any


def build_export_payload(sessions: list, integrity: dict, range_key: str) -> dict:
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "range": range_key,
        "integrity": integrity,
        "session_count": len(sessions),
        "sessions": sessions,
    }


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _table(rows: list[dict], columns: list[tuple[str, str]]) -> str:
    head = "".join(f"<th>{_esc(label)}</th>" for _, label in columns)
    body = ""
    for row in rows:
        cells = "".join(f"<td>{_esc(row.get(key))}</td>" for key, _ in columns)
        body += f"<tr>{cells}</tr>"
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body or '<tr><td colspan=\"%d\">无数据</td></tr>' % len(columns)}</tbody></table>"


def render_audit_html(payload: dict) -> str:
    integrity = payload.get("integrity") or {}
    integrity_text = (
        f"通过（{integrity.get('verified', 0)}/{integrity.get('total', 0)} 条校验）"
        if integrity.get("ok")
        else f"断裂：第 {integrity.get('brokenAt')} 处"
    )

    session_rows = []
    for entry in payload.get("sessions") or []:
        session = entry.get("session") or {}
        trace = entry.get("trace") or {}
        session_rows.append({
            "session_id": session.get("session_id"),
            "host": session.get("host_name") or session.get("host_id"),
            "agent": session.get("agent_id") or session.get("principal") or "",
            "started": session.get("started_at") or session.get("created_at") or "",
            "calls": len(trace.get("calls") or []) if isinstance(trace, dict) else 0,
        })

    sections = [
        "<h2>导出信息</h2>",
        _table([{
            "time": payload.get("exported_at"),
            "range": payload.get("range"),
            "sessions": payload.get("session_count"),
            "integrity": integrity_text,
        }], [("time", "导出时间"), ("range", "时间范围"),
             ("sessions", "会话数"), ("integrity", "审计完整性")]),
        "<h2>会话清单</h2>",
        _table(session_rows, [
            ("session_id", "会话 ID"), ("host", "主机"), ("agent", "发起人"),
            ("started", "开始时间"), ("calls", "调用数"),
        ]),
    ]
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>AgentJudge 审计导出</title>
<style>
  body{{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;margin:2rem;color:#1f2937;background:#fff}}
  h1{{font-size:1.4rem}} h2{{font-size:1.05rem;margin-top:1.5rem;border-bottom:1px solid #e5e7eb;padding-bottom:.3rem}}
  table{{border-collapse:collapse;width:100%;font-size:.8rem}}
  th,td{{border:1px solid #e5e7eb;padding:.35rem .5rem;text-align:left;word-break:break-all}}
  th{{background:#f3f4f6}} tr:nth-child(even) td{{background:#fafafa}}
  .meta{{color:#6b7280;font-size:.8rem}}
</style></head>
<body>
<h1>AgentJudge 审计导出</h1>
<p class="meta">由 AgentJudge 生成 · 时间 {_esc(payload.get('exported_at'))} · 范围 {_esc(payload.get('range'))}</p>
{''.join(sections)}
</body></html>"""


def dumps_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
