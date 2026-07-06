"""Pointer Dashboard entrypoint.

Thin wiring layer: constructs the components from the `app` package, connects
them, registers routes, and runs the aiohttp server. All behaviour lives in the
modules under `app/` (see app/__init__.py for the map).

Run from this directory:  uv run python server.py
"""

import os
import platform as _platform
import sys as _sys
from pathlib import Path

# WMI startup guard — Python 3.12's platform.system()/win32_ver() query WMI to get
# the Windows version, and aiohttp calls platform.system() at IMPORT time. If the
# WMI service is wedged (it can be), that import hangs and the dashboard never
# starts. Short-circuit the WMI path so startup is always robust.
if _sys.platform == "win32":
    _platform.system = lambda: "Windows"
    _platform.win32_ver = lambda *a, **k: ("", "", "", "")

from aiohttp import web

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv optional; OS env vars still work without it
    load_dotenv = None

from app.audit.store import AuditStore
from app.skill.store import SkillStore
from app.skill.revision_store import RevisionStore
from app.engine.contract_guard import ContractGuard
from app.engine.history import SessionHistory
from app.engine.honeytokens import HoneytokenRegistry
from app.engine.pipeline import ApprovalPipeline
from app.engine.policy import Policy
from app.engine.rules import RulesEngine
from app.engine.session_resolver import SessionResolver
from app.engine.watcher import Watcher
from app.http_api import auth_middleware, register_routes
from app.rules.store import RulesStore
from app.store.config import ConfigStore
from app.store.hosts import HostRegistry
from app.transport.cluster import ClusterManager
from app.transport.hub import ViewerHub

PORT = 3001
HERE = Path(__file__).parent
DATA_DIR = HERE / "data"
WEB_DIR = HERE / "web"
DIST_DIR = WEB_DIR / "dist"


def build_app() -> web.Application:
    # ── Ensure runtime data dir + load .env so config + secrets resolve ──
    DATA_DIR.mkdir(exist_ok=True)
    if load_dotenv is not None:
        load_dotenv(DATA_DIR / ".env")

    # ── Construct components (runtime state lives under data/) ──
    builtin_rules_path = HERE / "app" / "engine" / "builtin_rules.json"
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

    # ── Wire transport → logic ──
    cluster.set_message_handler(pipeline.handle_message)

    # ── Expose components to HTTP handlers ──
    app = web.Application(middlewares=[auth_middleware])
    app["auth_token"] = os.environ.get("SUPERVISION_DASHBOARD_TOKEN", "").strip()
    app["config_store"] = config_store
    app["watcher"] = watcher
    app["policy"] = policy
    app["audit"] = audit
    app["skill_store"] = skill_store
    app["revision_store"] = revision_store
    app["rules_engine"] = rules
    app["rules_store"] = rules_store
    app["registry"] = registry
    app["hub"] = hub
    app["cluster"] = cluster
    app["pipeline"] = pipeline
    app["HTML"] = (DIST_DIR / "index.html").read_bytes()

    register_routes(app, DIST_DIR)

    async def on_startup(_app: web.Application) -> None:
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
        enabled = []          # on-demand: no host is dialed at startup
        wcfg = config_store.watcher()
        watcher_state = f"on · {wcfg.get('model', '')}" if wcfg.get("apiKey") else "NOT configured (all calls → operator)"
        print(f"[dashboard] ready · hosts: {len(enabled)} dialing / {len(registry.all())} registered "
              f"· watcher: {watcher_state} · dlp: {'on' if config_store.dlp().get('enabled', True) else 'off'}")

    async def on_cleanup(_app: web.Application) -> None:
        await cluster.shutdown()
        audit.close()
        skill_store.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main() -> None:
    from app.log import setup_logging
    setup_logging()
    app = build_app()
    print(f"[dashboard] http://localhost:{PORT}")
    web.run_app(app, host="localhost", port=PORT, print=lambda _: None)


if __name__ == "__main__":
    main()
