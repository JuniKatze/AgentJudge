# dashboard/tests/test_http_perhost.py
"""Integration tests for per-host HTTP API endpoints (Task 12).

Uses aiohttp.test_utils.TestServer + TestClient to avoid pytest-aiohttp dependency.
pytest-asyncio in auto-mode runs all async tests.
"""
import asyncio
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient

from agentjudge.http_api import (
    handle_get_host_config,
    handle_put_host_config,
    handle_get_host_rules,
    handle_update_host,
    handle_stats,
    handle_rule_hits,
    handle_timeseries,
    handle_alerts,
    handle_approve_candidate,
)
from agentjudge.store.config import ConfigStore
from agentjudge.store.hosts import HostRegistry
from agentjudge.rules.store import RulesStore


# ── Stubs ─────────────────────────────────────────────────────────────────────

class _ClusterStub:
    host_status = {}
    def start(self, *_a): pass
    def stop(self, *_a): pass
    async def broadcast_host_status(self, *_a): pass


class _AuditStub:
    """Records calls so tests can verify host_id was forwarded."""
    def __init__(self):
        self.last_stats_host = "NOT_CALLED"
        self.last_rule_hits_host = "NOT_CALLED"
        self.last_timeseries_host = "NOT_CALLED"
        self.last_alerts_host = "NOT_CALLED"

    def stats(self, host_id=None):
        self.last_stats_host = host_id
        return {"total": 0, "allowed": 0, "denied": 0, "byDecidedBy": {}, "bySeverity": {}}

    def rule_hits(self, host_id=None):
        self.last_rule_hits_host = host_id
        return []

    def timeseries(self, hours=24, host_id=None):
        self.last_timeseries_host = host_id
        return []

    def alerts(self, limit=100, host_id=None):
        self.last_alerts_host = host_id
        return []


class _EngineStub:
    count = 0
    def load(self): pass


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_app(tmp_path, audit_stub=None, rules_store=None, engine=None):
    """Build a minimal aiohttp app with only the routes we're testing."""
    app = web.Application()
    cs = ConfigStore(tmp_path / "config.json")
    cs.load()
    reg = HostRegistry(tmp_path / "hosts.json")
    reg.load()
    app["config_store"] = cs
    app["registry"] = reg
    app["cluster"] = _ClusterStub()
    app["audit"] = audit_stub or _AuditStub()
    app["rules_store"] = rules_store or _store(tmp_path)
    app["rules_engine"] = engine or _EngineStub()

    # Register ONLY the per-host routes (avoids static dir issue)
    app.router.add_get("/hosts/{id}/config", handle_get_host_config)
    app.router.add_put("/hosts/{id}/config", handle_put_host_config)
    app.router.add_get("/hosts/{id}/rules", handle_get_host_rules)
    app.router.add_put("/hosts/{id}", handle_update_host)
    app.router.add_get("/api/stats", handle_stats)
    app.router.add_get("/api/audit/rule-hits", handle_rule_hits)
    app.router.add_get("/api/audit/timeseries", handle_timeseries)
    app.router.add_get("/api/alerts", handle_alerts)
    app.router.add_post("/api/rules/pending/{id}/approve", handle_approve_candidate)
    return app


def _store(tmp_path):
    b = tmp_path / "builtin.json"
    b.write_text("[]", encoding="utf-8")
    return RulesStore(b, tmp_path / "active.json", tmp_path / "pending.json")


async def _client(app):
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    return client


# ── Tests: GET/PUT /hosts/{id}/config ────────────────────────────────────────

async def test_get_host_config_not_found(tmp_path):
    app = _build_app(tmp_path)
    cli = await _client(app)
    try:
        r = await cli.get("/hosts/nonexistent/config")
        assert r.status == 404
    finally:
        await cli.close()


