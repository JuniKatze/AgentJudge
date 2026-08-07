"""AgentJudge entrypoint — FastAPI.

Thin wiring layer: constructs the components from the backend package,
connects them, registers routes, and runs the uvicorn server.

Run from the backend directory:  uv run python -m server
"""

import asyncio as _asyncio
import base64
import hmac
import os
import platform as _platform
import secrets
import sys as _sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

# WMI startup guard — Python 3.12's platform.system()/win32_ver() query WMI to get
# the Windows version, and aiohttp calls platform.system() at IMPORT time. If the
# WMI service is wedged (it can be), that import hangs and the dashboard never
# starts. Short-circuit the WMI path so startup is always robust.
if _sys.platform == "win32":
    _platform.system = lambda: "Windows"
    _platform.win32_ver = lambda *a, **k: ("", "", "", "")

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from log import get_logger, setup_logging
from engine.learning import promotion_advice
from engine.replay import REPLAY_SAMPLE_LIMIT, REPLAY_TIME_BUDGET_S, replay_pattern
from adapters.notify import (
    build_approval_message,
    normalize_notify_config,
    send_approval_notification,
)
from audit.export import build_export_payload, dumps_json, render_audit_html
from setting.sign import load_signing_secret, sign_decision
from setting.vault import resolve_vault_secret
from setting.model_providers import (
    PLACEHOLDER_KEY,
    ModelProviderStore,
    resolve_watcher_runtime,
)

_log = get_logger(__name__)

PORT = 3001
HERE = Path(__file__).resolve().parent                        # backend/
ROOT = HERE.parent                                          # repo root
WEB_DIR = ROOT / "frontend"
DIST_DIR = WEB_DIR / "dist"

_SMTP_PASSWORD_CREDENTIAL = "notification_smtp_password"
_FEISHU_WEBHOOK_CREDENTIAL = "notification_feishu_webhook"


def _host_token_credential(host_id: str) -> str:
    return f"agent_token:{host_id}"


# ═══════════════════════════════════════════════════════════════════════════════
# App state — singleton holder for all components
# ═══════════════════════════════════════════════════════════════════════════════

class AppState:
    """Holds all runtime components. Populated in lifespan startup."""
    pass


_state = AppState()

# OIDC 授权状态（进程内，10 分钟过期；与当前单运行实例边界一致）。
_OIDC_STATE_TTL = 10 * 60
_oidc_states: dict[str, tuple[float, str]] = {}


# ═══════════════════════════════════════════════════════════════════════════════
# Auth
# ═══════════════════════════════════════════════════════════════════════════════

_SESSION_COOKIE = "agentjudge_session"
_LOGIN_WINDOW_SECONDS = 5 * 60
_LOGIN_MAX_FAILURES = 5
_login_failures: dict[str, list[float]] = {}


def _remote_addr(request: Request) -> str:
    return request.client.host if request.client else ""


def _login_is_blocked(remote: str) -> bool:
    now = time.monotonic()
    recent = [t for t in _login_failures.get(remote, []) if now - t < _LOGIN_WINDOW_SECONDS]
    _login_failures[remote] = recent
    return len(recent) >= _LOGIN_MAX_FAILURES


def _record_login_failure(remote: str) -> None:
    _login_failures.setdefault(remote, []).append(time.monotonic())


