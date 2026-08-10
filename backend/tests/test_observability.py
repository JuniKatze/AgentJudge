from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import server


def _request(headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request({
        "type": "http", "method": "GET", "path": "/metrics",
        "headers": headers or [], "query_string": b"",
        "server": ("test", 80), "client": ("127.0.0.1", 1), "scheme": "http",
    })


async def test_metrics_are_disabled_without_dedicated_token(monkeypatch):
    monkeypatch.delenv("AGENTJUDGE_METRICS_TOKEN", raising=False)
    with pytest.raises(HTTPException) as exc:
        await server.prometheus_metrics(_request())
    assert exc.value.status_code == 404


async def test_metrics_require_token_and_expose_only_low_cardinality_data(monkeypatch):
    class Audit:
        async def stats(self):
            return {"total": 7, "allowed": 4, "denied": 2, "escalated": 1, "sessions": 3}

        async def watcher_diagnostics_summary(self):
            return {"byOutcome": {"ok": 6}, "avgLatencyMs": 12.5}

    class Approvals:
        async def state_counts(self):
            return {"closed": 6, "decided": 1}

    monkeypatch.setenv("AGENTJUDGE_METRICS_TOKEN", "metrics-secret")
    monkeypatch.setattr(server, "_state", SimpleNamespace(
        audit=Audit(), approval_store=Approvals(),
        cluster=SimpleNamespace(host_status={"private-host-id": "connected"}),
        pipeline=SimpleNamespace(timeout_counts=lambda: {}),
    ))

    denied = await server.prometheus_metrics(_request())
    assert denied.status_code == 401

    response = await server.prometheus_metrics(_request([
        (b"authorization", b"Bearer metrics-secret"),
    ]))
    body = response.body.decode()
    assert response.status_code == 200
    assert "agentjudge_tool_calls_total 7" in body
    assert 'agentjudge_approvals{state="decided"} 1' in body
    assert 'agentjudge_pointer_hosts{status="connected"} 1' in body
    assert "private-host-id" not in body
