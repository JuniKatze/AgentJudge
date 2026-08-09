"""HTTP-only request bounds and browser security headers."""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware


class SPANavigationMiddleware(BaseHTTPMiddleware):
    """Serve the SPA only for explicit browser navigation routes."""

    _ROUTES = frozenset({
        "/hosts", "/hosts/", "/groups", "/groups/", "/config", "/config/",
        "/traffic", "/skills", "/audit", "/rules",
    })

    def __init__(self, app, *, html: Callable[[], bytes]):
        super().__init__(app)
        self._html = html

    async def dispatch(self, request, call_next):
        if (
            "text/html" in request.headers.get("accept", "")
            and request.url.path in self._ROUTES
        ):
            return HTMLResponse(content=self._html())
        return await call_next(request)


class HTTPSecurityMiddleware(BaseHTTPMiddleware):
    """Bound request abuse and protect cookie-authenticated mutations."""

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length", "")
        if request.headers.get("transfer-encoding"):
            return JSONResponse(
                {"detail": "streamed request bodies are not accepted"}, status_code=400,
            )
        if request.method in {"POST", "PUT", "PATCH"} and not content_length:
            return JSONResponse({"detail": "content-length is required"}, status_code=411)
        try:
            parsed_length = int(content_length) if content_length else 0
        except ValueError:
            return JSONResponse({"detail": "invalid content-length"}, status_code=400)
        if parsed_length < 0:
            return JSONResponse({"detail": "invalid content-length"}, status_code=400)
        if parsed_length > 2 * 1024 * 1024:
            return JSONResponse({"detail": "request body too large"}, status_code=413)

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin", "")
            if origin:
                parsed = urlparse(origin)
                authority = request.headers.get("host", "").lower()
                forwarded = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
                scheme = forwarded or request.url.scheme
                if (
                    parsed.scheme not in {"http", "https"}
                    or parsed.scheme != scheme
                    or parsed.netloc.lower() != authority
                ):
                    return JSONResponse(
                        {"detail": "cross-origin mutation rejected"}, status_code=403,
                    )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self' ws: wss:; frame-ancestors 'none'",
        )
        return response
