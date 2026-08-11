"""AgentJudge entrypoint — FastAPI.

Thin wiring layer: constructs the components from the backend package,
connects them, registers routes, and runs the uvicorn server.

Run from the backend directory:  uv run python -m server
"""

import asyncio as _asyncio
import hmac
import os
import platform as _platform
import sys as _sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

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
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from log import get_logger, setup_logging
from adapters.review_dispatcher import ReviewNotificationDispatcher
from api.audit import AuditBoundary
from api.auth import AuthBoundary
from api.hosts import create_hosts_router, host_token_credential
from api.metrics import prometheus_text
from api.middleware import HTTPSecurityMiddleware, SPANavigationMiddleware
from api.origin import browser_origin_allowed, trusted_origins
from api.providers import create_providers_router, refresh_model_clients
from api.rules import RulesBoundary
from api.runtime import RuntimeBoundary
from api.settings import create_settings_router, validate_watcher_limits
from api.skills import SkillsBoundary
from setting.vault import resolve_vault_secret, vault_configuration_status
from setting.model_providers import ModelProviderStore, resolve_watcher_runtime
from setting.application import (
    FEISHU_WEBHOOK_CREDENTIAL as _FEISHU_WEBHOOK_CREDENTIAL,
    SMTP_PASSWORD_CREDENTIAL as _SMTP_PASSWORD_CREDENTIAL,
)
from time_budget import CLUSTER_CLIENT_TIMEOUT_S

if TYPE_CHECKING:
    from audit.store import AuditStore
    from engine.evaluator import RulesEngine
    from engine.repository import RulesStore
    from setting.auth import AuthStore
    from setting.credentials import CredentialStore
    from setting.service import ConfigStore, HostRegistry
    from skill.store import SkillStore
    from store.pg import RuntimeLease
    from runtime.leadership import RuntimeLeadership
    from supervision.approval_store import ApprovalStateStore
    from supervision.pipeline import ApprovalPipeline
    from supervision.policy import Policy
    from supervision.review_store import ReviewStore
    from transport.cluster import ClusterManager
    from transport.hub import ViewerHub
    from watcher.watcher import Watcher

_log = get_logger(__name__)

PORT = 3001
HERE = Path(__file__).resolve().parent                        # backend/
ROOT = HERE.parent                                          # repo root
WEB_DIR = ROOT / "frontend"
DIST_DIR = WEB_DIR / "dist"



# ═══════════════════════════════════════════════════════════════════════════════
# App state — singleton holder for all components
# ═══════════════════════════════════════════════════════════════════════════════

class AppState:
    """Runtime dependency container populated during application startup."""

    config_store: "ConfigStore"
    credential_store: "CredentialStore"
    model_providers: ModelProviderStore
    auth_store: "AuthStore"
    watcher: "Watcher"
    policy: "Policy"
    audit: "AuditStore"
    skill_store: "SkillStore"
    rules_engine: "RulesEngine"
    rules_store: "RulesStore"
    registry: "HostRegistry"
    hub: "ViewerHub"
    cluster: "ClusterManager"
    pipeline: "ApprovalPipeline"
    review_store: "ReviewStore"
    approval_store: "ApprovalStateStore"
    leadership: "RuntimeLeadership"
    viewer_sessions: dict[str, set[WebSocket]]
    viewer_identities: dict[str, dict]
    html: bytes


_state = AppState()

