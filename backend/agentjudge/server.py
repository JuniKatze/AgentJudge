"""AgentJudge entrypoint — FastAPI.

Thin wiring layer: constructs the components from the `agentjudge` package,
connects them, registers routes, and runs the uvicorn server.

Run from the backend directory:  uv run python -m agentjudge.server
"""

import os
import platform as _platform
import sys as _sys
from contextlib import asynccontextmanager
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

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .log import get_logger, setup_logging

_log = get_logger(__name__)

PORT = 3001
HERE = Path(__file__).parent                               # backend/agentjudge/
ROOT = HERE.parent.parent                                  # agentjudge/ (repo root)
DATA_DIR = ROOT / "data"
WEB_DIR = ROOT / "frontend"
DIST_DIR = WEB_DIR / "dist"


# ═══════════════════════════════════════════════════════════════════════════════
# App state — singleton holder for all components
# ═══════════════════════════════════════════════════════════════════════════════

class AppState:
    """Holds all runtime components. Populated in lifespan startup."""
    pass


_state = AppState()


# ═══════════════════════════════════════════════════════════════════════════════
# Auth
# ═══════════════════════════════════════════════════════════════════════════════

_PROTECTED_PREFIXES = ("/api", "/config", "/hosts")


def _resolve_auth_token() -> str:
    return (
        os.environ.get("AGENTJUDGE_DASHBOARD_TOKEN")
        or os.environ.get("SUPERVISION_DASHBOARD_TOKEN", "")
    ).strip()


def _verify_auth(request: Request) -> None:
    """Raise 401 if the request targets a protected path without a valid token."""
    token = _resolve_auth_token()
    if not token:
        return  # auth disabled — open
    path = request.url.path
    if path != "/ws" and not any(path.startswith(p) for p in _PROTECTED_PREFIXES):
        return
    import hmac as _hmac
    provided = ""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        provided = auth[7:].strip()
    if not provided:
        provided = request.query_params.get("token", "").strip()
    if not provided or not _hmac.compare_digest(provided, token):
        from fastapi import HTTPException
        raise HTTPException(status_code=401, detail="unauthorized")


# ═══════════════════════════════════════════════════════════════════════════════
# Lifespan
# ═══════════════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──
    DATA_DIR.mkdir(exist_ok=True)
    if load_dotenv is not None:
        load_dotenv(DATA_DIR / ".env")

    from .audit.store import AuditStore
    from .skill.store import SkillStore
    from .skill.revision_store import RevisionStore
    from .engine.contract_guard import ContractGuard
    from .engine.history import SessionHistory
    from .engine.honeytokens import HoneytokenRegistry
    from .engine.pipeline import ApprovalPipeline
    from .engine.policy import Policy
    from .engine.rules import RulesEngine
    from .engine.session_resolver import SessionResolver
    from .engine.watcher import Watcher
    from .rules.store import RulesStore
    from .store.config import ConfigStore
    from .store.hosts import HostRegistry
    from .transport.cluster import ClusterManager
    from .transport.hub import ViewerHub

    builtin_rules_path = HERE / "engine" / "builtin_rules.json"
    active_rules_path = DATA_DIR / "rules" / "active.json"

    config_store = ConfigStore(DATA_DIR / "config.json", DATA_DIR / ".env")
    history = SessionHistory()
    watcher = Watcher(history)
    rules = RulesEngine(builtin_rules_path, active_rules_path)
    rules_store = RulesStore(builtin_rules_path, active_rules_path, DATA_DIR / "rules" / "pending.json")
    policy = Policy()
    audit = AuditStore(DATA_DIR / "audit.db")
    skill_store = SkillStore(DATA_DIR / "skills.db")
    revision_store = RevisionStore(DATA_DIR / "revision_dismissals.json")
    registry = HostRegistry(DATA_DIR / "hosts.json")
    hub = ViewerHub()
    cluster = ClusterManager(hub)
    contract_guard = ContractGuard()
    honeytokens = HoneytokenRegistry()
    session_resolver = SessionResolver()
    pipeline = ApprovalPipeline(hub, watcher, cluster, rules, policy, audit, rules_store,
                                skill_store=skill_store, contract_guard=contract_guard,
                                history=history, honeytokens=honeytokens,
                                session_resolver=session_resolver)
    cluster.set_message_handler(pipeline.handle_message)

    # Init
    audit.init()
    skill_store.init()
    revision_store.load()
    config_store.load()
    watcher.set_concurrency(config_store.watcher()["concurrency"])
    watcher.set_timeout(config_store.watcher().get("timeout", 30))
    watcher.configure(config_store.watcher())
    policy.configure(config_store.policy())
    pipeline.configure_dlp(config_store.dlp())
    pipeline.set_drain_grace(config_store.ops().get("noViewerGraceSeconds", 20))
    registry.load()

    def _resolver(host_id):
        raw = registry.host_config(host_id)
        eff = config_store.effective_for(raw)
        rules_cfg = raw.get("rules") or {}
        return {
            "watcher": eff["watcher"], "policy": eff["policy"], "dlp": eff["dlp"],
            "rules_disabled": set(rules_cfg.get("disabled", [])),
            "rules_added": rules_cfg.get("added", []),
        }
    pipeline.set_host_resolver(_resolver)

    wcfg = config_store.watcher()
    watcher_state = f"on · {wcfg.get('model', '')}" if wcfg.get("apiKey") else "NOT configured (all calls → operator)"
    _log.info(f"ready · hosts: 0 dialing / {len(registry.all())} registered "
              f"· watcher: {watcher_state} · dlp: {'on' if config_store.dlp().get('enabled', True) else 'off'}")

    # Expose to app state
    _state.config_store = config_store
    _state.watcher = watcher
    _state.policy = policy
    _state.audit = audit
    _state.skill_store = skill_store
    _state.revision_store = revision_store
    _state.rules_engine = rules
    _state.rules_store = rules_store
    _state.registry = registry
    _state.hub = hub
    _state.cluster = cluster
    _state.pipeline = pipeline

    # Read SPA shell once
    _state.html = (DIST_DIR / "index.html").read_bytes()

    yield

    # ── Shutdown ──
    await cluster.shutdown()
    audit.close()
    skill_store.close()