async def _request_session(request: Request, touch: bool = True) -> dict | None:
    token = request.cookies.get(_SESSION_COOKIE, "")
    if not token or not hasattr(_state, "auth_store"):
        return None
    return await _state.auth_store.session(token, touch=touch)


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    # Uvicorn applies proxy headers only from trusted proxy addresses.  Use the
    # resulting request scheme instead of trusting a client-supplied header.
    # 生产强制 TLS;本地 HTTP 开发可通过 AGENTJUDGE_COOKIE_SECURE=1 显式开启。
    secure = request.url.scheme == "https" or os.environ.get("AGENTJUDGE_COOKIE_SECURE") == "1"
    response.set_cookie(
        _SESSION_COOKIE, token, max_age=12 * 60 * 60,
        httponly=True, secure=secure, samesite="strict", path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(_SESSION_COOKIE, path="/", httponly=True, samesite="strict")


# ═══════════════════════════════════════════════════════════════════════════════
# Lifespan
# ═══════════════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──
    if load_dotenv is not None:
        load_dotenv(ROOT / ".env")

    from audit.store import AuditStore
    from skill.store import SkillStore

    from skill.guard import ContractGuard
    from watcher.history import SessionHistory
    from engine.honeytokens import HoneytokenRegistry
    from supervision.pipeline import ApprovalPipeline
    from supervision.approval_store import ApprovalStateStore
    from supervision.review_store import ReviewStore
    from supervision.policy import Policy
    from engine.evaluator import RulesEngine
    from supervision.session import SessionResolver
    from watcher.watcher import Watcher
    from engine.repository import RulesStore

    from transport.cluster import ClusterManager
    from transport.hub import ViewerHub

    from setting.credentials import CredentialStore
    from setting.auth import AuthStore
    from setting.service import ConfigStore, HostRegistry

    builtin_rules_path = HERE / "engine" / "builtin_rules.json"

    config_store = ConfigStore()
    credential_store = CredentialStore()
    model_providers = ModelProviderStore(credential_store)
    auth_store = AuthStore()
    audit = AuditStore()
    skill_store = SkillStore()
    rules_store = RulesStore()
    registry = HostRegistry()
    history = SessionHistory()
    watcher = Watcher(history)
    rules = RulesEngine(builtin_rules_path)
    policy = Policy()
    hub = ViewerHub()
    cluster = ClusterManager(hub)
    contract_guard = ContractGuard()
    honeytokens = HoneytokenRegistry()
    session_resolver = SessionResolver()
    approval_store = ApprovalStateStore()
    review_store = ReviewStore()
    pipeline = ApprovalPipeline(hub, watcher, cluster, rules, policy, audit, rules_store,
                                skill_store=skill_store, contract_guard=contract_guard,
                                history=history, honeytokens=honeytokens,
                                session_resolver=session_resolver,
                                approval_store=approval_store,
                                review_store=review_store)
    cluster.set_message_handler(pipeline.handle_message)

    # Init
    await config_store.init()
    legacy_notify = config_store.notify()
    await credential_store.init()
    legacy_smtp_password = str((legacy_notify.get("email") or {}).get("password") or "")
    legacy_feishu_webhook = str((legacy_notify.get("feishu") or {}).get("webhook") or "")
    for credential_name, legacy_value in (
        (_SMTP_PASSWORD_CREDENTIAL, legacy_smtp_password),
        (_FEISHU_WEBHOOK_CREDENTIAL, legacy_feishu_webhook),
    ):
        if legacy_value and not (await credential_store.metadata(credential_name))["configured"]:
            await credential_store.set(credential_name, legacy_value, actor="config-migration")
    smtp_password = await credential_store.get(_SMTP_PASSWORD_CREDENTIAL)
    feishu_webhook = await credential_store.get(_FEISHU_WEBHOOK_CREDENTIAL)
    config_store.set_notify_secrets(smtp_password, feishu_webhook)
    await config_store.scrub_persisted_secrets()
    await auth_store.init()
    bootstrapped_admin = await auth_store.bootstrap_from_environment()
    if bootstrapped_admin:
        source = "AGENTJUDGE_ADMIN_PASSWORD" if os.environ.get("AGENTJUDGE_ADMIN_PASSWORD") else "legacy dashboard token"
        await auth_store.record_event("admin_initialized", username=bootstrapped_admin, detail=source)
        _log.warning("initialized administrator %s from %s; change the password after login",
                     bootstrapped_admin, source)
    elif not await auth_store.is_initialized():
        _log.warning("administrator is not initialized; run `make admin-init` before login")
    credential_name = config_store.watcher().get("credential") or "watcher_api_key"
    legacy_watcher_key = (
        os.environ.get("AGENTJUDGE_WATCHER_API_KEY")
        or os.environ.get("DEEPSEEK_API_KEY", "")
    ).strip()
    credential_meta = await credential_store.metadata(credential_name)
    if legacy_watcher_key and not credential_meta["configured"]:
        await credential_store.set(credential_name, legacy_watcher_key, actor="env-migration")
        _log.info("migrated Watcher credential from startup environment")
    try:
        watcher_key = await credential_store.get(credential_name)
    except RuntimeError as exc:
        watcher_key = ""
        _log.error(f"Watcher credential unavailable; fail-closed mode enabled: {exc}")
    if not watcher_key:
        # 外部 Vault 适配:未在凭据库中的 Provider 凭据按名解析。
        watcher_key = await resolve_vault_secret(credential_name) or ""
        if watcher_key:
            try:
                await credential_store.set(
                    credential_name, watcher_key, actor="vault-import"
                )
            except Exception as exc:
                _log.warning("vault credential import failed: %r", exc)
    config_store.set_watcher_api_key(watcher_key)
    await audit.init()
    await approval_store.init()
    await review_store.init()
    await skill_store.init()
    await rules_store.init()
    await registry.init()
    for host in registry.all():
        credential_name = _host_token_credential(host["id"])
        legacy_token = str(host.get("token") or "")
        if legacy_token and not (await credential_store.metadata(credential_name))["configured"]:
            await credential_store.set(credential_name, legacy_token, actor="host-migration")
        registry.set_runtime_token(host["id"], await credential_store.get(credential_name))
    await registry.scrub_persisted_tokens()
    from store.migrations import migrate
    await migrate()
    # 内置默认模型服务依赖迁移建表，必须在 migrate() 之后写入。
    await model_providers.ensure_default()
    # 模型服务（provider）关联解析：watcher 配置带 provider_id 时，
    # baseUrl/apiFormat/apiKey 由 provider 解析出来再注入运行时。
    runtime_watcher_cfg = await resolve_watcher_runtime(
        config_store.watcher(), model_providers, credential_store
    )
    watcher.set_concurrency(runtime_watcher_cfg["concurrency"])
    watcher.set_timeout(runtime_watcher_cfg.get("timeout", 15))
    watcher.configure(runtime_watcher_cfg)
    policy.configure(config_store.policy())
    pipeline.configure_dlp(config_store.dlp())
    pipeline.set_masking(config_store.masking().get("broadcast", True))
    ops_cfg = config_store.ops()
    pipeline.set_allowlist(ops_cfg.get("allowlist", []))
    pipeline.set_session_allow(ops_cfg.get("sessionAllow", False))
    viewer_sessions: dict[str, set] = {}
    viewer_identities: dict[str, dict] = {}
    pipeline.set_operator_presence_provider(
        lambda: list(viewer_identities.values())
    )
    # A restarted instance may inherit unclaimed PG pending rows before any
    # browser reconnects. Start the grace now; an eligible reconnect cancels it.
    await pipeline.operator_presence_changed()

    def _resolver(host_id):
        group_id = (registry.get(host_id) or {}).get("group_id", "")
        group = registry.get_group(group_id) if group_id else None
        group_cfg = registry.group_config(group_id) if group_id else None
        eff = config_store.effective_for(group_cfg)
        return {
            "watcher": eff["watcher"], "policy": eff["policy"], "dlp": eff["dlp"],
            "group_id": group_id,
            "group_name": (group or {}).get("name", ""),
            "config_version": (
                f"{config_store.version}:{(group or {}).get('version', 1)}"
            ),
            "rules_disabled": set(),
            "rules_added": rules_store.effective_rules(group_id),
            "shadow_rules": rules_store.shadow_rules(group_id),
            "approvers": (group_cfg or {}).get("approvers") or [],
            "approver_ids": (group_cfg or {}).get("approverIds") or [],
        }
    pipeline.set_host_resolver(_resolver)

    # ── 待审批通知(邮件/飞书) ───────────────────────────────────────────────────
    async def _notify_with_retry(
        cfg: dict, message: dict, tool_call_id: str,
        channels: list[str], attempt: int,
    ) -> None:
        """对失败通道重试（最多 3 次）并把每次尝试写入审计留痕。"""
        partial = dict(cfg)
        if "email" not in channels:
            partial["email"] = {**cfg.get("email", {}), "enabled": False}
        if "feishu" not in channels:
            partial["feishu"] = {**cfg.get("feishu", {}), "enabled": False}
        result = await send_approval_notification(partial, message)
        audit_store = getattr(_state, "audit", None)
        still_failed = []
        for channel in channels:
            ok = result.get(channel) is True
            error = next(
                (entry for entry in result["errors"]
                 if entry.startswith(f"{channel}:")), ""
            )
            if audit_store is not None:
                try:
                    await audit_store.note_notification(
                        tool_call_id, channel,
                        "sent" if ok else "failed", error, attempt,
                    )
                except Exception:
                    pass
            if not ok:
                still_failed.append(channel)
        if still_failed and attempt < 3:
            delay = 3.0 if attempt == 2 else 10.0
            _asyncio.ensure_future(_notify_with_retry(
                cfg, message, tool_call_id, still_failed, attempt + 1,
            ))

    async def _approval_notifier(item: dict) -> None:
        notify_cfg = normalize_notify_config(config_store.notify())
        if not notify_cfg.get("enabled"):
            return
        secret = load_signing_secret()
        host_id = str(item.get("host_id") or "")
        tool_call_id = str(item.get("tool_call_id") or "")
        if not (secret and host_id and tool_call_id):
            return
        base_url = notify_cfg.get("publicBaseUrl") or f"http://localhost:{PORT}"
        base_url = base_url.rstrip("/")
        allow_url = (
            f"{base_url}/approve/{host_id}/{tool_call_id}"
            f"?token={sign_decision(secret, host_id, tool_call_id, 'allow')}&action=allow"
        )
        deny_url = (
            f"{base_url}/approve/{host_id}/{tool_call_id}"
            f"?token={sign_decision(secret, host_id, tool_call_id, 'deny')}&action=deny"
        )
        message = build_approval_message(item, allow_url, deny_url)
        result = await send_approval_notification(notify_cfg, message)
        audit_store = getattr(_state, "audit", None)
        failed = []
        for channel in ("email", "feishu"):
            ok = result.get(channel) is True
            error = next(
                (entry for entry in result["errors"]
                 if entry.startswith(f"{channel}:")), ""
            )
            if audit_store is not None:
                try:
                    await audit_store.note_notification(
                        tool_call_id, channel,
                        "sent" if ok else "failed", error, 1,
                    )
                except Exception:
                    pass
            if not ok:
                failed.append(channel)
        if failed:
            _log.warning("approval notification retry %s for %s",
                         failed, tool_call_id[:8])
            _asyncio.ensure_future(_notify_with_retry(
                notify_cfg, message, tool_call_id, failed, 2,
            ))

    pipeline.set_notifier(_approval_notifier)

    # Expose to app state
    _state.config_store = config_store
    _state.credential_store = credential_store
    _state.model_providers = model_providers
    _state.auth_store = auth_store
    _state.watcher = watcher
    _state.policy = policy
    _state.audit = audit
    _state.skill_store = skill_store
    _state.rules_engine = rules
    _state.rules_store = rules_store
    _state.registry = registry
    _state.hub = hub
    _state.cluster = cluster
    _state.pipeline = pipeline
    _state.review_store = review_store
    _state.approval_store = approval_store
    _state.viewer_sessions = viewer_sessions
    _state.viewer_identities = viewer_identities

    # Read SPA shell once
    _state.html = (DIST_DIR / "index.html").read_bytes()

    # Protocol v1 has no cross-process decision forwarding. Refuse a second
    # active runtime instead of allowing two Watchers to race on one Pointer.
    from store.pg import RuntimeLease
    runtime_lease = RuntimeLease()
    if not await runtime_lease.acquire():
        raise RuntimeError(
            "another AgentJudge approval runtime already owns the Pointer lease; "
            "run one Backend instance until distributed transport is implemented"
        )
    _state.runtime_lease = runtime_lease

    # 模型名 → 服务映射注入 Watcher（备用模型跨服务降级用）。
    await _refresh_watcher_model_clients()

    enabled_hosts = [host for host in registry.all() if host.get("enabled", True)]
    for host in enabled_hosts:
        cluster.start(host)

    wcfg = config_store.watcher()
    watcher_state = f"on · {wcfg.get('model', '')}" if wcfg.get("apiKey") else "NOT configured (all calls → operator)"
    _log.info(f"ready · hosts: {len(enabled_hosts)} dialing / {len(registry.all())} registered "
              f"· watcher: {watcher_state} · dlp: {'on' if config_store.dlp().get('enabled', True) else 'off'}")

    try:
        yield
    finally:
        # ── Shutdown ──
        try:
            await cluster.shutdown()
        finally:
            await runtime_lease.release()
            await audit.close()
            await skill_store.close()


# ═══════════════════════════════════════════════════════════════════════════════
# App
# ═══════════════════════════════════════════════════════════════════════════════

app = FastAPI(title="AgentJudge", version="1.0.0", lifespan=lifespan)

from starlette.middleware.base import BaseHTTPMiddleware


class SPANavigationMiddleware(BaseHTTPMiddleware):
    """Serve SPA HTML for browser navigation to client-side routes that share
    a path prefix with API endpoints (/hosts, /groups, /config).
    API calls from fetch() send Accept: application/json and pass through."""
    async def dispatch(self, request, call_next):
        accept = request.headers.get("accept", "")
        path = request.url.path
        if "text/html" in accept and path in ("/hosts", "/hosts/", "/groups", "/groups/",
                                                "/config", "/config/", "/traffic", "/skills",
                                                "/audit", "/rules"):
            return HTMLResponse(content=_state.html)
        return await call_next(request)


app.add_middleware(SPANavigationMiddleware)


class HTTPSecurityMiddleware(BaseHTTPMiddleware):
    """Bound common request abuse and protect cookie-authenticated mutations."""

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length", "")
        if request.headers.get("transfer-encoding"):
            return JSONResponse({"detail": "streamed request bodies are not accepted"}, status_code=400)
        if request.method in {"POST", "PUT", "PATCH"} and not content_length:
            return JSONResponse({"detail": "content-length is required"}, status_code=411)
        try:
            if content_length:
                parsed_length = int(content_length)
                if parsed_length < 0:
                    return JSONResponse({"detail": "invalid content-length"}, status_code=400)
                if parsed_length > 2 * 1024 * 1024:
                    return JSONResponse({"detail": "request body too large"}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "invalid content-length"}, status_code=400)

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin", "")
            if origin:
                from urllib.parse import urlparse
                parsed = urlparse(origin)
                request_authority = request.headers.get("host", "").lower()
                forwarded_scheme = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
                request_scheme = forwarded_scheme or request.url.scheme
                if (
                    parsed.scheme not in {"http", "https"}
                    or parsed.scheme != request_scheme
                    or parsed.netloc.lower() != request_authority
                ):
                    return JSONResponse({"detail": "cross-origin mutation rejected"}, status_code=403)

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


app.add_middleware(HTTPSecurityMiddleware)


# ═══════════════════════════════════════════════════════════════════════════════
# Administrator session API (the only intentionally public API is status/login)
# ═══════════════════════════════════════════════════════════════════════════════

async def _disconnect_session_viewers(
    session_id: str, *, intentional: bool = False, reason: str = "",
    decided_by: str = "",
) -> None:
    identity = getattr(_state, "viewer_identities", {}).pop(session_id, None)
    viewers = list(getattr(_state, "viewer_sessions", {}).pop(session_id, set()))
    for websocket in viewers:
        _state.hub.discard(websocket)
        try:
            await websocket.close(code=4000 if intentional else 4001)
        except Exception:
            pass
    await _state.pipeline.operator_presence_changed(
        immediate=intentional,
        reason=reason or "审批人主动退出 — 无合格审批人在线，fail-closed 自动拒绝",
        decided_by=decided_by or ("operator_logout" if intentional else "policy"),
        departed_operator=identity,
    )


async def _disconnect_user_viewers(
    user_id: int, *, reason: str, decided_by: str,
    exclude_session_id: str = "",
) -> None:
    identities = getattr(_state, "viewer_identities", {})
    session_ids = [
        session_id for session_id, identity in list(identities.items())
        if int(identity.get("userId") or 0) == int(user_id)
        and session_id != exclude_session_id
    ]
    for session_id in session_ids:
        await _disconnect_session_viewers(
            session_id, intentional=True, reason=reason, decided_by=decided_by,
        )


@app.get("/api/auth/status", tags=["Auth"])
async def auth_status(request: Request):
    initialized = await _state.auth_store.is_initialized()
    session = await _request_session(request)
    return JSONResponse({
        "initialized": initialized,
        "authenticated": bool(session),
        "user": ({k: v for k, v in session.items() if k not in ("tokenHash",)} if session else None),
    })


@app.post("/api/auth/login", tags=["Auth"])
async def auth_login(request: Request):
    remote = _remote_addr(request)
    if _login_is_blocked(remote):
        raise HTTPException(status_code=429, detail="登录尝试过多，请稍后再试")
    if not await _state.auth_store.is_initialized():
        raise HTTPException(status_code=503, detail="管理员尚未初始化，请在服务器执行 make admin-init")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    username = str(body.get("username") or "").strip()
    user = await _state.auth_store.authenticate(username, str(body.get("password") or ""))
    if not user:
        _record_login_failure(remote)
        await _state.auth_store.record_event(
            "login_failed", username=username, remote_addr=remote,
        )
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    _login_failures.pop(remote, None)
    token, session_meta = await _state.auth_store.create_session(user["userId"])
    await _state.auth_store.record_event(
        "login_succeeded", username=user["username"], remote_addr=remote,
        detail=session_meta["sessionId"],
    )
    response = JSONResponse({"user": user, **session_meta})
    _set_session_cookie(response, request, token)
    return response