# ═══════════════════════════════════════════════════════════════════════════════
# Lifespan
# ═══════════════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──
    if load_dotenv is not None:
        load_dotenv(ROOT / ".env")

    vault_status = vault_configuration_status()
    if vault_status["configured"] and not vault_status["ok"]:
        raise RuntimeError("Vault startup self-check failed: " + vault_status["detail"])
    _log.info("Vault startup self-check: %s", vault_status["detail"])
    try:
        configured_origins = trusted_origins()
    except ValueError as exc:
        raise RuntimeError(f"browser origin startup self-check failed: {exc}") from exc
    _log.info(
        "browser origin startup self-check: exact same-origin + %s trusted origin(s); "
        "proxy headers %s",
        len(configured_origins),
        "enabled" if os.environ.get("AGENTJUDGE_TRUST_PROXY_HEADERS", "").strip().lower()
        in {"1", "true", "yes", "on"} else "disabled",
    )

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
    from supervision.cross_session import CrossSessionRegistry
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
    cross_session = CrossSessionRegistry()
    pipeline = ApprovalPipeline(hub, watcher, cluster, rules, policy, audit, rules_store,
                                skill_store=skill_store, contract_guard=contract_guard,
                                history=history, honeytokens=honeytokens,
                                session_resolver=session_resolver,
                                approval_store=approval_store,
                                review_store=review_store,
                                cross_session=cross_session)
    cluster.set_message_handler(pipeline.handle_message)

    # Migrations own the schema. Stores only seed/load data after this point.
    from store.migrations import migrate
    await migrate()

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
    initial_integrity = await audit.verify_integrity()
    if not initial_integrity.get("ok"):
        raise RuntimeError(
            "audit integrity verification failed at startup: "
            + str(initial_integrity.get("reason") or "unknown integrity failure")
        )
    _log.info(
        "startup audit integrity verified: %s/%s rows · external anchor: %s",
        initial_integrity.get("verified", 0), initial_integrity.get("total", 0),
        "configured" if audit.external_anchor_configured else "missing",
    )
    await approval_store.init()
    await review_store.init()
    await cross_session.init()
    await skill_store.init()
    await registry.init()
    for host in registry.all():
        credential_name = host_token_credential(host["id"])
        legacy_token = str(host.get("token") or "")
        if legacy_token and not (await credential_store.metadata(credential_name))["configured"]:
            await credential_store.set(credential_name, legacy_token, actor="host-migration")
        registry.set_runtime_token(host["id"], await credential_store.get(credential_name))
    await registry.scrub_persisted_tokens()
    # Load caches only after data migrations have normalised persisted rows.
    await rules_store.init()
    # 内置默认模型服务依赖迁移建表，必须在 migrate() 之后写入。
    await model_providers.ensure_default()
    # 模型服务（provider）关联解析：watcher 配置带 provider_id 时，
    # baseUrl/apiFormat/apiKey 由 provider 解析出来再注入运行时。
    runtime_watcher_cfg = await resolve_watcher_runtime(
        config_store.watcher(), model_providers, credential_store
    )
    watcher.set_concurrency(runtime_watcher_cfg["concurrency"])
    watcher.configure(runtime_watcher_cfg)
    policy.configure(config_store.policy())
    pipeline.configure_dlp(config_store.dlp())
    pipeline.set_masking(config_store.masking().get("broadcast", True))
    ops_cfg = config_store.ops()
    pipeline.set_session_allow(ops_cfg.get("sessionAllow", False))
    viewer_sessions: dict[str, set] = {}
    viewer_identities: dict[str, dict] = {}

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
        }
    pipeline.set_host_resolver(_resolver)

    review_notifications = ReviewNotificationDispatcher(config_store.notify, audit)
    pipeline.set_review_notifier(review_notifications.notify)

    # Expose to app state
    _state.config_store = config_store
    _state.credential_store = credential_store
    _state.model_providers = model_providers
    _state.auth_store = auth_store
    _state.watcher = watcher
    _state.policy = policy
    _state.audit = audit
    async def _persist_watcher_diag(entry: dict) -> None:
        audit_store = getattr(_state, "audit", None)
        if audit_store is None:
            return
        try:
            await audit_store.note_watcher_diagnostic(entry)
        except Exception as exc:
            _log.warning("watcher diagnostic persist failed: %r", exc)
    watcher.set_diagnostic_sink(_persist_watcher_diag)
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

    activation_count = 0

    async def _activate_runtime() -> list[dict]:
        """Reload database truth before this process owns Pointer traffic."""
        nonlocal activation_count
        if activation_count:
            takeover_integrity = await audit.verify_integrity()
            if not takeover_integrity.get("ok"):
                raise RuntimeError(
                    "audit integrity verification failed before runtime takeover: "
                    + str(takeover_integrity.get("reason") or "unknown failure")
                )
        await config_store.reload()
        await registry.reload()
        for host in registry.all():
            registry.set_runtime_token(
                host["id"],
                await credential_store.get(host_token_credential(host["id"])),
            )
        await rules_store.reload()

        watcher_credential = (
            config_store.watcher().get("credential") or "watcher_api_key"
        )
        watcher_key = await credential_store.get(watcher_credential)
        if not watcher_key:
            watcher_key = await resolve_vault_secret(watcher_credential) or ""
        config_store.set_watcher_api_key(watcher_key)
        config_store.set_notify_secrets(
            await credential_store.get(_SMTP_PASSWORD_CREDENTIAL),
            await credential_store.get(_FEISHU_WEBHOOK_CREDENTIAL),
        )
        runtime_watcher = await resolve_watcher_runtime(
            config_store.watcher(), model_providers, credential_store,
        )
        watcher.configure(runtime_watcher)
        watcher.set_concurrency(runtime_watcher["concurrency"])
        policy.configure(config_store.policy())
        pipeline.configure_dlp(config_store.dlp())
        pipeline.set_session_allow(config_store.ops().get("sessionAllow", False))
        await _refresh_watcher_model_clients()
        activation_count += 1
        return [host for host in registry.all() if host.get("enabled", True)]

    from runtime.leadership import RuntimeLeadership
    leadership = RuntimeLeadership(cluster, _activate_runtime)
    _state.leadership = leadership
    await leadership.start()
    audit.start_integrity_monitor()

    from runtime.health_alerts import PointerHealthMonitor
    health_monitor = PointerHealthMonitor(
        registry=registry, cluster=cluster,
        notify_config=config_store.notify, audit=audit,
    )
    _state.health_monitor = health_monitor
    await health_monitor.start()

    enabled_hosts = [host for host in registry.all() if host.get("enabled", True)]

    wcfg = config_store.watcher()
    watcher_state = (
        f"on · {wcfg.get('model', '')}"
        if wcfg.get("apiKey") else "not configured (fail-closed)"
    )
    _log.info(f"ready · hosts: {len(enabled_hosts)} dialing / {len(registry.all())} registered "
              f"· watcher: {watcher_state} · dlp: {'on' if config_store.dlp().get('enabled', True) else 'off'} "
              f"· runtime: {leadership.role}")

    try:
        yield
    finally:
        # ── Shutdown ──
        await review_notifications.close()
        try:
            await leadership.stop()
        finally:
            try:
                await health_monitor.stop()
            finally:
                await audit.close()
                await skill_store.close()