# ═══════════════════════════════════════════════════════════════════════════════
# App
# ═══════════════════════════════════════════════════════════════════════════════

app = FastAPI(title="AgentJudge", version="1.0.0", lifespan=lifespan)




# ═══════════════════════════════════════════════════════════════════════════════
# Auth-injected route group
# ═══════════════════════════════════════════════════════════════════════════════

from fastapi import APIRouter, Depends

async def require_auth(request: Request):
    _verify_auth(request)

router = APIRouter(dependencies=[Depends(require_auth)])


# ═══════════════════════════════════════════════════════════════════════════════
# Hosts
# ═══════════════════════════════════════════════════════════════════════════════

def _mask_host(h: dict) -> dict:
    return {k: v for k, v in h.items() if k != "token"}


@router.get("/hosts", tags=["Hosts"])
async def get_hosts():
    result = [
        {**_mask_host(h), "status": _state.cluster.host_status.get(h["id"], "disconnected")}
        for h in _state.registry.all()
    ]
    return JSONResponse(result)


@router.post("/hosts", tags=["Hosts"], status_code=201)
async def post_hosts(request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    name = (body.get("name") or "").strip()
    address = (body.get("address") or "").strip()
    token = (body.get("token") or "").strip()
    if not name:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="name is required")
    if not address:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="address is required")
    if ":" not in address:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="address must be host:port")
    async with _state.registry.lock:
        if _state.registry.name_exists(name):
            from fastapi import HTTPException
            raise HTTPException(status_code=409, detail=f"A host named '{name}' already exists")
        host = _state.registry.add(name, address, token)
    _log.info(f"registered host: {name} ({address}) id={host['id'][:8]}")
    return JSONResponse(_mask_host(host))