async def test_put_host_config_and_get_returns_override_and_effective(tmp_path):
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("hostA", "x:1", "")
    cli = await _client(app)
    try:
        # PUT config
        r = await cli.put(f"/hosts/{h['id']}/config",
                          json={"policy": {"maxAutoAllowSeverity": "low"}})
        assert r.status == 204

        # GET config — override and effective should both reflect the PUT
        r = await cli.get(f"/hosts/{h['id']}/config")
        assert r.status == 200
        body = await r.json()
        assert "global" in body
        assert "override" in body
        assert "effective" in body
        assert body["override"]["policy"]["maxAutoAllowSeverity"] == "low"
        assert body["effective"]["policy"]["maxAutoAllowSeverity"] == "low"
    finally:
        await cli.close()


async def test_put_host_config_not_found(tmp_path):
    app = _build_app(tmp_path)
    cli = await _client(app)
    try:
        r = await cli.put("/hosts/nope/config", json={"policy": {}})
        assert r.status == 404
    finally:
        await cli.close()


async def test_get_host_config_global_keys_present(tmp_path):
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("hostB", "y:2", "")
    cli = await _client(app)
    try:
        r = await cli.get(f"/hosts/{h['id']}/config")
        body = await r.json()
        assert "watcher" in body["global"]
        assert "policy" in body["global"]
        assert "dlp" in body["global"]
    finally:
        await cli.close()


# ── Tests: GET /hosts/{id}/rules ─────────────────────────────────────────────

async def test_get_host_rules_returns_structure(tmp_path):
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("hostC", "z:3", "")
    cli = await _client(app)
    try:
        r = await cli.get(f"/hosts/{h['id']}/rules")
        assert r.status == 200
        body = await r.json()
        assert "globalActive" in body
        assert "disabled" in body
        assert "added" in body
        assert "pending" in body
        assert isinstance(body["globalActive"], list)
        assert isinstance(body["pending"], list)
    finally:
        await cli.close()


async def test_get_host_rules_not_found(tmp_path):
    app = _build_app(tmp_path)
    cli = await _client(app)
    try:
        r = await cli.get("/hosts/nope/rules")
        assert r.status == 404
    finally:
        await cli.close()


async def test_get_host_rules_pending_filtered_by_host(tmp_path):
    store = _store(tmp_path)
    app = _build_app(tmp_path, rules_store=store)
    reg = app["registry"]
    h1 = reg.add("hostD", "d:1", "")
    h2 = reg.add("hostE", "e:1", "")
    # Enqueue a candidate for h1 and one for h2
    store.enqueue_candidate(r"evil\.sh", "bash", "format", 0.95, "static", host_id=h1["id"])
    store.enqueue_candidate(r"another\.sh", "bash", "format", 0.95, "static", host_id=h2["id"])
    cli = await _client(app)
    try:
        r = await cli.get(f"/hosts/{h1['id']}/rules")
        body = await r.json()
        # Should only show h1's pending candidate
        assert len(body["pending"]) == 1
        assert body["pending"][0]["host_id"] == h1["id"]
    finally:
        await cli.close()


# ── Tests: PUT /hosts/{id} (rename/update) ────────────────────────────────────

async def test_update_host_rename(tmp_path):
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("original", "x:1", "")
    cli = await _client(app)
    try:
        r = await cli.put(f"/hosts/{h['id']}", json={"name": "renamed"})
        assert r.status == 200
        body = await r.json()
        assert body["name"] == "renamed"
        assert body["id"] == h["id"]
    finally:
        await cli.close()


async def test_update_host_not_found(tmp_path):
    app = _build_app(tmp_path)
    cli = await _client(app)
    try:
        r = await cli.put("/hosts/nope", json={"name": "x"})
        assert r.status == 404
    finally:
        await cli.close()


async def test_update_host_multiple_fields(tmp_path):
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("multi", "a:1", "old-token")
    cli = await _client(app)
    try:
        r = await cli.put(f"/hosts/{h['id']}", json={"name": "multi-new", "address": "b:2"})
        assert r.status == 200
        body = await r.json()
        assert body["name"] == "multi-new"
        assert body["address"] == "b:2"
    finally:
        await cli.close()