# ═══════════════════════════════════════════════════════════════════════════════
# App
# ═══════════════════════════════════════════════════════════════════════════════

app = FastAPI(title="AgentJudge", version="1.0.0", lifespan=lifespan)
app.add_middleware(SPANavigationMiddleware, html=lambda: _state.html)
app.add_middleware(HTTPSecurityMiddleware)

_auth = AuthBoundary(_state, _log)
_auth.register(app)
require_auth = _auth.require_auth
require_admin = _auth.require_admin
require_auditor = _auth.require_auditor


@app.middleware("http")
async def active_runtime_write_fence(request: Request, call_next):
    """Standby replicas are observable but cannot mutate supervision state."""
    path = request.url.path
    unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
    auth_path = path.startswith("/api/auth/")
    leadership = getattr(_state, "leadership", None)
    if (
        unsafe and path.startswith("/api/") and not auth_path
        and leadership is not None and not leadership.active
    ):
        return JSONResponse(
            {
                "detail": "当前实例为待命节点，请通过活动节点执行写操作",
                "code": "standby_instance",
            },
            status_code=409,
        )
    return await call_next(request)


@app.get("/health/live", include_in_schema=False)
async def health_live():
    """Process liveness only; readiness performs dependency checks."""
    return JSONResponse({"status": "ok"})


