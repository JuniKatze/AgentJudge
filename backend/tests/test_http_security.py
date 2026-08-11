import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse

from server import HTTPSecurityMiddleware


pytestmark = pytest.mark.no_db


def _request(*, origin: str = "", host: str = "agentjudge.example", scheme: str = "https",
             content_length: str = "0", forwarded_proto: str = "",
             forwarded_host: str = "") -> Request:
    headers = [(b"host", host.encode()), (b"content-length", content_length.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    if forwarded_proto:
        headers.append((b"x-forwarded-proto", forwarded_proto.encode()))
    if forwarded_host:
        headers.append((b"x-forwarded-host", forwarded_host.encode()))
    return Request({
        "type": "http", "method": "POST", "scheme": scheme,
        "path": "/config", "raw_path": b"/config", "query_string": b"",
        "headers": headers, "server": ("agentjudge.example", 443),
        "client": ("127.0.0.1", 12345), "http_version": "1.1",
    })


async def test_security_middleware_requires_exact_same_origin():
    middleware = HTTPSecurityMiddleware(lambda scope, receive, send: None)

    async def accepted(_request):
        return JSONResponse({"ok": True})

    hostile_local = await middleware.dispatch(
        _request(origin="http://localhost:3000"), accepted,
    )
    assert hostile_local.status_code == 403

    wrong_port = await middleware.dispatch(
        _request(origin="https://agentjudge.example:8443"), accepted,
    )
    assert wrong_port.status_code == 403

    response = await middleware.dispatch(
        _request(origin="https://agentjudge.example"), accepted,
    )
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


async def test_security_middleware_rejects_oversized_or_invalid_length():
    middleware = HTTPSecurityMiddleware(lambda scope, receive, send: None)

    async def should_not_run(_request):
        raise AssertionError("oversized request reached the application")

    oversized = await middleware.dispatch(
        _request(content_length=str(2 * 1024 * 1024 + 1)), should_not_run,
    )
    assert oversized.status_code == 413

    invalid = await middleware.dispatch(
        _request(content_length="not-a-number"), should_not_run,
    )
    assert invalid.status_code == 400

    negative = await middleware.dispatch(
        _request(content_length="-1"), should_not_run,
    )
    assert negative.status_code == 400


async def test_security_middleware_proxy_origin_requires_explicit_trust(monkeypatch):
    middleware = HTTPSecurityMiddleware(lambda scope, receive, send: None)

    async def accepted(_request):
        return JSONResponse({"ok": True})

    proxied = _request(
        origin="https://public.example:8443",
        host="backend:3001",
        scheme="http",
        forwarded_proto="https",
        forwarded_host="public.example:8443",
    )
    monkeypatch.delenv("AGENTJUDGE_TRUST_PROXY_HEADERS", raising=False)
    assert (await middleware.dispatch(proxied, accepted)).status_code == 403

    monkeypatch.setenv("AGENTJUDGE_TRUST_PROXY_HEADERS", "1")
    assert (await middleware.dispatch(proxied, accepted)).status_code == 200

    wrong_port = _request(
        origin="https://public.example",
        host="backend:3001",
        scheme="http",
        forwarded_proto="https",
        forwarded_host="public.example:8443",
    )
    assert (await middleware.dispatch(wrong_port, accepted)).status_code == 403