# ── Tests: audit host_id forwarding ──────────────────────────────────────────

async def test_stats_forwards_host_id(tmp_path):
    audit = _AuditStub()
    app = _build_app(tmp_path, audit_stub=audit)
    cli = await _client(app)
    try:
        r = await cli.get("/api/stats?host_id=h-abc")
        assert r.status == 200
        assert audit.last_stats_host == "h-abc"
    finally:
        await cli.close()


async def test_stats_no_host_id_passes_none(tmp_path):
    audit = _AuditStub()
    app = _build_app(tmp_path, audit_stub=audit)
    cli = await _client(app)
    try:
        r = await cli.get("/api/stats")
        assert r.status == 200
        assert audit.last_stats_host is None
    finally:
        await cli.close()


async def test_rule_hits_forwards_host_id(tmp_path):
    audit = _AuditStub()
    app = _build_app(tmp_path, audit_stub=audit)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/rule-hits?host_id=h-xyz")
        assert r.status == 200
        assert audit.last_rule_hits_host == "h-xyz"
    finally:
        await cli.close()


async def test_timeseries_forwards_host_id(tmp_path):
    audit = _AuditStub()
    app = _build_app(tmp_path, audit_stub=audit)
    cli = await _client(app)
    try:
        r = await cli.get("/api/audit/timeseries?host_id=h-ts")
        assert r.status == 200
        assert audit.last_timeseries_host == "h-ts"
    finally:
        await cli.close()


async def test_alerts_forwards_host_id(tmp_path):
    audit = _AuditStub()
    app = _build_app(tmp_path, audit_stub=audit)
    cli = await _client(app)
    try:
        r = await cli.get("/api/alerts?host_id=h-al")
        assert r.status == 200
        assert audit.last_alerts_host == "h-al"
    finally:
        await cli.close()


# ── Tests: approve with target ────────────────────────────────────────────────

async def test_approve_global_target_reloads_engine(tmp_path):
    store = _store(tmp_path)
    store.enqueue_candidate(r"danger\.exe", "bash", "malware", 0.95, "static", host_id="h1")
    cid = store.list_rules()["pending"][0]["id"]

    class _TrackingEngine:
        count = 0
        load_called = False
        def load(self): self.load_called = True

    engine = _TrackingEngine()
    app = _build_app(tmp_path, rules_store=store, engine=engine)
    cli = await _client(app)
    try:
        r = await cli.post(f"/api/rules/pending/{cid}/approve",
                           json={"target": "global"})
        assert r.status == 200
        body = await r.json()
        assert body["scope"] == "global"
        assert engine.load_called, "engine.load() should be called for global target"
    finally:
        await cli.close()


async def test_approve_host_target_does_not_reload_engine(tmp_path):
    store = _store(tmp_path)
    reg_tmp = HostRegistry(tmp_path / "hosts.json")
    reg_tmp.load()
    h = reg_tmp.add("hostF", "f:1", "")

    store.enqueue_candidate(r"host_only\.sh", "bash", "hostscoped", 0.95, "static", host_id=h["id"])
    cid = store.list_rules()["pending"][0]["id"]

    class _TrackingEngine:
        count = 0
        load_called = False
        def load(self): self.load_called = True

    engine = _TrackingEngine()
    app = _build_app(tmp_path, rules_store=store, engine=engine)
    # The app's own registry must have the host
    app["registry"] = reg_tmp
    cli = await _client(app)
    try:
        r = await cli.post(f"/api/rules/pending/{cid}/approve",
                           json={"target": "host"})
        assert r.status == 200
        body = await r.json()
        assert body["scope"] == "host"
        # engine.load should NOT be called for host-scoped rules
        assert not engine.load_called, "engine.load() must NOT be called for host-scoped approve"
    finally:
        await cli.close()