@app.get("/health/ready", include_in_schema=False)
async def health_ready():
    """Confirm that this process can still own and persist supervision work."""
    required = ("leadership", "pipeline", "audit", "cluster")
    if any(not hasattr(_state, name) for name in required):
        return JSONResponse(
            {"status": "unavailable", "role": "starting", "supervisionActive": False},
            status_code=503,
        )
    try:
        from store.pg import get_pool
        pool = await get_pool()
        database_ok = await pool.fetchval("SELECT 1") == 1
    except Exception:
        database_ok = False
    try:
        integrity = await _state.audit.verify_readiness()
        integrity_ok = bool(integrity.get("ok"))
    except Exception as exc:
        integrity = {"ok": False, "reason": str(exc)}
        integrity_ok = False
    leadership = _state.leadership.status()
    ready = database_ok and integrity_ok and leadership["supervisionActive"]
    return JSONResponse(
        {
            "status": "ready" if ready else "unavailable",
            "role": leadership["role"],
            "supervisionActive": leadership["supervisionActive"],
            "database": "ok" if database_ok else "unavailable",
            "auditIntegrity": "ok" if integrity_ok else "invalid",
            "auditIntegrityReason": integrity.get("reason"),
            "auditCheckMode": integrity.get("checkMode"),
            "auditLastFullVerifiedAt": integrity.get("lastFullVerifiedAt"),
            "externalAuditAnchor": bool(_state.audit.external_anchor_configured),
            "error": leadership["error"],
        },
        status_code=200 if ready else 503,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# Shared audit projection
# ═══════════════════════════════════════════════════════════════════════════════

def _mask_display(value):
    """Apply the configured display policy to HTTP projections of raw audit data."""
    config_store = getattr(_state, "config_store", None)
    if config_store is None or not config_store.masking().get("enabled", True):
        return value
    from setting.redact import redact_params
    return redact_params(value)


async def _refresh_watcher_model_clients() -> None:
    await refresh_model_clients(_state)

_audit_boundary = AuditBoundary(_state, _mask_display)
_audit_boundary.register(app, require_auth, require_admin, require_auditor)

# Compatibility callables for focused unit tests; HTTP registration is owned by
# AuditBoundary and the entrypoint contains no route behavior.
watcher_diagnostics = _audit_boundary.watcher_diagnostics
runtime_events = _audit_boundary.runtime_events
audit_export = _audit_boundary.audit_export
approval_state_history = _audit_boundary.approval_state_history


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
    watcher_stats = await _state.audit.watcher_diagnostics_summary()
    body = prometheus_text(
        audit_stats, approval_counts, dict(_state.cluster.host_status),
        _state.pipeline.timeout_counts(), watcher_stats,
    )
    return Response(body, media_type="text/plain; version=0.0.4; charset=utf-8")


_rules_boundary = RulesBoundary(_state, _log)
_rules_boundary.register(app, require_auth, require_admin)

_runtime_boundary = RuntimeBoundary(_state)
_runtime_boundary.register(app, require_auth, require_admin)
trial_run = _runtime_boundary.trial_run

_skills_boundary = SkillsBoundary(_state)
_skills_boundary.register(app, require_auth, require_admin)
skill_versions = _skills_boundary.versions
skill_scan_diff = _skills_boundary.scan_diff


# ═══════════════════════════════════════════════════════════════════════════════
# WebSocket (viewer)
# ═══════════════════════════════════════════════════════════════════════════════

@app.websocket("/ws")
async def viewer_ws(websocket: WebSocket):
    import json as _json_mod
    from aiohttp import WSMsgType

    # Browser WebSockets use the same revocable HttpOnly session as HTTP APIs.
    token = websocket.cookies.get(_auth.session_cookie_name, "")
    session = await _state.auth_store.session(token)
    if not session:
        await websocket.close(code=4001)
        return
    session_id = session["sessionId"]

    # Cookie-authenticated browser WebSockets require an exact external origin.
    # Missing Origin is rejected because this endpoint is not a non-browser API.
    origin = websocket.headers.get("origin", "")
    if not browser_origin_allowed(
        origin, websocket.headers, websocket.scope.get("scheme", "ws"),
        require_origin=True,
    ):
        await websocket.close(code=4003)
        return

    await websocket.accept()
    hub = _state.hub
    cluster = _state.cluster
    registry = _state.registry

    hub.add(websocket)
    _state.viewer_sessions.setdefault(session_id, set()).add(websocket)
    _state.viewer_identities[session_id] = {
        "userId": int(session.get("userId") or 0),
        "username": str(session.get("username") or ""),
        "role": str(session.get("role") or ""),
    }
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
            # 纯只读实时通道：watcher 裁决后广播，浏览器不再回传审批决策。
            await _asyncio.wait_for(websocket.receive_text(), timeout=remaining)
    except _asyncio.TimeoutError:
        try:
            await websocket.close(code=4001)
        except Exception as exc:
            _log.debug("viewer close failed after session expiry: %r", exc)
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


# ═══════════════════════════════════════════════════════════════════════════════
# Include the protected router
# ═══════════════════════════════════════════════════════════════════════════════

app.include_router(create_hosts_router(
    _state,
    require_auth=require_auth,
    require_admin=require_admin,
    validate_watcher_limits=validate_watcher_limits,
    logger=_log,
))
app.include_router(create_settings_router(
    _state,
    require_auth=require_auth,
    require_admin=require_admin,
    refresh_models=_refresh_watcher_model_clients,
    logger=_log,
))
app.include_router(create_providers_router(
    _state,
    require_auth=require_auth,
    require_admin=require_admin,
    logger=_log,
))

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