@router.post("/hosts/{host_id}/connect", tags=["Hosts"])
async def connect_host(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")
    _state.cluster.start(host)
    _log.info(f"connect requested: {host['name']} id={host_id[:8]}")
    return JSONResponse({**host, "status": "connecting"})


@router.post("/hosts/{host_id}/disconnect", tags=["Hosts"])
async def disconnect_host(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")
    _state.cluster.stop(host_id)
    await _state.cluster.broadcast_host_status(host_id)
    _log.info(f"disconnect requested: {host['name']} id={host_id[:8]}")
    return JSONResponse({**host, "status": "disconnected"})


@router.delete("/hosts/{host_id}", tags=["Hosts"], status_code=204)
async def delete_host(host_id: str):
    async with _state.registry.lock:
        target = _state.registry.get(host_id)
        if not target:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Host not found")
        _state.registry.delete(host_id)
    _state.cluster.stop(host_id)
    _log.info(f"removed host: {target['name']} id={host_id[:8]}")


@router.get("/hosts/{host_id}/config", tags=["Hosts"])
async def get_host_config(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")
    raw = host.get("config") or {}
    eff = _state.config_store.effective_for(raw)
    return JSONResponse({"host": _mask_host(host), "raw": raw, "effective": eff, "defaults": _state.config_store.raw})


@router.put("/hosts/{host_id}/config", tags=["Hosts"], status_code=204)
async def put_host_config(host_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    async with _state.registry.lock:
        updated = _state.registry.set_config(host_id, body if isinstance(body, dict) else {})
    if updated is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")


@router.get("/hosts/{host_id}/rules", tags=["Hosts"])
async def get_host_rules(host_id: str):
    host = _state.registry.get(host_id)
    if not host:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")
    rules_cfg = (host.get("config") or {}).get("rules") or {}
    return JSONResponse({
        "disabled": rules_cfg.get("disabled", []),
        "added": rules_cfg.get("added", []),
        "builtin_count": len(_state.rules_engine.builtin_rule_ids),
        "active_count": _state.rules_engine.count - len(_state.rules_engine.builtin_rule_ids),
    })


@router.put("/hosts/{host_id}", tags=["Hosts"])
async def update_host(host_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    async with _state.registry.lock:
        host = _state.registry.update(host_id, body if isinstance(body, dict) else {})
    if host is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Host not found")
    return JSONResponse(host)


# ═══════════════════════════════════════════════════════════════════════════════
# Config
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/config", tags=["Config"])
async def get_config():
    return JSONResponse({
        "watcher": _state.config_store.watcher(),
        "dlp": _state.config_store.dlp(),
        "ops": _state.config_store.ops(),
    })


@router.put("/config", tags=["Config"], status_code=204)
async def put_config(request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    _state.config_store.update(body if isinstance(body, dict) else {})
    _state.config_store.save()
    _state.watcher.configure(_state.config_store.watcher())
    _state.policy.configure(_state.config_store.policy())
    _state.pipeline.configure_dlp(_state.config_store.dlp())
    _state.pipeline.set_drain_grace(_state.config_store.ops().get("noViewerGraceSeconds", 20))
    _log.info("config updated and watcher re-initialized")


@router.post("/config/test", tags=["Config"])
async def test_connection(request: Request):
    from .engine.watcher import AnthropicClient, OpenAIClient
    config_store = _state.config_store
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    w = body.get("watcher", {})
    api_key = config_store.resolve_api_key(str(w.get("apiKey", "")).strip())
    base_url = str(w.get("baseUrl", "")).strip()
    fmt = w.get("apiFormat", "openai")
    model = str(w.get("model", "deepseek-chat")).strip()
    if not api_key:
        return JSONResponse({"ok": False, "error": "API key is required"}, status_code=400)
    try:
        if fmt == "anthropic":
            if AnthropicClient is None:
                return JSONResponse({"ok": False, "error": "anthropic package not installed"}, status_code=500)
            client = AnthropicClient(api_key=api_key, base_url=base_url or None)
            import asyncio
            await asyncio.to_thread(
                lambda: client.messages.create(
                    model=model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
            )
        else:
            if OpenAIClient is None:
                return JSONResponse({"ok": False, "error": "openai package not installed"}, status_code=500)
            client = OpenAIClient(api_key=api_key, base_url=base_url)
            import asyncio
            await asyncio.to_thread(
                lambda: client.chat.completions.create(
                    model=model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
            )
        return JSONResponse({"ok": True})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:300]}, status_code=400)


@router.post("/config/models", tags=["Config"])
async def list_models(request: Request):
    from .engine.watcher import AnthropicClient, OpenAIClient
    config_store = _state.config_store
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    w = body.get("watcher", {})
    api_key = config_store.resolve_api_key(str(w.get("apiKey", "")).strip())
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
            client = OpenAIClient(api_key=api_key, base_url=base_url)
            import asyncio
            resp = await asyncio.to_thread(lambda: client.models.list())
            models = [{"id": m.id, "name": getattr(m, "name", m.id)} for m in resp.data]
            models.sort(key=lambda x: x["id"])
            return JSONResponse({"ok": True, "models": models})
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:300], "models": []}, status_code=400)


# ═══════════════════════════════════════════════════════════════════════════════
# Policy
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/api/policy", tags=["Policy"])
async def get_policy():
    return JSONResponse(_state.config_store.policy())


@router.put("/api/policy", tags=["Policy"])
async def put_policy(request: Request):
    try:
        body = await request.json()
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Invalid JSON")
    new_cfg = body if isinstance(body, dict) else {}
    _state.policy.configure(new_cfg)
    _state.config_store.set_policy(new_cfg)
    _state.config_store.save()
    _log.info(f"policy updated: {new_cfg}")
    return JSONResponse(new_cfg)


# ═══════════════════════════════════════════════════════════════════════════════
# Audit + Stats
# ═══════════════════════════════════════════════════════════════════════════════

import asyncio as _asyncio


@router.get("/api/audit/sessions", tags=["Audit"])
async def audit_sessions(limit: int = 100, hostId: str = None):
    rows = await _asyncio.to_thread(_state.audit.list_sessions, limit, hostId)
    return JSONResponse({"sessions": rows})


@router.get("/api/audit/sessions/{session_id}/trace", tags=["Audit"])
async def audit_session_trace(session_id: str):
    trace = await _asyncio.to_thread(_state.audit.trace, session_id)
    return JSONResponse(trace if trace else {})


@router.get("/api/audit/sessions/{session_id}", tags=["Audit"])
async def audit_session(session_id: str):
    detail = await _asyncio.to_thread(_state.audit.session_detail, session_id)
    if detail is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse(detail)


@router.get("/api/audit/eval", tags=["Audit"])
async def audit_eval(hostId: str = None):
    rows = await _asyncio.to_thread(_state.audit.eval_snapshots, hostId)
    return JSONResponse({"snapshots": rows})


@router.get("/api/stats", tags=["Audit"])
async def stats(hostId: str = None):
    s = await _asyncio.to_thread(_state.audit.stats, hostId)
    return JSONResponse(s)


@router.get("/api/alerts", tags=["Audit"])
async def alerts(hostId: str = None):
    rows = await _asyncio.to_thread(_state.audit.alerts, hostId)
    return JSONResponse({"alerts": rows})


@router.get("/api/audit/rule-hits", tags=["Audit"])
async def rule_hits(hostId: str = None):
    rows = await _asyncio.to_thread(_state.audit.rule_hits, hostId)
    return JSONResponse({"hits": rows})


@router.get("/api/audit/timeseries", tags=["Audit"])
async def timeseries(hostId: str = None):
    rows = await _asyncio.to_thread(_state.audit.timeseries, hostId)
    return JSONResponse({"buckets": rows})


@router.get("/api/audit/verify", tags=["Audit"])
async def audit_verify():
    result = await _asyncio.to_thread(_state.audit.verify)
    return JSONResponse(result)


@router.get("/api/audit/blocks", tags=["Audit"])
async def audit_blocks(limit: int = 50, hostId: str = None):
    rows = await _asyncio.to_thread(_state.audit.blocks, limit, hostId)
    return JSONResponse({"blocks": rows})


# ═══════════════════════════════════════════════════════════════════════════════
# Rules
# ═══════════════════════════════════════════════════════════════════════════════

@router.get("/api/rules", tags=["Rules"])
async def get_rules():
    return JSONResponse(_state.rules_store.bundle(_state.rules_engine))


@router.post("/api/rules/pending/{candidate_id}/approve", tags=["Rules"])
async def approve_candidate(candidate_id: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    scope = body.get("scope", "global") if isinstance(body, dict) else "global"
    result = await _asyncio.to_thread(_state.rules_store.approve, candidate_id, scope)
    if result is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Candidate not found")
    if isinstance(result, dict) and result.get("blocked"):
        from fastapi import HTTPException
        raise HTTPException(status_code=409, detail=result)
    rule = result if isinstance(result, dict) else {"id": candidate_id, "reason": result}
    if scope == "host" and result.get("host_id"):
        from fastapi import HTTPException
        raise HTTPException(status_code=501, detail="host-scoped rule activation not yet wired to cluster")
    engine = _state.rules_engine
    await _asyncio.to_thread(engine.load)
    _log.info(f"rules reloaded after approve ({engine.count} active+builtin)")
    return JSONResponse(rule)


@router.post("/api/rules/pending/{candidate_id}/reject", tags=["Rules"], status_code=204)
async def reject_candidate(candidate_id: str):
    ok = await _asyncio.to_thread(_state.rules_store.reject, candidate_id)
    if not ok:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Candidate not found")


# ═══════════════════════════════════════════════════════════════════════════════
# Skills
# ═══════════════════════════════════════════════════════════════════════════════

@router.post("/api/skills/scan", tags=["Skills"])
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
    from .skill.model import load_skill
    from .skill.scanner import SkillScanner
    from .skill.contract import extract_contract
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
    await _asyncio.to_thread(_state.skill_store.upsert, contract, findings, risk)
    return JSONResponse({"contract": contract.to_dict(), "findings": findings, "risk": risk})


@router.get("/api/skills", tags=["Skills"])
async def skill_list():
    items = await _asyncio.to_thread(_state.skill_store.list)
    return JSONResponse({"skills": items})


@router.get("/api/skills/revisions", tags=["Skills"])
async def skill_revisions(hostId: str = None):
    from .skill.reback import compute_revisions
    audit = _state.audit
    store = _state.skill_store
    rev = _state.revision_store
    recs = await _asyncio.to_thread(store.list)
    rows = []
    for s in recs:
        cand = compute_revisions(s["name"], store, audit, rev, hostId)
        if cand:
            rows.append(cand)
    return JSONResponse({"revisions": rows})


@router.post("/api/skills/revisions/{skill}/approve", tags=["Skills"], status_code=204)
async def approve_revision(skill: str, hostId: str = None):
    from .skill.reback import apply_revision
    rec, cand = await _pending_revision(skill, hostId)
    if rec is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill not found")
    if cand is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="No pending revision")
    await _asyncio.to_thread(apply_revision, cand, _state.skill_store, _state.revision_store)


@router.post("/api/skills/revisions/{skill}/reject", tags=["Skills"], status_code=204)
async def reject_revision(skill: str, hostId: str = None):
    rec, cand = await _pending_revision(skill, hostId)
    if rec is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill not found")
    if cand is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="No pending revision")
    _state.revision_store.dismiss(skill, cand.get("toBand", ""))


@router.get("/api/skills/{name}", tags=["Skills"])
async def skill_get(name: str):
    from urllib.parse import unquote
    rec = await _asyncio.to_thread(_state.skill_store.get, unquote(name))
    if rec is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Skill not found")
    return JSONResponse(rec)


async def _pending_revision(skill: str, hostId: str = None):
    from .skill.reback import compute_revisions
    audit = _state.audit
    store = _state.skill_store
    rev = _state.revision_store
    rec = await _asyncio.to_thread(store.get, skill)
    if rec is None:
        return None, None
    cand = compute_revisions(skill, store, audit, rev, hostId)
    return rec, cand


# ═══════════════════════════════════════════════════════════════════════════════
# WebSocket (viewer)
# ═══════════════════════════════════════════════════════════════════════════════

@app.websocket("/ws")
async def viewer_ws(websocket: WebSocket):
    import json as _json_mod
    from aiohttp import WSMsgType

    # Auth check
    token = _resolve_auth_token()
    if token:
        provided = websocket.query_params.get("token", "").strip()
        import hmac as _hmac
        if not provided or not _hmac.compare_digest(provided, token):
            await websocket.close(code=4001)
            return

    # Origin check
    origin = websocket.headers.get("origin", "")
    host = websocket.headers.get("host", "")
    from urllib.parse import urlparse
    oh = urlparse(origin).hostname if origin else ""
    if oh and oh not in ("localhost", "127.0.0.1", "::1", host):
        await websocket.close(code=4003)
        return

    await websocket.accept()
    hub = _state.hub
    cluster = _state.cluster
    pipeline = _state.pipeline
    registry = _state.registry

    hub.add(websocket)
    pipeline.note_viewer_connected()
    _log.info(f"viewer connected ({hub.count})")

    for h in registry.read_disk():
        import json
        await websocket.send_text(json.dumps({
            "type": "host_status",
            "hostId": h["id"],
            "status": cluster.host_status.get(h["id"], "disconnected"),
        }))

    snap = hub.snapshot()
    if snap:
        import json
        await websocket.send_text(json.dumps({"type": "snapshot", "events": snap}))

    try:
        while True:
            data = await websocket.receive_text()
            try:
                msg = json.loads(data)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "approval_decision" and msg.get("toolCallId") and msg.get("hostId"):
                host_id = msg["hostId"]
                tool_call_id = msg["toolCallId"]
                decision = msg.get("decision", "?")
                _log.info(f"approval_decision: {decision} {tool_call_id[:8]} → host {host_id[:8]}")
                await pipeline.resolve_operator_decision(host_id, tool_call_id, decision)
    except WebSocketDisconnect:
        pass

    hub.discard(websocket)
    _log.info(f"viewer disconnected ({hub.count})")
    if hub.count == 0 and pipeline.has_pending:
        pipeline.schedule_drain_on_no_viewers()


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
    """Serve SPA shell for unmatched client-side routes."""
    if request.url.path.startswith(("/api/", "/hosts", "/config", "/ws")):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    return HTMLResponse(content=_state.html)


# ═══════════════════════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    setup_logging()
    import uvicorn
    uvicorn.run(app, host="localhost", port=PORT, log_level="info")


if __name__ == "__main__":
    main()
