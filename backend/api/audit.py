"""Audit, review and operational read boundary."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from audit.export import build_export_payload, dumps_json, render_audit_html
from time_budget import AUDIT_RETENTION_DAYS_DEFAULT
from .audit_models import (
    AlertListView, ApprovalCancelView, ApprovalHistoryView, ApprovalListView, AuditCall,
    AuditSessionSummary, BlockListView, DiagnosticsView, EvalView,
    IntegrityView, NotificationListView, RetentionRunView,
    RetentionStatusView, ReviewListView, ReviewResolveView,
    RuleHitListView, SessionDetailView, SessionListView, SessionTraceView,
    StatsView, TimeSeriesView,
)
from .contracts import RetentionPurge, ReviewResolution
from .ledger import LedgerSnapshot, load_ledger


class AuditBoundary:
    def __init__(self, state, mask_display) -> None:
        self._state = state
        self._mask = mask_display

    async def watcher_diagnostics(self, limit: int = 50):
        entries = self._state.watcher.diagnostics.recent(limit)
        return {"entries": entries, "count": len(entries)}

    async def list_reviews(
        self, state: str = "", priority: str = "", limit: int = 200,
    ):
        if state not in {"", "pending", "resolved"}:
            raise HTTPException(status_code=400, detail="state must be pending or resolved")
        rows = await self._state.review_store.list(
            state=state, priority=priority, limit=limit,
        )
        total = await self._state.review_store.count(state=state, priority=priority)
        return {
            "reviews": self._mask(rows),
            "count": len(rows),
            "total": total,
            "truncated": len(rows) < total,
        }

    async def resolve_review(
        self, tool_call_id: str, body: ReviewResolution, request: Request,
    ):
        row = await self._state.review_store.resolve(
            tool_call_id, body.resolution,
            reviewer=str(request.state.admin.get("username") or ""),
            note=body.note,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="待复核项不存在或已处理")
        return {"ok": True, "review": self._mask(row)}

    async def approval_states(self, state: str = "", limit: int = 200):
        rows = await self._state.approval_store.list(state=state, limit=limit)
        return {"approvals": self._mask(rows)}

    async def approval_state_history(self, host_id: str, tool_call_id: str):
        rows = await self._state.approval_store.history(host_id, tool_call_id)
        reviews = await self._state.audit.approval_reviews(host_id, tool_call_id)
        return {"history": self._mask(rows), "reviews": self._mask(reviews)}

    async def cancel_approval(self, host_id: str, tool_call_id: str):
        cancelled = await self._state.pipeline.cancel_approval(host_id, tool_call_id)
        if not cancelled:
            raise HTTPException(status_code=404, detail="该研判已结束或不存在")
        return {"ok": True}

    async def notification_attempts(self, tool_call_id: str = ""):
        rows = (
            await self._state.audit.notification_attempts(tool_call_id)
            if tool_call_id else []
        )
        return {"attempts": rows}

    async def audit_sessions(
        self, limit: int = 20, offset: int = 0,
        host_id: str | None = None, query: str = "", outcome: str = "all",
    ):
        result = await self._state.audit.sessions_page(
            limit, offset, host_id=host_id, query=query, outcome=outcome,
        )
        return {
            "sessions": self._mask(result["sessions"]),
            "total": result["total"],
            "count": result["count"],
            "summary": result["summary"],
        }

    async def runtime_events(
        self, range: str = "all", limit: int = 20, offset: int = 0,
        view: str = "all", host: str = "", group: str = "", risk: str = "",
        decision: str = "", review: str = "", source: str = "", query: str = "",
    ):
        try:
            result = await load_ledger(
                self._state, range_key=range, limit=limit, offset=offset,
                view=view, host=host, group=group, risk=risk,
                decision=decision, review=review, source=source, query=query,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return self._mask(result)

    async def audit_session_trace(self, session_id: str):
        trace = await self._state.audit.trace(session_id)
        return self._mask(trace if trace else {})

    async def audit_session(self, session_id: str):
        detail = await self._state.audit.session_detail(session_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Session not found")
        return self._mask(detail)

    async def audit_export(
        self, range: str = "24h", format: str = "json", host_id: str = "",
    ):
        windows = {"1h": 1, "24h": 24, "7d": 168}
        since = datetime.now(timezone.utc) - timedelta(hours=windows.get(range, 24))
        sessions = await self._state.audit.sessions_since(
            since, limit=300, host_id=host_id or None,
        )
        detail = []
        for session in sessions:
            session_id = session.get("session_id")
            trace = await self._state.audit.trace(session_id) if session_id else {}
            detail.append({"session": session, "trace": trace})
        if self._state.config_store.masking().get("export", True):
            from setting.redact import redact_params
            detail = redact_params(detail)
        integrity = await self._state.audit.verify_integrity()
        integrity["externalAnchored"] = bool(
            self._state.audit.external_anchor_configured
        )
        payload = build_export_payload(detail, integrity, range)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        if format == "html":
            return Response(
                render_audit_html(payload), media_type="text/html; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="agentjudge-audit-{stamp}.html"'},
            )
        if format != "json":
            raise HTTPException(status_code=400, detail="format must be json or html")
        return Response(
            dumps_json(payload), media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="agentjudge-audit-{stamp}.json"'},
        )

    async def audit_eval(self, host_id: str | None = None):
        return {
            "labeled": await self._state.audit.latest_eval(),
            "online": await self._state.audit.eval_online(host_id),
        }

    async def stats(self, host_id: str | None = None):
        return await self._state.audit.stats(host_id)

    async def alerts(self, host_id: str | None = None):
        return {"alerts": await self._state.audit.alerts(host_id=host_id)}

    async def rule_hits(self, host_id: str | None = None):
        return {"hits": await self._state.audit.rule_hits(host_id)}

    async def timeseries(self, host_id: str | None = None):
        return {"buckets": await self._state.audit.timeseries(host_id=host_id)}

    async def audit_verify(self):
        result = await self._state.audit.verify_integrity()
        result["externalAnchored"] = bool(self._state.audit.external_anchor_configured)
        return result

    @staticmethod
    def _retention_days(value: object) -> int:
        try:
            return max(1, min(3650, int(value)))
        except (TypeError, ValueError):
            return AUDIT_RETENTION_DAYS_DEFAULT

    async def audit_retention_status(self, days: int | None = None):
        configured = self._retention_days(os.environ.get(
            "AGENTJUDGE_AUDIT_RETENTION_DAYS", AUDIT_RETENTION_DAYS_DEFAULT,
        ))
        return await self._state.audit.retention_status(days or configured)

    async def audit_retention_run(self, body: RetentionPurge, request: Request):
        days = self._retention_days(body.days or os.environ.get(
            "AGENTJUDGE_AUDIT_RETENTION_DAYS", AUDIT_RETENTION_DAYS_DEFAULT,
        ))
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        admin = request.state.admin or {}
        actor = f"{admin.get('username', '')}#{admin.get('userId', '')}"
        try:
            result = await self._state.audit.purge_before(cutoff, actor, body.limit)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {**result, "days": days, "cutoff": cutoff.isoformat()}

    async def audit_blocks(self, limit: int = 50, host_id: str | None = None):
        return {"blocks": await self._state.audit.recent_blocks(limit, host_id)}

    def register(self, app: FastAPI, require_auth, require_admin, require_auditor) -> None:
        router = APIRouter(dependencies=[Depends(require_auth)])
        router.add_api_route("/api/watcher/diagnostics", self.watcher_diagnostics,
                             methods=["GET"], tags=["Watcher"], response_model=DiagnosticsView,
                             dependencies=[Depends(require_auditor)])
        router.add_api_route("/api/reviews", self.list_reviews, methods=["GET"],
                             tags=["Approvals"], response_model=ReviewListView,
                             dependencies=[Depends(require_auditor)])
        router.add_api_route("/api/reviews/{tool_call_id}/resolve", self.resolve_review,
                             methods=["POST"], tags=["Approvals"], response_model=ReviewResolveView,
                             dependencies=[Depends(require_auditor)])
        router.add_api_route("/api/approvals", self.approval_states, methods=["GET"],
                             tags=["Approvals"], response_model=ApprovalListView)
        router.add_api_route("/api/approvals/{host_id}/{tool_call_id}/history", self.approval_state_history,
                             methods=["GET"], tags=["Approvals"], response_model=ApprovalHistoryView)
        router.add_api_route("/api/approvals/{host_id}/{tool_call_id}/cancel", self.cancel_approval,
                             methods=["POST"], tags=["Approvals"], response_model=ApprovalCancelView,
                             dependencies=[Depends(require_auditor)])
        router.add_api_route("/api/notifications", self.notification_attempts, methods=["GET"],
                             tags=["Approvals"], response_model=NotificationListView)
        router.add_api_route("/api/audit/sessions", self.audit_sessions, methods=["GET"],
                             tags=["Audit"], response_model=SessionListView)
        router.add_api_route("/api/events", self.runtime_events, methods=["GET"],
                             tags=["Audit"], response_model=LedgerSnapshot)
        router.add_api_route("/api/audit/sessions/{session_id}/trace", self.audit_session_trace,
                             methods=["GET"], tags=["Audit"], response_model=SessionTraceView)
        router.add_api_route("/api/audit/sessions/{session_id}", self.audit_session,
                             methods=["GET"], tags=["Audit"], response_model=SessionDetailView)
        router.add_api_route("/api/audit/export", self.audit_export, methods=["GET"], tags=["Audit"])
        router.add_api_route("/api/audit/eval", self.audit_eval, methods=["GET"],
                             tags=["Audit"], response_model=EvalView)
        router.add_api_route("/api/stats", self.stats, methods=["GET"],
                             tags=["Audit"], response_model=StatsView)
        router.add_api_route("/api/alerts", self.alerts, methods=["GET"],
                             tags=["Audit"], response_model=AlertListView)
        router.add_api_route("/api/audit/rule-hits", self.rule_hits, methods=["GET"],
                             tags=["Audit"], response_model=RuleHitListView)
        router.add_api_route("/api/audit/timeseries", self.timeseries, methods=["GET"],
                             tags=["Audit"], response_model=TimeSeriesView)
        router.add_api_route("/api/audit/verify", self.audit_verify, methods=["GET"],
                             tags=["Audit"], response_model=IntegrityView)
        router.add_api_route("/api/audit/retention", self.audit_retention_status, methods=["GET"],
                             tags=["Audit"], response_model=RetentionStatusView)
        router.add_api_route("/api/audit/retention/run", self.audit_retention_run,
                             methods=["POST"], tags=["Audit"], response_model=RetentionRunView,
                             dependencies=[Depends(require_admin)])
        router.add_api_route("/api/audit/blocks", self.audit_blocks, methods=["GET"],
                             tags=["Audit"], response_model=BlockListView)
        app.include_router(router)
