from starlette.requests import Request
from starlette.responses import JSONResponse

from server import HTTPSecurityMiddleware


def _request(*, origin: str = "", host: str = "agentjudge.example", scheme: str = "https",
             content_length: str = "0") -> Request:
    headers = [(b"host", host.encode()), (b"content-length", content_length.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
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