@app.post("/api/auth/logout", tags=["Auth"])
async def auth_logout(request: Request):
    token = request.cookies.get(_SESSION_COOKIE, "")
    session = await _state.auth_store.session(token, touch=False) if token else None
    session_id = await _state.auth_store.revoke(token) if token else ""
    if session_id:
        await _state.auth_store.record_event(
            "logout", username=(session or {}).get("username", ""),
            remote_addr=_remote_addr(request), detail=session_id,
        )
        await _disconnect_session_viewers(session_id, intentional=True)
    response = JSONResponse({"ok": True})
    _clear_session_cookie(response)
    return response


async def _provision_sso_user(username: str, role: str) -> dict | None:
    """SSO 登录后按用户名开立/复用本地账户。

    SSO 账户使用独立命名空间 ``sso:`` 前缀,与本地账户彻底隔离——
    IdP 里与本地 ``admin`` 同名的账户只能开立自己的 ``sso:admin`` 账户,
    无法复用/降级本地账户。角色随 IdP 映射在命名空间内正常更新。
    """
    store = _state.auth_store
    username = f"sso:{username}"[:40]
    user = await store.find_user(username)
    if user is None:
        try:
            await store.create_user(username, secrets.token_urlsafe(24), role)
        except ValueError:
            return None
        user = await store.find_user(username)
    elif user.get("role") != role:
        try:
            await store.set_role(user["userId"], role)
        except ValueError:
            return None
        user = await store.find_user(username)
    return user


@app.get("/api/auth/sso-status", tags=["Auth"])
async def sso_status():
    from setting.sso import ldap_enabled, oidc_enabled
    return JSONResponse({"oidc": oidc_enabled(), "ldap": ldap_enabled()})


@app.get("/api/auth/oidc/authorize", tags=["Auth"])
async def oidc_authorize():
    from setting.sso import build_authorize_url, oidc_enabled
    if not oidc_enabled():
        raise HTTPException(status_code=404, detail="OIDC 未启用")
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    url = await build_authorize_url(state, nonce)
    if not url:
        raise HTTPException(status_code=503, detail="无法解析 OIDC 配置")
    _oidc_states[state] = (time.monotonic(), nonce)
    if len(_oidc_states) > 500:
        # 只清理过期/最旧 state,不能 clear() 抹掉所有人合法登录。
        now = time.monotonic()
        for stale in [key for key, (ts, _n) in _oidc_states.items() if now - ts > 600]:
            _oidc_states.pop(stale, None)
        while len(_oidc_states) >= 500:
            oldest = min(_oidc_states, key=lambda key: _oidc_states[key][0])
            _oidc_states.pop(oldest, None)
        _oidc_states[state] = (now, nonce)
    return RedirectResponse(url)


@app.get("/api/auth/oidc/callback", tags=["Auth"])
async def oidc_callback(request: Request, code: str = "", state: str = ""):
    from setting.sso import exchange_and_verify, oidc_role_for
    state_record = _oidc_states.pop(state, None)
    if state_record is None or time.monotonic() - state_record[0] > _OIDC_STATE_TTL:
        raise HTTPException(status_code=403, detail="OIDC 状态无效或过期")
    result = await exchange_and_verify(code, state, state, state_record[1])
    if result is None:
        raise HTTPException(status_code=403, detail="OIDC 校验失败")
    _, claims = result
    username = str(claims.get("preferred_username")
                   or claims.get("email") or claims.get("sub"))[:40]
    user = await _provision_sso_user(username, oidc_role_for(claims))
    if user is None or not user.get("active", True):
        raise HTTPException(status_code=403, detail="SSO 账户不可用")
    token, meta = await _state.auth_store.create_session(user["userId"])
    response = RedirectResponse("/", status_code=303)
    _set_session_cookie(response, request, token)
    return response


@app.post("/api/auth/ldap", tags=["Auth"])
async def ldap_login(request: Request):
    from setting.sso import authenticate_ldap
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    remote = _remote_addr(request)
    if _login_is_blocked(remote):
        raise HTTPException(status_code=429, detail="登录尝试过多，请稍后再试")
    result = await _asyncio.to_thread(
        authenticate_ldap,
        str(body.get("username") or ""), str(body.get("password") or ""),
    )
    if result is None:
        _record_login_failure(remote)
        raise HTTPException(status_code=401, detail="LDAP 认证失败")
    _login_failures.pop(remote, None)
    user = await _provision_sso_user(result["username"], result["role"])
    if user is None or not user.get("active", True):
        raise HTTPException(status_code=403, detail="SSO 账户不可用")
    token, meta = await _state.auth_store.create_session(user["userId"])
    response = JSONResponse({"user": user, **meta})
    _set_session_cookie(response, request, token)
    return response


def _decode_avatar(data_url: str) -> tuple[bytes, str]:
    if not data_url:
        raise ValueError("头像内容为空")
    try:
        header, encoded = data_url.split(",", 1)
        mime = header.removeprefix("data:").split(";", 1)[0].lower()
        if ";base64" not in header:
            raise ValueError
        data = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("头像数据格式无效") from exc
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError("头像仅支持 PNG、JPEG 或 WebP")
    if not data or len(data) > 512 * 1024:
        raise ValueError("头像不能超过 512KB")
    return data, mime




# ═══════════════════════════════════════════════════════════════════════════════
# Auth-injected route group
# ═══════════════════════════════════════════════════════════════════════════════

from fastapi import APIRouter, Depends

async def require_auth(request: Request):
    session = await _request_session(request)
    if not session:
        raise HTTPException(status_code=401, detail="unauthorized")
    request.state.admin = session
    request.state.session_token = request.cookies.get(_SESSION_COOKIE, "")


async def require_admin(request: Request):
    """仅系统管理员可执行配置、用户与规则治理变更。"""
    role = (request.state.admin or {}).get("role")
    if role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")


async def require_auditor(request: Request):
    """事后审计复核与审计域需要管理员或安全审计员角色（两角色模型）。"""
    role = (request.state.admin or {}).get("role")
    if role not in ("admin", "auditor"):
        raise HTTPException(status_code=403, detail="需要审计权限")


router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/api/auth/me", tags=["Auth"])
async def auth_me(request: Request):
    session = request.state.admin
    return JSONResponse({k: v for k, v in session.items() if k != "tokenHash"})