async def test_approve_default_target_is_global(tmp_path):
    store = _store(tmp_path)
    store.enqueue_candidate(r"default\.bin", "bash", "test", 0.95, "static", host_id="h1")
    cid = store.list_rules()["pending"][0]["id"]

    class _TrackingEngine:
        count = 0
        load_called = False
        def load(self): self.load_called = True

    engine = _TrackingEngine()
    app = _build_app(tmp_path, rules_store=store, engine=engine)
    cli = await _client(app)
    try:
        # No body — should default to global
        r = await cli.post(f"/api/rules/pending/{cid}/approve")
        assert r.status == 200
        body = await r.json()
        assert body["scope"] == "global"
        assert engine.load_called
    finally:
        await cli.close()


async def test_approve_not_found(tmp_path):
    app = _build_app(tmp_path)
    cli = await _client(app)
    try:
        r = await cli.post("/api/rules/pending/nope/approve", json={"target": "global"})
        assert r.status == 404
    finally:
        await cli.close()


async def test_approve_blocked_returns_409(tmp_path):
    store = _store(tmp_path)
    # Use a pattern that matches NOTINJECT_SAMPLES ("grep" appears in samples)
    store.enqueue_candidate(r"grep", "bash", "broad", 0.95, "static", host_id="h1")
    cid = store.list_rules()["pending"][0]["id"]
    app = _build_app(tmp_path, rules_store=store)
    cli = await _client(app)
    try:
        r = await cli.post(f"/api/rules/pending/{cid}/approve", json={"target": "global"})
        assert r.status == 409
    finally:
        await cli.close()


# ── Tests: PUT /hosts/{id}/config section-merge ──────────────────────────────

async def test_put_host_config_section_merge_preserves_other_sections(tmp_path):
    """PUT {policy:{...}} then PUT {rules:{...}} → both sections present in override."""
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("merge-host", "m:1", "")
    cli = await _client(app)
    try:
        # First PUT: set policy section only
        r = await cli.put(f"/hosts/{h['id']}/config",
                          json={"policy": {"maxAutoAllowSeverity": "low"}})
        assert r.status == 204

        # Second PUT: set rules section only — must NOT wipe policy
        r = await cli.put(f"/hosts/{h['id']}/config",
                          json={"rules": {"disabled": ["x"]}})
        assert r.status == 204

        # GET: both sections must be present
        r = await cli.get(f"/hosts/{h['id']}/config")
        assert r.status == 200
        body = await r.json()
        override = body["override"]
        assert "policy" in override, "policy section must survive a rules-only PUT"
        assert override["policy"]["maxAutoAllowSeverity"] == "low"
        assert "rules" in override, "rules section must be present after rules PUT"
        assert override["rules"]["disabled"] == ["x"]
    finally:
        await cli.close()


async def test_put_host_config_null_value_deletes_section(tmp_path):
    """PUT {policy: null} removes the policy section, leaves rules intact."""
    app = _build_app(tmp_path)
    reg = app["registry"]
    h = reg.add("null-host", "n:1", "")
    cli = await _client(app)
    try:
        # Seed both sections
        r = await cli.put(f"/hosts/{h['id']}/config",
                          json={"policy": {"maxAutoAllowSeverity": "low"},
                                "rules": {"disabled": ["y"]}})
        assert r.status == 204

        # Delete policy section via null
        r = await cli.put(f"/hosts/{h['id']}/config", json={"policy": None})
        assert r.status == 204

        # GET: policy gone, rules still there
        r = await cli.get(f"/hosts/{h['id']}/config")
        assert r.status == 200
        body = await r.json()
        override = body["override"]
        assert "policy" not in override, "policy section must be removed by null PUT"
        assert "rules" in override, "rules section must survive the null-policy PUT"
        assert override["rules"]["disabled"] == ["y"]
    finally:
        await cli.close()