@router.put("/api/auth/profile", tags=["Auth"])
async def auth_update_profile(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="请求格式无效")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求格式无效")
    avatar_data = None
    avatar_mime = ""
    if body.get("avatarDataUrl"):
        try:
            avatar_data, avatar_mime = _decode_avatar(str(body["avatarDataUrl"]))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        user = await _state.auth_store.update_profile(
            request.state.admin["userId"],
            str(body.get("username") or ""), avatar_data, avatar_mime,
            remove_avatar=bool(body.get("removeAvatar")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _state.auth_store.record_event(
        "profile_updated", username=user["username"], remote_addr=_remote_addr(request),
    )
    return JSONResponse(user)


@router.put("/api/auth/password", tags=["Auth"])
async def auth_change_password(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="请求格式无效")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求格式无效")
    new_password = str(body.get("newPassword") or "")
    if new_password != str(body.get("confirmPassword") or ""):
        raise HTTPException(status_code=400, detail="两次输入的新密码不一致")
    try:
        changed = await _state.auth_store.change_password(
            request.state.session_token,
            str(body.get("currentPassword") or ""), new_password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not changed:
        raise HTTPException(status_code=400, detail="当前密码错误")
    current_session_id = request.state.admin["sessionId"]
    await _disconnect_user_viewers(
        int(request.state.admin["userId"]),
        reason="审批账户凭据已变更 — 无合格审批人在线，fail-closed 自动拒绝",
        decided_by="operator_revoked",
        exclude_session_id=current_session_id,
    )
    await _state.auth_store.record_event(
        "password_changed", username=request.state.admin["username"],
        remote_addr=_remote_addr(request),
    )
    return JSONResponse({"ok": True})


@router.get("/api/auth/avatar", tags=["Auth"])
async def auth_avatar(request: Request):
    avatar = await _state.auth_store.avatar(request.state.admin["userId"])
    if avatar is None:
        raise HTTPException(status_code=404, detail="avatar not set")
    data, mime, version = avatar
    return Response(
        content=data, media_type=mime,
        headers={"Cache-Control": "private, max-age=3600", "ETag": f'"{version}"'},
    )


# ── 审批人/用户管理（仅管理员）────────────────────────────────────────────────

@router.get("/api/users", tags=["Auth"], dependencies=[Depends(require_admin)])
async def list_users():
    users = await _state.auth_store.list_users()
    return JSONResponse({"users": users})


@router.post("/api/users", tags=["Auth"], dependencies=[Depends(require_admin)])
async def create_user(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    try:
        user = await _state.auth_store.create_user(
            str(body.get("username") or ""),
            str(body.get("password") or ""),
            str(body.get("role") or "auditor"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if user is None:
        raise HTTPException(status_code=409, detail="用户名已存在")
    await _state.auth_store.record_event(
        "user_created", username=user["username"],
        remote_addr=_remote_addr(request), detail=f"by {request.state.admin['username']}",
    )
    return JSONResponse(user, status_code=201)


@router.patch("/api/users/{user_id}", tags=["Auth"], dependencies=[Depends(require_admin)])
async def update_user(user_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    if "active" in body:
        active = bool(body["active"])
        try:
            ok = await _state.auth_store.set_active(int(user_id), active)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not ok:
            raise HTTPException(status_code=404, detail="User not found")
        if not active:
            await _disconnect_user_viewers(
                int(user_id),
                reason="审批账户已停用 — 无合格审批人在线，fail-closed 自动拒绝",
                decided_by="operator_disabled",
            )
    users = await _state.auth_store.list_users()
    target = next((u for u in users if str(u["userId"]) == str(user_id)), None)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    return JSONResponse(target)


@router.post("/api/users/{user_id}/reset-password", tags=["Auth"],
             dependencies=[Depends(require_admin)])
async def reset_user_password(user_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    try:
        ok = await _state.auth_store.reset_password(
            int(user_id), str(body.get("password") or "")
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=404, detail="User not found")
    await _disconnect_user_viewers(
        int(user_id),
        reason="审批账户凭据已重置 — 无合格审批人在线，fail-closed 自动拒绝",
        decided_by="operator_revoked",
    )
    await _state.auth_store.record_event(
        "password_reset", username=f"user#{user_id}",
        remote_addr=_remote_addr(request), detail=f"by {request.state.admin['username']}",
    )
    return JSONResponse({"ok": True})


# ═══════════════════════════════════════════════════════════════════════════════
# Hosts
# ═══════════════════════════════════════════════════════════════════════════════

def _mask_host(h: dict) -> dict:
    return {k: v for k, v in h.items() if k != "token"}


def _mask_display(value):
    """Apply the configured display policy to HTTP projections of raw audit data."""
    config_store = getattr(_state, "config_store", None)
    if config_store is None or not config_store.masking().get("enabled", True):
        return value
    from setting.redact import redact_params
    return redact_params(value)


@router.get("/hosts", tags=["Hosts"])
async def get_hosts():
    result = [
        {**_mask_host(h), "status": _state.cluster.host_status.get(h["id"], "disconnected")}
        for h in _state.registry.all()
    ]
    return JSONResponse(result)


@router.post("/hosts", tags=["Hosts"], status_code=201, dependencies=[Depends(require_admin)])
async def post_hosts(request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    name = (body.get("name") or "").strip()
    address = (body.get("address") or "").strip()
    token = (body.get("token") or "").strip()
    group_id = (body.get("group_id") or "").strip()
    if not name:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="name is required")
    if not address:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="address is required")
    from transport.cluster import normalize_pointer_url
    try:
        normalize_pointer_url(address)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if _state.registry.name_exists(name):
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=f"A host named '{name}' already exists")
    host = await _state.registry.add(name, address, token, group_id)
    if token:
        try:
            await _state.credential_store.set(
                _host_token_credential(host["id"]), token,
                actor=request.state.admin["username"],
            )
        except Exception:
            await _state.registry.delete(host["id"])
            raise
        # 立即注入运行时 token,否则不重启后端时 connect 会因缺 Authorization 失败。
        _state.registry.set_runtime_token(host["id"], token)
    _log.info(f"registered host: {name} ({address}) id={host['id'][:8]}")
    return JSONResponse(_mask_host(host))


@router.post("/hosts/{host_id}/connect", tags=["Hosts"], dependencies=[Depends(require_admin)])
async def connect_host(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")
    _state.cluster.start(host)
    _log.info(f"connect requested: {host['name']} id={host_id[:8]}")
    return JSONResponse({**_mask_host(host), "status": "connecting"})


@router.post("/hosts/{host_id}/disconnect", tags=["Hosts"], dependencies=[Depends(require_admin)])
async def disconnect_host(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")
    _state.cluster.stop(host_id)
    await _state.cluster.broadcast_host_status(host_id)
    _log.info(f"disconnect requested: {host['name']} id={host_id[:8]}")
    return JSONResponse({**_mask_host(host), "status": "disconnected"})


@router.delete("/hosts/{host_id}", tags=["Hosts"], status_code=204, dependencies=[Depends(require_admin)])
async def delete_host(host_id: str):
    target = _state.registry.get(host_id)
    if not target:
        raise HTTPException(status_code=404, detail="Host not found")
    await _state.registry.delete(host_id)
    await _state.credential_store.revoke(
        _host_token_credential(host_id), actor="host-delete",
    )
    _state.cluster.stop(host_id)
    _log.info(f"removed host: {target['name']} id={host_id[:8]}")


@router.get("/hosts/{host_id}/config", tags=["Hosts"])
async def get_host_effective_config(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")
    group = _state.registry.get_group(host.get("group_id") or "")
    group_cfg = (group or {}).get("config") or {}
    eff = _state.config_store.effective_for(group_cfg)
    effective_watcher = dict(eff.get("watcher", {}))
    key = str(effective_watcher.get("apiKey", ""))
    effective_watcher["apiKey"] = f"********{key[-4:]}" if key else ""
    eff["watcher"] = effective_watcher
    notify = eff.setdefault("notify", {})
    email = notify.setdefault("email", {})
    if email.get("password"):
        email["password"] = "********"
    feishu = notify.setdefault("feishu", {})
    if feishu.get("webhook"):
        feishu["webhook"] = "********"
    defaults = await _state.config_store.masked()
    return JSONResponse({
        "host": _mask_host(host),
        "group": group,
        "effective": eff,
        "defaults": defaults,
        "config_version": f"{_state.config_store.version}:{(group or {}).get('version', 1)}",
    })


@router.get("/hosts/{host_id}/rules", tags=["Hosts"])
async def get_host_rules(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="Host not found")
    group_id = host.get("group_id") or ""
    active = _state.rules_store.effective_rules(group_id)
    return JSONResponse({
        "group_id": group_id,
        "effective": active,
        "builtin_count": _state.rules_engine.count,
        "active_count": len(active),
    })


@router.put("/hosts/{host_id}", tags=["Hosts"], dependencies=[Depends(require_admin)])
async def update_host(host_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    patch = body if isinstance(body, dict) else {}
    if "address" in patch:
        from transport.cluster import normalize_pointer_url
        try:
            normalize_pointer_url(str(patch.get("address") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if _state.registry.get(host_id) is None:
        raise HTTPException(status_code=404, detail="Host not found")
    incoming_token = str(patch.get("token") or "").strip() if "token" in patch else ""
    if incoming_token:
        await _state.credential_store.set(
            _host_token_credential(host_id), incoming_token,
            actor=request.state.admin["username"],
        )
        # 立即注入运行时 token;否则必须重启后端后 connect 才会带上新 token。
        _state.registry.set_runtime_token(host_id, incoming_token)
    try:
        host = await _state.registry.update(host_id, patch)
    except ValueError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=str(exc))
    if host is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")
    return JSONResponse(_mask_host(host))


# ═══════════════════════════════════════════════════════════════════════════════
# Agent Groups
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/groups", tags=["Groups"])
async def list_groups():
    return JSONResponse(_state.registry.groups())


@router.post("/groups", tags=["Groups"], status_code=201, dependencies=[Depends(require_admin)])
async def create_group(request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    name = (body.get("name") or "").strip()
    if not name:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="name is required")
    try:
        group = await _state.registry.add_group(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(group)


@router.get("/groups/{group_id}", tags=["Groups"])
async def get_group(group_id: str):
    group = _state.registry.get_group(group_id)
    if group is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Group not found")
    return JSONResponse(group)


@router.put("/groups/{group_id}", tags=["Groups"], dependencies=[Depends(require_admin)])
async def update_group(group_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    try:
        group = await _state.registry.update_group(group_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if group is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Group not found")
    return JSONResponse(group)


@router.delete("/groups/{group_id}", tags=["Groups"], status_code=204, dependencies=[Depends(require_admin)])
async def delete_group(group_id: str):
    try:
        group = await _state.registry.remove_group(group_id)
    except ValueError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=str(exc))
    if group is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Group not found")


@router.put("/groups/{group_id}/config", tags=["Groups"], status_code=204, dependencies=[Depends(require_admin)])
async def put_group_config(group_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    group = await _state.registry.update_group(group_id, {"config": body})
    if group is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Group not found")


# ═══════════════════════════════════════════════════════════════════════════════
# Config
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/config", tags=["Config"])
async def get_config():
    cfg = await _state.config_store.masked()
    credential = await _state.credential_store.metadata("watcher_api_key")
    watcher_cfg = dict(cfg.get("watcher", {}))
    provider_id = str(watcher_cfg.get("provider_id") or "")
    if provider_id:
        provider = await _state.model_providers.get(provider_id)
        watcher_cfg["provider"] = (
            {"id": provider_id, "name": provider["name"],
             "configured": provider["credential_configured"]}
            if provider else {"id": provider_id, "name": "", "configured": False}
        )
    return JSONResponse({
        "watcher": watcher_cfg,
        "policy": cfg.get("policy", {}),
        "dlp": cfg.get("dlp", {}),
        "ops": cfg.get("ops", {}),
        "notify": cfg.get("notify", {}),
        "masking": cfg.get("masking", {}),
        "watcherCredential": credential,
        "version": _state.config_store.version,
    })


@router.put("/config", tags=["Config"], status_code=204, dependencies=[Depends(require_admin)])
async def put_config(request: Request):
    from setting.credentials import is_masked
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    actor = request.state.admin["username"]
    if "watcher" in body:
        watcher_body = body["watcher"] if isinstance(body["watcher"], dict) else {}
        # 模型服务关联校验：provider_id 必须指向已存在的模型服务。
        provider_id = str(watcher_body.get("provider_id") or "").strip()
        if provider_id and not await _state.model_providers.get(provider_id):
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail="模型服务不存在")
        credential_name = str(watcher_body.get("credential") or "watcher_api_key").strip() or "watcher_api_key"
        incoming_key = str(watcher_body.get("apiKey", "")).strip()
        if incoming_key and not is_masked(incoming_key):
            await _state.credential_store.set(credential_name, incoming_key, actor=actor)
            _state.config_store.set_watcher_api_key(incoming_key)
    notify_body = body.get("notify") if isinstance(body.get("notify"), dict) else {}
    email_body = notify_body.get("email") if isinstance(notify_body.get("email"), dict) else {}
    feishu_body = notify_body.get("feishu") if isinstance(notify_body.get("feishu"), dict) else {}
    incoming_smtp = str(email_body.get("password") or "").strip()
    incoming_feishu = str(feishu_body.get("webhook") or "").strip()
    if incoming_smtp and not is_masked(incoming_smtp):
        await _state.credential_store.set(_SMTP_PASSWORD_CREDENTIAL, incoming_smtp, actor=actor)
    if incoming_feishu and not is_masked(incoming_feishu):
        await _state.credential_store.set(_FEISHU_WEBHOOK_CREDENTIAL, incoming_feishu, actor=actor)
    await _state.config_store.update_bundle(body, actor=actor)
    smtp_password = await _state.credential_store.get(_SMTP_PASSWORD_CREDENTIAL)
    feishu_webhook = await _state.credential_store.get(_FEISHU_WEBHOOK_CREDENTIAL)
    _state.config_store.set_notify_secrets(smtp_password, feishu_webhook)
    selected_credential = _state.config_store.watcher().get("credential") or "watcher_api_key"
    watcher_key = ""
    try:
        watcher_key = await _state.credential_store.get(selected_credential)
    except RuntimeError:
        watcher_key = ""
    if not watcher_key:
        watcher_key = await resolve_vault_secret(selected_credential) or ""
    _state.config_store.set_watcher_api_key(watcher_key)
    runtime_watcher_cfg = await resolve_watcher_runtime(
        _state.config_store.watcher(),
        _state.model_providers, _state.credential_store,
    )
    _state.watcher.configure(runtime_watcher_cfg)
    _state.watcher.set_concurrency(runtime_watcher_cfg["concurrency"])
    _state.watcher.set_timeout(runtime_watcher_cfg.get("timeout", 15))
    _state.policy.configure(_state.config_store.policy())
    _state.pipeline.configure_dlp(_state.config_store.dlp())
    ops_cfg = _state.config_store.ops()
    _state.pipeline.set_allowlist(ops_cfg.get("allowlist", []))
    _state.pipeline.set_session_allow(ops_cfg.get("sessionAllow", False))
    # 模型映射随配置保存刷新（备用模型跨服务降级依赖）。
    await _refresh_watcher_model_clients()
    _log.info("config updated and watcher re-initialized")


@router.post("/config/test", tags=["Config"], dependencies=[Depends(require_admin)])
async def test_connection(request: Request):
    from watcher.watcher import AnthropicClient, OpenAIClient
    from setting.credentials import is_masked
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    w = body.get("watcher", {})
    if not isinstance(w, dict):
        w = {}
    if str(w.get("provider_id") or "").strip():
        # 关联了模型服务时按 provider 解析地址/密钥，保证测的是实际调用服务。
        w = await resolve_watcher_runtime(
            w, _state.model_providers, _state.credential_store,
        )
    key_value = str(w.get("apiKey", "")).strip()
    if not key_value or is_masked(key_value):
        try:
            credential_name = _state.config_store.watcher().get("credential") or "watcher_api_key"
            key_value = await _state.credential_store.get(credential_name)
        except RuntimeError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    api_key = key_value
    base_url = str(w.get("baseUrl", "")).strip()
    fmt = w.get("apiFormat", "openai")
    model = str(w.get("model", "deepseek-chat")).strip()
    if not api_key:
        return JSONResponse({"ok": False, "error": "API key is required"}, status_code=400)
    try:
        if fmt == "anthropic":
            if AnthropicClient is None:
                return JSONResponse({"ok": False, "error": "anthropic package not installed"}, status_code=500)
            client = AnthropicClient(
                api_key=api_key, base_url=base_url or None,
                timeout=10.0, max_retries=0,
            )
            await _asyncio.to_thread(
                lambda: client.messages.create(
                    model=model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
            )
        else:
            if OpenAIClient is None:
                return JSONResponse({"ok": False, "error": "openai package not installed"}, status_code=500)
            client = OpenAIClient(
                api_key=api_key, base_url=base_url,
                timeout=10.0, max_retries=0,
            )
            await _asyncio.to_thread(
                lambda: client.chat.completions.create(
                    model=model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
            )
        return JSONResponse({"ok": True})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:300]}, status_code=400)


@router.delete("/config/watcher-credential", tags=["Config"], dependencies=[Depends(require_admin)])
async def revoke_watcher_credential(request: Request):
    actor = request.state.admin["username"]
    metadata = await _state.credential_store.revoke("watcher_api_key", actor=actor)
    _state.config_store.set_watcher_api_key("")
    _state.watcher.configure(_state.config_store.watcher())
    _log.info("Watcher credential revoked by %s", actor)
    return JSONResponse(metadata)


@router.get("/api/credentials", tags=["Config"], dependencies=[Depends(require_admin)])
async def list_credentials():
    """列出全部加密凭据的元数据（不含明文）。"""
    items = await _state.credential_store.list_metadata()
    return JSONResponse({"credentials": items})


@router.delete("/api/credentials/{name}", tags=["Config"], dependencies=[Depends(require_admin)])
async def revoke_credential(name: str, request: Request):
    actor = request.state.admin["username"]
    metadata = await _state.credential_store.revoke(name, actor=actor)
    if name == (_state.config_store.watcher().get("credential") or "watcher_api_key"):
        key = ""
        try:
            key = await _state.credential_store.get(name)
        except RuntimeError:
            key = ""
        _state.config_store.set_watcher_api_key(key)
        _state.watcher.configure(_state.config_store.watcher())
    return JSONResponse(metadata)


@router.post("/config/models", tags=["Config"], dependencies=[Depends(require_admin)])
async def list_models(request: Request):
    from watcher.watcher import AnthropicClient, OpenAIClient
    from setting.credentials import is_masked
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    w = body.get("watcher", {})
    if not isinstance(w, dict):
        w = {}
    if str(w.get("provider_id") or "").strip():
        # 关联了模型服务时按 provider 解析地址/密钥再拉取。
        w = await resolve_watcher_runtime(
            w, _state.model_providers, _state.credential_store,
        )
    key_value = str(w.get("apiKey", "")).strip()
    if not key_value or is_masked(key_value):
        try:
            credential_name = _state.config_store.watcher().get("credential") or "watcher_api_key"
            key_value = await _state.credential_store.get(credential_name)
        except RuntimeError as exc:
            return JSONResponse({"ok": False, "error": str(exc), "models": []}, status_code=400)
    api_key = key_value
    base_url = str(w.get("baseUrl", "")).strip()
    fmt = w.get("apiFormat", "openai")
    if not api_key:
        return JSONResponse({"ok": False, "error": "API key is required", "models": []}, status_code=400)
    try:
        if fmt == "anthropic":
            return JSONResponse({"ok": True, "models": [
                {"id": "claude-sonnet-4-20250514", "name": "Claude Sonnet 4"},
                {"id": "claude-opus-4-20250514", "name": "Claude Opus 4"},
                {"id": "claude-haiku-3.5", "name": "Claude Haiku 3.5"},
            ]})
        else:
            if OpenAIClient is None:
                return JSONResponse({"ok": False, "error": "openai package not installed", "models": []}, status_code=500)
            client = OpenAIClient(
                api_key=api_key, base_url=base_url,
                timeout=10.0, max_retries=0,
            )
            resp = await _asyncio.to_thread(lambda: client.models.list())
            models = [{"id": m.id, "name": getattr(m, "name", m.id)} for m in resp.data]
            models.sort(key=lambda x: x["id"])
            return JSONResponse({"ok": True, "models": models})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:300], "models": []}, status_code=400)


# ═══════════════════════════════════════════════════════════════════════════════
# Model providers（模型服务）— 可用模型集合管理
# ═══════════════════════════════════════════════════════════════════════════════

async def _refresh_watcher_model_clients() -> None:
    """从模型服务注册表重建「模型名 → 服务」映射并注入 Watcher。

    备用模型据此按模型名解析各自服务的 client,实现跨服务降级；
    模型服务增删改/拉取模型后调用以保持映射新鲜。
    """
    mapping: dict[str, dict] = {}
    for provider in await _state.model_providers.list():
        if not provider.get("enabled", True):
            continue
        api_key = await _state.model_providers.resolve_key(provider["id"]) or PLACEHOLDER_KEY
        for model in provider.get("models", []):
            mapping[model["id"]] = {
                "base_url": provider["base_url"],
                "api_format": provider["api_format"],
                "api_key": api_key,
            }
    _state.watcher.set_model_clients(mapping)


async def _provider_model_call(provider: dict) -> tuple[bool, list[dict] | str]:
    """调用模型服务的 /models 端点（OpenAI compatible / Anthropic）。

    返回 ``(ok, models)`` 或 ``(False, error)``；不抛异常。
    """
    from watcher.watcher import AnthropicClient, OpenAIClient

    fmt = provider["api_format"]
    base_url = str(provider["base_url"] or "").strip()
    api_key = await _state.model_providers.resolve_key(provider["id"]) or PLACEHOLDER_KEY
    try:
        if fmt == "anthropic":
            if AnthropicClient is None:
                return False, "anthropic 包未安装"
            client = AnthropicClient(
                api_key=api_key, base_url=base_url or None,
                timeout=10.0, max_retries=0,
            )
            resp = await _asyncio.to_thread(lambda: client.models.list())
        else:
            if OpenAIClient is None:
                return False, "openai 包未安装"
            client = OpenAIClient(
                api_key=api_key, base_url=base_url,
                timeout=10.0, max_retries=0,
            )
            resp = await _asyncio.to_thread(lambda: client.models.list())
        models = [{"id": m.id, "name": getattr(m, "name", m.id)} for m in resp.data]
        models.sort(key=lambda x: x["id"])
        return True, models
    except Exception as exc:
        return False, str(exc)[:300]


@router.get("/api/model-providers", tags=["ModelProviders"],
            dependencies=[Depends(require_admin)])
async def list_model_providers():
    providers = await _state.model_providers.list()
    return JSONResponse({"providers": providers})


@router.post("/api/model-providers", tags=["ModelProviders"], status_code=201,
             dependencies=[Depends(require_admin)])
async def create_model_provider(request: Request):
    from setting.credentials import is_masked
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    api_key = str(body.get("apiKey") or "")
    if is_masked(api_key):
        api_key = ""
    try:
        provider = await _state.model_providers.create(
            name=str(body.get("name") or ""),
            api_format=str(body.get("apiFormat") or "openai"),
            base_url=str(body.get("baseUrl") or ""),
            api_key=api_key,
            actor=request.state.admin["username"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _refresh_watcher_model_clients()
    return JSONResponse(provider, status_code=201)


@router.put("/api/model-providers/{provider_id}", tags=["ModelProviders"],
            dependencies=[Depends(require_admin)])
async def update_model_provider(provider_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    try:
        provider = await _state.model_providers.update(
            provider_id,
            name=body.get("name"),
            api_format=body.get("apiFormat"),
            base_url=body.get("baseUrl"),
            api_key=body.get("apiKey"),
            enabled=body.get("enabled"),
            actor=request.state.admin["username"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if provider is None:
        raise HTTPException(status_code=404, detail="模型服务不存在")
    await _refresh_watcher_model_clients()
    return JSONResponse(provider)


@router.delete("/api/model-providers/{provider_id}", tags=["ModelProviders"],
               dependencies=[Depends(require_admin)])
async def delete_model_provider(provider_id: str, request: Request):
    actor = request.state.admin["username"]
    deleted = await _state.model_providers.delete(provider_id, actor=actor)
    if not deleted:
        raise HTTPException(status_code=404, detail="模型服务不存在")
    # 若被 Watcher 引用，清除关联并热更新运行时。
    wcfg = _state.config_store.watcher()
    if str(wcfg.get("provider_id") or "") == provider_id:
        await _state.config_store.update_bundle(
            {"watcher": {"provider_id": ""}}, actor=actor,
        )
        runtime = await resolve_watcher_runtime(
            _state.config_store.watcher(),
            _state.model_providers, _state.credential_store,
        )
        _state.watcher.configure(runtime)
        _state.watcher.set_concurrency(runtime.get("concurrency", 5))
        _state.watcher.set_timeout(runtime.get("timeout", 15))
        _log.info("model provider deleted; watcher provider link cleared")
    await _refresh_watcher_model_clients()
    return JSONResponse({"ok": True})


@router.post("/api/model-providers/{provider_id}/test", tags=["ModelProviders"],
             dependencies=[Depends(require_admin)])
async def test_model_provider(provider_id: str):
    provider = await _state.model_providers.get(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="模型服务不存在")
    ok, models = await _provider_model_call(provider)
    if not ok:
        return JSONResponse({"ok": False, "error": models}, status_code=400)
    return JSONResponse({"ok": True, "models": models})


@router.post("/api/model-providers/{provider_id}/fetch-models", tags=["ModelProviders"],
             dependencies=[Depends(require_admin)])
async def fetch_provider_models(provider_id: str):
    provider = await _state.model_providers.get(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="模型服务不存在")
    ok, models = await _provider_model_call(provider)
    if not ok:
        return JSONResponse({"ok": False, "error": models}, status_code=400)
    updated = await _state.model_providers.set_models(provider_id, models)
    await _refresh_watcher_model_clients()
    return JSONResponse({
        "ok": True,
        "models": models,
        "fetched_at": (updated or {}).get("models_fetched_at", ""),
    })


@router.get("/api/watcher/diagnostics", tags=["Watcher"],
            dependencies=[Depends(require_auditor)])
async def watcher_diagnostics(limit: int = 50):
    """返回最近 Watcher 调用诊断（模型/预算/脱敏字段/错误/降级原因），进程内缓冲。"""
    entries = _state.watcher.diagnostics.recent(limit)
    return JSONResponse({"entries": entries, "count": len(entries)})


@router.get("/api/reviews", tags=["Approvals"],
            dependencies=[Depends(require_auditor)])
async def list_reviews(priority: str = "", limit: int = 200):
    """事后审计队列(v2):按 review_priority 排序的待复核调用。"""
    rows = await _state.review_store.list_pending(priority=priority, limit=limit)
    return JSONResponse({"reviews": _mask_display(rows), "count": len(rows)})


@router.post("/api/reviews/{tool_call_id}/resolve", tags=["Approvals"],
             dependencies=[Depends(require_auditor)])
async def resolve_review(tool_call_id: str, request: Request):
    """审计员处置一条复核项(confirmed/rejected/false_positive/suggest_rule)。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    resolution = str(body.get("resolution") or "confirmed").strip()[:64]
    note = str(body.get("note") or "").strip()[:2000]
    admin = request.state.admin
    row = await _state.review_store.resolve(
        tool_call_id, resolution,
        reviewer=str(admin.get("username") or ""),
        note=note,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="待复核项不存在或已处理")
    return JSONResponse({"ok": True, "review": _mask_display(row)})


# ═══════════════════════════════════════════════════════════════════════════════
# Audit + Stats
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/api/approvals", tags=["Approvals"])
async def approval_states(state: str = "", limit: int = 200):
    rows = await _state.approval_store.list(state=state, limit=limit)
    return JSONResponse({"approvals": _mask_display(rows)})


@router.get("/api/approvals/{host_id}/{tool_call_id}/history", tags=["Approvals"])
async def approval_state_history(host_id: str, tool_call_id: str):
    rows = await _state.approval_store.history(host_id, tool_call_id)
    reviews = await _state.audit.approval_reviews(host_id, tool_call_id)
    return JSONResponse({
        "history": _mask_display(rows),
        "reviews": _mask_display(reviews),
    })


@app.post("/api/approvals/signed-decision", tags=["Approvals"])
async def signed_approval_decision(request: Request):
    """一次性签名审批入口:不登录、只允许裁决单个事件。"""
    from setting.sign import load_signing_secret, verify_decision
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    body = body if isinstance(body, dict) else {}
    host_id = str(body.get("host_id") or "").strip()
    tool_call_id = str(body.get("tool_call_id") or "").strip()
    action = str(body.get("action") or "").strip()
    token = str(body.get("token") or "").strip()
    reason = str(body.get("reason") or "").strip()
    if action not in ("allow", "deny"):
        raise HTTPException(status_code=400, detail="action must be allow or deny")
    if action == "allow" and not reason:
        raise HTTPException(status_code=400, detail="放行必须填写理由")
    secret = load_signing_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="签名密钥不可用（未初始化）")
    ok, verification_reason = verify_decision(secret, token, host_id, tool_call_id, action)
    if not ok:
        raise HTTPException(status_code=403, detail=verification_reason)
    # 令牌一次性消费(原子 INSERT,重复使用返回 409)。
    import hashlib
    from store.pg import get_pool
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS signed_decision_uses ("
            " token_hash TEXT PRIMARY KEY, used_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
        )
        used = await conn.fetchval(
            "INSERT INTO signed_decision_uses (token_hash) VALUES ($1) "
            "ON CONFLICT (token_hash) DO NOTHING RETURNING used_at",
            token_hash,
        )
    if used is None:
        raise HTTPException(status_code=409, detail="该签名链接已被使用")
    resolved = await _state.pipeline.resolve_operator_decision(
        tool_call_id, action, operator=f"signed:{host_id[:8]}", reason=reason,
        role="auditor", allow_session=False,
        # 签名链接令牌已绑定 host+tool_call_id+action,跳过组授权,
        # 否则 approverIds 配置下签名审批对任何分组事件都会失效。
        bypass_group_check=True,
    )
    if not resolved:
        raise HTTPException(status_code=409, detail="该事件已被处理或不存在")
    return JSONResponse({"ok": True, "decision": action, "tool_call_id": tool_call_id})


@router.get("/api/notifications", tags=["Approvals"])
async def notification_attempts(tool_call_id: str = ""):
    """审批通知发送留痕（含重试）。"""
    if not tool_call_id:
        return JSONResponse({"attempts": []})
    rows = await _state.audit.notification_attempts(tool_call_id)
    return JSONResponse({"attempts": rows})


@router.get("/api/audit/sessions", tags=["Audit"])
async def audit_sessions(limit: int = 100, host_id: str = None):
    rows = await _state.audit.sessions(limit, host_id)
    return JSONResponse({"sessions": _mask_display(rows)})


@router.get("/api/events", tags=["Audit"])
async def runtime_events(range_key: str = "1h"):
    """Persisted approval events used to rebuild the live stream after reload."""
    windows = {
        "1h": timedelta(hours=1),
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
    }
    window = windows.get(range_key)
    if window is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="range_key must be one of: 1h, 24h, 7d")
    since = datetime.now(timezone.utc) - window
    tool_events, model_events, approval_rows = await _asyncio.gather(
        _state.audit.recent_tool_events(since, limit=2000),
        _state.audit.recent_model_events(since, limit=2000),
        _state.approval_store.list(limit=2000),
    )
    approval_events = []
    for row in approval_rows:
        if row.get("state") not in (
            "received", "evaluating", "pending_operator", "decision_sent", "pointer_ack"
        ):
            continue
        request_event = dict(row.get("request_event") or {})
        event_ts = str(request_event.get("timestamp") or row.get("created_at") or "")
        try:
            if datetime.fromisoformat(event_ts.replace("Z", "+00:00")) < since:
                continue
        except ValueError:
            pass
        analysis_event = row.get("analysis_event") or {}
        analysis = analysis_event.get("llm_analysis") or None
        status = (
            "analyzed" if row.get("state") == "pending_operator" else
            "resolved" if row.get("state") in ("decision_sent", "pointer_ack") else
            "pending"
        )
        request_event.update({
            "kind": "tool", "type": "approval_projection",
            "toolCallId": row["tool_call_id"], "hostId": row["host_id"],
            "timestamp": event_ts, "status": status,
            "version": row.get("version"),
            "analysis": analysis,
            "rule": row.get("rule") or request_event.get("rule"),
            "operatorWindowExtended": status == "analyzed",
            "operatorDeadlineAt": row.get("deadline_at"),
            "decision": row.get("outcome") or None,
            "decisionReason": row.get("reason") or None,
            "decidedBy": row.get("decided_by") or None,
            "deliveryAcknowledged": row.get("state") == "pointer_ack",
            "deliveryApplied": row.get("delivery_status") == "applied",
            "deliveryReason": row.get("reason") or "",
            "createdAt": int(datetime.fromisoformat(
                str(row.get("created_at")).replace("Z", "+00:00")
            ).timestamp() * 1000),
        })
        approval_events.append(request_event)
    rows = sorted(
        [*tool_events, *model_events, *approval_events],
        key=lambda event: (event.get("timestamp") or "", event.get("createdAt") or 0),
        reverse=True,
    )[:2000]
    return JSONResponse({"events": _mask_display(rows), "range": range_key, "since": since.isoformat()})


@router.get("/api/audit/sessions/{session_id}/trace", tags=["Audit"])
async def audit_session_trace(session_id: str):
    trace = await _state.audit.trace(session_id)
    return JSONResponse(_mask_display(trace if trace else {}))


@router.get("/api/audit/sessions/{session_id}", tags=["Audit"])
async def audit_session(session_id: str):
    detail = await _state.audit.session_detail(session_id)
    if detail is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse(_mask_display(detail))


@router.get("/api/audit/export", tags=["Audit"])
async def audit_export(range: str = "24h", format: str = "json", host_id: str = ""):
    """审计导出:JSON 数据包或独立 HTML 报告。"""
    windows = {"1h": 1, "24h": 24, "7d": 168}
    hours = windows.get(range, 24)
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    sessions = await _state.audit.sessions_since(
        since, limit=300, host_id=host_id or None,
    )
    detail = []
    for session in sessions:
        session_id = session.get("session_id")
        trace = await _state.audit.trace(session_id) if session_id else {}
        detail.append({"session": session, "trace": trace})
    if getattr(_state, "config_store", None) is not None \
            and _state.config_store.masking().get("export", True):
        from setting.redact import redact_params
        detail = redact_params(detail)
    integrity = await _state.audit.verify_integrity()
    payload = build_export_payload(detail, integrity, range)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    if format == "html":
        return Response(
            render_audit_html(payload),
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="agentjudge-audit-{stamp}.html"'},
        )
    if format != "json":
        raise HTTPException(status_code=400, detail="format must be json or html")
    return Response(
        dumps_json(payload),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="agentjudge-audit-{stamp}.json"'},
    )


@router.get("/api/audit/eval", tags=["Audit"])
async def audit_eval(host_id: str = None):
    latest = await _state.audit.latest_eval()
    online = await _state.audit.eval_online(host_id)
    return JSONResponse({"labeled": latest, "online": online})


@router.get("/api/stats", tags=["Audit"])
async def stats(host_id: str = None):
    s = await _state.audit.stats(host_id)
    return JSONResponse(s)


@router.get("/api/alerts", tags=["Audit"])
async def alerts(host_id: str = None):
    rows = await _state.audit.alerts(host_id=host_id)
    return JSONResponse({"alerts": rows})


@router.get("/api/audit/rule-hits", tags=["Audit"])
async def rule_hits(host_id: str = None):
    rows = await _state.audit.rule_hits(host_id)
    return JSONResponse({"hits": rows})


@router.get("/api/audit/timeseries", tags=["Audit"])
async def timeseries(host_id: str = None):
    rows = await _state.audit.timeseries(host_id=host_id)
    return JSONResponse({"buckets": rows})


@router.get("/api/audit/verify", tags=["Audit"])
async def audit_verify():
    result = await _state.audit.verify_integrity()
    return JSONResponse(result)


def _retention_days(value: object) -> int:
    try:
        return max(1, min(3650, int(value)))
    except (TypeError, ValueError):
        return 90


@router.get("/api/audit/retention", tags=["Audit"])
async def audit_retention_status(days: int | None = None):
    configured = _retention_days(os.environ.get("AGENTJUDGE_AUDIT_RETENTION_DAYS", 90))
    return JSONResponse(await _state.audit.retention_status(days or configured))


@router.post("/api/audit/retention/run", tags=["Audit"],
             dependencies=[Depends(require_admin)])
async def audit_retention_run(request: Request):
    """Explicit, bounded purge; never runs automatically at application startup."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict) or body.get("confirm") != "PURGE":
        raise HTTPException(status_code=400, detail="confirm must be PURGE")
    days = _retention_days(body.get(
        "days", os.environ.get("AGENTJUDGE_AUDIT_RETENTION_DAYS", 90),
    ))
    try:
        limit = max(1, min(1000, int(body.get("limit", 1000))))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid retention limit")
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    admin = request.state.admin or {}
    actor = f"{admin.get('username', '')}#{admin.get('userId', '')}"
    try:
        result = await _state.audit.purge_before(cutoff, actor, limit)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return JSONResponse({**result, "days": days, "cutoff": cutoff.isoformat()})


def _prometheus_text(audit_stats: dict, approval_counts: dict, host_status: dict) -> str:
    """Render a deliberately low-cardinality Prometheus exposition."""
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
        safe_state = str(state).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")
        lines.append(f'agentjudge_approvals{{state="{safe_state}"}} {int(count)}')
    status_counts: dict[str, int] = {}
    for status in host_status.values():
        status_counts[str(status or "unknown")] = status_counts.get(str(status or "unknown"), 0) + 1
    lines.extend([
        "# HELP agentjudge_pointer_hosts Pointer hosts by connection state.",
        "# TYPE agentjudge_pointer_hosts gauge",
    ])
    for status, count in sorted(status_counts.items()):
        safe_status = status.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")
        lines.append(f'agentjudge_pointer_hosts{{status="{safe_status}"}} {count}')
    return "\n".join(lines) + "\n"


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request):
    """Token-protected operational metrics; disabled when no token is set."""
    expected = os.environ.get("AGENTJUDGE_METRICS_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    authorization = request.headers.get("authorization", "")
    supplied = authorization[7:] if authorization.startswith("Bearer ") else ""
    if not supplied or not hmac.compare_digest(supplied, expected):
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    audit_stats, approval_counts = await _asyncio.gather(
        _state.audit.stats(), _state.approval_store.state_counts(),
    )
    body = _prometheus_text(
        audit_stats, approval_counts, dict(_state.cluster.host_status),
    )
    return Response(body, media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/api/audit/blocks", tags=["Audit"])
async def audit_blocks(limit: int = 50, host_id: str = None):
    rows = await _state.audit.recent_blocks(limit, host_id)
    return JSONResponse({"blocks": rows})


# ═══════════════════════════════════════════════════════════════════════════════
# Rules
# ═══════════════════════════════════════════════════════════════════════════════


@router.get("/api/rules", tags=["Rules"])
async def get_rules(group_id: str = ""):
    rules = await _state.rules_store.list_rules(group_id)
    rules["builtin"] = _state.rules_engine.builtin_rules
    return JSONResponse(rules)


@router.post("/api/rules", tags=["Rules"], status_code=201, dependencies=[Depends(require_admin)])
async def create_rule(request: Request):
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="请求内容不是有效的 JSON") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求内容必须是对象")

    group_id = str(body.get("group_id") or "").strip()
    if not group_id or _state.registry.get_group(group_id) is None:
        raise HTTPException(status_code=400, detail="请选择有效的验证主机组")

    try:
        rule = await _state.rules_store.create_manual_candidate(
            pattern=body.get("pattern", ""),
            source_tool=body.get("source_tool", "*"),
            reason=body.get("reason", ""),
            group_id=group_id,
            created_by=request.state.admin["username"],
            action=str(body.get("action") or "deny"),
            severity=str(body.get("severity") or "high"),
        )
    except ValueError as exc:
        status = 409 if "已经存在" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return JSONResponse(rule, status_code=201)


@router.post("/api/rules/candidates/{candidate_id}/shadow", tags=["Rules"], dependencies=[Depends(require_admin)])
async def shadow_candidate(candidate_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    result = await _state.rules_store.start_shadow(
        candidate_id, body.get("scope_id", ""), body.get("reviewed_by", "admin")
    )
    if result is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail="Candidate is missing or not in candidate state")
    return JSONResponse(result)


_REPLAY_WINDOW = timedelta(days=7)


async def _replay_for_rule(pattern: str, tool_selector: str) -> dict:
    """Best-effort historical replay for a rule about to be promoted.

    Bounded by REPLAY_SAMPLE_LIMIT / REPLAY_TIME_BUDGET_S; any failure is
    reported in the payload instead of raised so promotion is never blocked.
    """
    try:
        audit = getattr(_state, "audit", None)
        if audit is None:
            return {"status": "unavailable", "note": "审计存储未就绪",
                    "sampled": 0, "matched": 0, "ratio": 0.0, "by_tool": {}}
        since = datetime.now(timezone.utc) - _REPLAY_WINDOW
        events = await _asyncio.wait_for(
            audit.recent_tool_events(since, limit=2000), timeout=REPLAY_TIME_BUDGET_S * 2
        )
        return await _asyncio.wait_for(
            _asyncio.to_thread(replay_pattern, pattern, tool_selector, events),
            timeout=REPLAY_TIME_BUDGET_S * 2,
        )
    except _asyncio.TimeoutError:
        return {"status": "timeout", "note": "回放取样超时",
                "sampled": 0, "matched": 0, "ratio": 0.0, "by_tool": {}}
    except Exception as exc:  # replay is advisory — never block promotion
        _log.warning("rule replay failed: %s", exc)
        return {"status": "error", "note": f"回放失败：{exc}",
                "sampled": 0, "matched": 0, "ratio": 0.0, "by_tool": {}}


@router.post("/api/rules/pending/{candidate_id}/approve", tags=["Rules"], dependencies=[Depends(require_admin)])
async def approve_candidate(candidate_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    scope = body.get("scope", "group") if isinstance(body, dict) else "group"
    scope_id = body.get("scope_id", "") if isinstance(body, dict) else ""
    mandatory = bool(body.get("mandatory", False)) if isinstance(body, dict) else False
    reviewed_by = body.get("reviewed_by", "admin") if isinstance(body, dict) else "admin"
    result = await _state.rules_store.approve(
        candidate_id, scope, scope_id, reviewed_by, mandatory
    )
    if result is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Candidate not found")
    if isinstance(result, dict) and result.get("blocked"):
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=result)
    # Pre-promotion replay over historical audit samples + refreshed advice.
    replay = await _replay_for_rule(result.get("pattern", ""), result.get("tool_selector", "*"))
    result["replay"] = replay
    result["advice"] = promotion_advice(
        result.get("confidence"),
        result.get("shadow_hits"),
        result.get("false_positives"),
        replay=replay,
    )
    return JSONResponse(result)


@router.post("/api/rules/candidates/{candidate_id}/activate", tags=["Rules"], dependencies=[Depends(require_admin)])
async def activate_candidate(candidate_id: str, request: Request):
    return await approve_candidate(candidate_id, request)


@router.post("/api/rules/pending/{candidate_id}/reject", tags=["Rules"], status_code=204, dependencies=[Depends(require_admin)])
async def reject_candidate(candidate_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    ok = await _state.rules_store.reject(candidate_id, body.get("reviewed_by", "admin"))
    if not ok:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Candidate not found")


@router.post("/api/rules/{rule_id}/false-positive", tags=["Rules"], dependencies=[Depends(require_admin)])
async def mark_false_positive(rule_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    result = await _state.rules_store.record_false_positive(
        rule_id,
        source=body.get("source", "operator"),
        note=body.get("note", ""),
        tool_call_id=body.get("tool_call_id", ""),
    )
    if result is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Shadow rule not found")
    return JSONResponse(result)


@router.post("/api/rules/{rule_id}/retire", tags=["Rules"], status_code=204, dependencies=[Depends(require_admin)])
async def retire_rule(rule_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    ok = await _state.rules_store.retire(rule_id, body.get("reviewed_by", "admin"))
    if not ok:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Active rule not found")


# ── 规则例外与版本回滚 ────────────────────────────────────────────────────────

@router.get("/api/rules/exceptions", tags=["Rules"])
async def list_rule_exceptions(rule_id: str = ""):
    rows = await _state.rules_store.list_exceptions(
        int(rule_id) if str(rule_id).strip().isdigit() else None
    )
    return JSONResponse({"exceptions": rows})


@router.post("/api/rules/{rule_id}/exceptions", tags=["Rules"], dependencies=[Depends(require_admin)])
async def create_rule_exception(rule_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    try:
        row = await _state.rules_store.create_exception(
            rule_id,
            scope_type=str(body.get("scope_type") or "group"),
            scope_id=str(body.get("scope_id") or ""),
            reason=str(body.get("reason") or ""),
            expires_at=str(body.get("expires_at") or ""),
            actor=request.state.admin["username"],
        )
    except ValueError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Active rule not found")
    return JSONResponse(row)


@router.post("/api/rules/exceptions/{exception_id}/revoke", tags=["Rules"], status_code=204, dependencies=[Depends(require_admin)])
async def revoke_rule_exception(exception_id: str, request: Request):
    ok = await _state.rules_store.revoke_exception(
        exception_id, request.state.admin["username"]
    )
    if not ok:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Exception not found")


@router.get("/api/rules/{rule_id}/versions", tags=["Rules"])
async def list_rule_versions(rule_id: str):
    rows = await _state.rules_store.rule_versions(rule_id)
    return JSONResponse({"versions": rows})


@router.post("/api/rules/{rule_id}/rollback", tags=["Rules"], dependencies=[Depends(require_admin)])
async def rollback_rule(rule_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    try:
        to_version = int(body.get("to_version") or 0)
    except (TypeError, ValueError):
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="to_version is required")
    row = await _state.rules_store.rollback_rule(
        rule_id, to_version, request.state.admin["username"]
    )
    if row is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Rule or version not found")
    return JSONResponse(row)


# ═══════════════════════════════════════════════════════════════════════════════
# 单事件策略试运行
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/api/trial-run", tags=["Trial"], dependencies=[Depends(require_admin)])
async def trial_run(request: Request):
    """对指定主机（或主机组/全局）的工具调用运行完整裁决链，但不执行、不落库。"""
    from fastapi import HTTPException
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be an object")

    host_id = str(body.get("host_id") or "").strip()
    group_id = str(body.get("group_id") or "").strip()
    tool_name = str(body.get("tool_name") or "").strip()
    if not tool_name:
        raise HTTPException(status_code=400, detail="tool_name is required")

    params = body.get("params")
    if params is not None and not isinstance(params, dict):
        raise HTTPException(status_code=400, detail="params must be an object")
    intent = body.get("intent")
    if intent is not None and not isinstance(intent, str):
        intent = str(intent)
    include_watcher = bool(body.get("include_watcher", True))

    eff = None
    host_label = host_id or group_id or "global"
    if not host_id and group_id:
        # 主机组试运行：按组配置构造有效配置（等价于组内主机的解析结果）。
        registry = _state.registry
        group_cfg = registry.group_config(group_id)
        group = registry.get_group(group_id) or {}
        eff = _state.config_store.effective_for(group_cfg)
        eff["group_id"] = group_id
        eff["group_name"] = group.get("name", "")
        eff["config_version"] = (
            f"{_state.config_store.version}:{group.get('version', 1)}"
        )
        eff["rules_disabled"] = set()
        eff["rules_added"] = _state.rules_store.effective_rules(group_id)
        eff["shadow_rules"] = _state.rules_store.shadow_rules(group_id)

    result = await _state.pipeline.simulate_event(
        host_label, tool_name, params or {}, intent,
        eff=eff, include_watcher=include_watcher,
    )
    return JSONResponse(result)


@router.post("/api/system/self-check", tags=["System"])
async def system_self_check():
    """集中自检:PG/时间/Watcher/Pointer/协议/积压/未确认/审计。"""
    from systemcheck import run_self_check
    return JSONResponse(await run_self_check(_state))


# ═══════════════════════════════════════════════════════════════════════════════
# Skills
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/api/skills/scan", tags=["Skills"], dependencies=[Depends(require_admin)])
async def skill_scan(request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    root_str = (body.get("root") or "").strip()
    if not root_str:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="root is required")
    root = Path(root_str)
    if not root.is_dir():
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="root must be an existing directory")
    configured_roots = [
        Path(value).expanduser().resolve()
        for value in os.environ.get("AGENTJUDGE_SKILL_SCAN_ROOTS", "").split(os.pathsep)
        if value.strip()
    ]
    resolved_root = root.resolve()
    if not configured_roots or not any(
        resolved_root == allowed or resolved_root.is_relative_to(allowed)
        for allowed in configured_roots
    ):
        raise HTTPException(
            status_code=403,
            detail="root is outside AGENTJUDGE_SKILL_SCAN_ROOTS; use Pointer sync or configure an allowed root",
        )
    from skill.model import load_skill
    from skill.scanner import SkillScanner
    from skill.contract import extract_contract
    skill = await _asyncio.to_thread(load_skill, root)
    findings_objs = await _asyncio.to_thread(SkillScanner().scan, skill)
    watcher = _state.watcher
    llm = watcher.complete if (watcher is not None and watcher.is_configured) else None
    contract = await _asyncio.to_thread(extract_contract, skill, findings_objs, llm)
    findings = [
        {"rule_id": f.rule_id, "category": f.category, "severity": f.severity,
         "message": f.message, "evidence": f.evidence, "where": f.where,
         "line": f.line, "confidence": f.confidence}
        for f in findings_objs
    ]
    risk = contract.risk
    await _state.skill_store.upsert(contract, findings, risk)
    scan = await _state.skill_store.get_by_hash(contract.package_hash)
    return JSONResponse(scan or {
        "contract": contract.to_dict(), "findings": findings, "risk": risk
    })


@router.get("/api/skills", tags=["Skills"])
async def skill_list(host_id: str = ""):
    items = await _state.skill_store.list(host_id=host_id)
    return JSONResponse({"skills": items})


@router.get("/api/skills/scans/{scan_id}", tags=["Skills"])
async def skill_scan_detail(scan_id: str):
    scan = await _state.skill_store.get_scan(scan_id)
    if scan is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill scan not found")
    return JSONResponse(scan)


@router.get("/api/skills/scans/{scan_id}/diff/{other_id}", tags=["Skills"])
async def skill_scan_diff(scan_id: str, other_id: str):
    from skill.diff import diff_scans
    base = await _state.skill_store.get_scan(scan_id)
    if base is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=f"Skill scan {scan_id} not found")
    target = await _state.skill_store.get_scan(other_id)
    if target is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=f"Skill scan {other_id} not found")
    if base["name"] != target["name"]:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Cannot diff scans of different skills")
    return JSONResponse(diff_scans(base, target))


@router.get("/api/skills/deployments", tags=["Skills"])
async def skill_deployments(skill_name: str = "", package_hash: str = ""):
    rows = await _state.skill_store.deployments(skill_name, package_hash)
    return JSONResponse({"deployments": rows})


@router.get("/api/skills/revisions", tags=["Skills"])
async def skill_revisions(host_id: str = None):
    from skill.reback import compute_revisions
    edge_rows = await _state.audit.dataflow_edges_rows(host_id)
    skill_summaries = await _state.skill_store.list()
    skill_recs: list[dict] = []
    for s in skill_summaries:
        rec = await _state.skill_store.get(s["name"])
        if rec:
            skill_recs.append(rec)
    revisions = compute_revisions(edge_rows, skill_recs)
    return JSONResponse({"revisions": revisions})


@router.post("/api/skills/revisions/{skill}/approve", tags=["Skills"], dependencies=[Depends(require_admin)])
async def approve_skill_revision(skill: str):
    from urllib.parse import unquote
    from skill.reback import apply_revision, compute_revisions
    skill_name = unquote(skill)
    edge_rows = await _state.audit.dataflow_edges_rows()
    skill_summaries = await _state.skill_store.list()
    skill_recs: list[dict] = []
    for s in skill_summaries:
        rec = await _state.skill_store.get(s["name"])
        if rec:
            skill_recs.append(rec)
    revisions = compute_revisions(edge_rows, skill_recs)
    target = next((r for r in revisions if r["skill"] == skill_name and r["candidate"]), None)
    if target is None or target["candidate"] is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="No revision candidate for this skill")
    to_band = target["candidate"]["to"]
    ok = await apply_revision(_state.skill_store, skill_name, to_band)
    if not ok:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill not found")
    return JSONResponse({"ok": True, "skill": skill_name, "risk": to_band})


@router.post("/api/skills/revisions/{skill}/reject", tags=["Skills"], status_code=204, dependencies=[Depends(require_admin)])
async def reject_skill_revision(skill: str):
    from urllib.parse import unquote
    skill_name = unquote(skill)
    rec = await _state.skill_store.get(skill_name)
    if rec is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill not found")


@router.get("/api/skills/{name}/versions", tags=["Skills"])
async def skill_versions(name: str):
    from urllib.parse import unquote
    versions = await _state.skill_store.scans_by_name(unquote(name))
    return JSONResponse({"versions": versions})


@router.get("/api/skills/{name}", tags=["Skills"])
async def skill_get(name: str):
    from urllib.parse import unquote
    rec = await _state.skill_store.get(unquote(name))
    if rec is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill not found")
    return JSONResponse(rec)


# ═══════════════════════════════════════════════════════════════════════════════
# WebSocket (viewer)
# ═══════════════════════════════════════════════════════════════════════════════

@app.websocket("/ws")
async def viewer_ws(websocket: WebSocket):
    import json as _json_mod
    from aiohttp import WSMsgType

    # Browser WebSockets use the same revocable HttpOnly session as HTTP APIs.
    token = websocket.cookies.get(_SESSION_COOKIE, "")
    session = await _state.auth_store.session(token)
    if not session:
        await websocket.close(code=4001)
        return
    session_id = session["sessionId"]

    # Origin check
    origin = websocket.headers.get("origin", "")
    host = websocket.headers.get("host", "")
    from urllib.parse import urlparse
    oh = urlparse(origin).hostname if origin else ""
    request_host = urlparse(f"//{host}").hostname or ""
    if oh and oh not in ("localhost", "127.0.0.1", "::1", request_host):
        await websocket.close(code=4003)
        return

    await websocket.accept()
    hub = _state.hub
    cluster = _state.cluster
    pipeline = _state.pipeline
    registry = _state.registry

    hub.add(websocket)
    _state.viewer_sessions.setdefault(session_id, set()).add(websocket)
    _state.viewer_identities[session_id] = {
        "userId": int(session.get("userId") or 0),
        "username": str(session.get("username") or ""),
        "role": str(session.get("role") or ""),
    }
    await pipeline.operator_presence_changed()
    _log.info(f"viewer connected ({hub.count})")

    for h in registry.all():
        import json
        await websocket.send_text(json.dumps({
            "type": "host_status",
            "hostId": h["id"],
            "status": cluster.host_status.get(h["id"], "disconnected"),
        }))

    snap = hub.snapshot()
    # Empty snapshots are meaningful: they clear stale client-side approvals
    # after a backend restart or while the browser was disconnected.
    import json
    await websocket.send_text(json.dumps({"type": "snapshot", "events": snap}))

    try:
        while True:
            expires_at = datetime.fromisoformat(session["expiresAt"])
            remaining = max(0.0, (expires_at - datetime.now(timezone.utc)).total_seconds())
            data = await _asyncio.wait_for(websocket.receive_text(), timeout=remaining)
            try:
                msg = json.loads(data)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "approval_decision" and msg.get("toolCallId"):
                tool_call_id = msg["toolCallId"]
                decision = str(msg.get("decision") or "")
                if decision not in ("allow", "deny", "refuse"):
                    _log.warning("invalid approval decision ignored: %r", decision)
                    continue
                # Identity comes from the authenticated server-side session,
                # never from a browser-provided display string.
                live_session = await _state.auth_store.session(token)
                if not live_session:
                    await websocket.close(code=4001)
                    break
                if live_session.get("role") not in ("admin", "auditor"):
                    await websocket.send_text(json.dumps({
                        "type": "approval_error",
                        "toolCallId": tool_call_id,
                        "message": "需要审计权限",
                    }))
                    continue
                reason = str(msg.get("reason") or "")
                if decision == "allow" and not reason.strip():
                    await websocket.send_text(json.dumps({
                        "type": "approval_error",
                        "toolCallId": tool_call_id,
                        "message": "放行必须填写理由",
                    }))
                    continue
                operator = live_session["username"]
                _log.info(f"approval_decision: {decision} {tool_call_id[:8]} by {operator}")
                await pipeline.resolve_operator_decision(
                    tool_call_id, decision, operator, reason,
                    role=live_session.get("role", ""),
                    operator_id=str(live_session.get("userId") or ""),
                    allow_session=bool(msg.get("allowSession")),
                )
    except _asyncio.TimeoutError:
        try:
            await websocket.close(code=4001)
        except Exception:
            pass
    except WebSocketDisconnect:
        pass

    hub.discard(websocket)
    session_viewers = _state.viewer_sessions.get(session_id)
    if session_viewers is not None:
        session_viewers.discard(websocket)
        if not session_viewers:
            _state.viewer_sessions.pop(session_id, None)
            _state.viewer_identities.pop(session_id, None)
    _log.info(f"viewer disconnected ({hub.count})")
    await pipeline.operator_presence_changed()


# ═══════════════════════════════════════════════════════════════════════════════
# Include the protected router
# ═══════════════════════════════════════════════════════════════════════════════

app.include_router(router)

# ═══════════════════════════════════════════════════════════════════════════════
# Static files + SPA fallback (MUST be after router)
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/", include_in_schema=False)
async def index():
    return HTMLResponse(content=_state.html)

assets_dir = DIST_DIR / "assets"
if assets_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")


@app.exception_handler(404)
async def spa_fallback(request: Request, exc):
    """Serve SPA shell for unmatched client-side routes.
    Browser navigation (Accept: text/html) always gets the SPA shell so that
    client-side routes like /hosts, /traffic don't collide with API endpoints."""
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return HTMLResponse(content=_state.html)
    return JSONResponse(status_code=404, content={"detail": "Not Found"})


# ═══════════════════════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    setup_logging()
    import uvicorn
    uvicorn.run(app, host="localhost", port=PORT, log_level="info")


if __name__ == "__main__":
    main()
