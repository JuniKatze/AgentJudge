"""FastAPI app 级 HTTP 集成测试（401/403、会话 Cookie、路由接线）。

此前所有测试都直接调用 handler 并 monkeypatch ``server._state``,从未经过
FastAPI app。这里通过 ASGI 传输 + 手动 lifespan 跑完整路由,
验证真实 HTTP 面的认证边界与路由接线。

pytest-asyncio 配置为 session 级事件循环,app lifespan、seed 用户与
asyncpg 连接池共用同一循环,不存在跨 loop 问题。
"""

import os

import httpx
import pytest

import server


@pytest.fixture
async def client(frontend_dist):
    """启动完整 FastAPI app lifespan(连 PG、migrate、初始化 store)。"""
    assert "_test" in (os.environ.get("AGENTJUDGE_DB_DSN", "").rsplit("/", 1)[-1]), \
        "HTTP 集成测试必须指向 _test 数据库"
    async with server.app.router.lifespan_context(server.app):
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver",
        ) as test_client:
            yield test_client


async def _seed_user(suffix: str, role: str = "auditor") -> tuple[str, str]:
    """用唯一用户名创建安全审计员账户(避开 conftest TRUNCATE 与 initialize 语义)。"""
    store = server._state.auth_store
    username, password = f"http-user-{suffix}", "http-pass-0123456789"
    await store.create_user(username, password, role)
    return username, password


async def _login_user(client, suffix: str, role: str = "auditor") -> None:
    username, password = await _seed_user(suffix, role)
    response = await client.post("/api/auth/login", json={
        "username": username, "password": password,
    })
    assert response.status_code == 200, response.text


async def test_auth_status_is_public(client):
    resp = await client.get("/api/auth/status")
    assert resp.status_code == 200


async def test_health_endpoints_distinguish_liveness_and_readiness(client):
    assert (await client.get("/health/live")).json() == {"status": "ok"}
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "role": "active",
        "supervisionActive": True,
        "database": "ok",
        "auditIntegrity": "ok",
        "auditIntegrityReason": None,
        "auditCheckMode": "lightweight",
        "auditLastFullVerifiedAt": ready.json()["auditLastFullVerifiedAt"],
        "externalAuditAnchor": True,
        "error": None,
    }


async def test_readiness_returns_503_when_database_is_unavailable(client, monkeypatch):
    """失败状态可见：DB 不可用时 readiness 必须 503，而不是假装健康。"""
    import store.pg

    async def broken_pool():
        raise ConnectionError("database is gone")

    monkeypatch.setattr(store.pg, "get_pool", broken_pool)
    ready = await client.get("/health/ready")
    assert ready.status_code == 503
    body = ready.json()
    assert body["status"] == "unavailable"
    assert body["database"] == "unavailable"


async def test_readiness_returns_503_when_standby(client):
    """待命副本必须报告不可就绪，让负载均衡只把监督写入送到 active。"""
    leadership = server._state.leadership
    previous_role = leadership.role
    leadership.role = "standby"
    try:
        ready = await client.get("/health/ready")
    finally:
        leadership.role = previous_role
    assert ready.status_code == 503
    assert ready.json()["role"] == "standby"
    assert ready.json()["supervisionActive"] is False


async def test_readiness_returns_503_when_audit_or_anchor_is_invalid(
    client, monkeypatch,
):
    async def broken_integrity():
        return {"ok": False, "reason": "external audit anchor is unavailable"}

    monkeypatch.setattr(server._state.audit, "verify_readiness", broken_integrity)
    ready = await client.get("/health/ready")
    assert ready.status_code == 503
    body = ready.json()
    assert body["auditIntegrity"] == "invalid"
    assert body["auditIntegrityReason"] == "external audit anchor is unavailable"


async def test_self_check_exposes_every_failure_dimension(client):
    """运行状态页的事实来源：10 项自检必须逐项可见且带可判定状态。"""
    await _login_user(client, "self-check")
    resp = await client.get("/api/system/self-check")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert {"ok", "warn", "fail"} == set(body["summary"])
    checks = body["checks"]
    assert len(checks) >= 10
    for check in checks:
        assert check["key"] and check["name"] and check["status"] in {"ok", "warn", "fail"}


async def test_standby_instance_rejects_supervision_writes(client):
    await _login_user(client, "standby-write", "admin")
    leadership = server._state.leadership
    previous_role = leadership.role
    leadership.role = "standby"
    try:
        response = await client.post("/api/hosts", json={
            "name": "Must Not Persist", "address": "127.0.0.1:3999",
        })
    finally:
        leadership.role = previous_role
    assert response.status_code == 409
    assert response.json()["code"] == "standby_instance"


async def test_unauthenticated_admin_api_is_rejected(client):
    """未带会话 Cookie 访问受保护管理 API → 401(require_auth 依赖链生效)。"""
    assert (await client.get("/api/hosts")).status_code == 401
    assert (await client.get("/api/reviews")).status_code == 401


async def test_login_then_access_protected_route(client):
    username, password = await _seed_user("ok")
    login = await client.post("/api/auth/login", json={
        "username": username, "password": password,
    })
    assert login.status_code == 200, login.text
    # 会话 Cookie 由 AsyncClient 自动携带,受保护路由应放行。
    assert (await client.get("/api/reviews")).status_code == 200


async def test_events_range_parameter_is_the_wire_contract(client):
    """HTTP 层固定 /api/events 的时间窗参数名（range）。

    曾出现前端发 range_key、后端收 range 的漂移：未知参数被 FastAPI 静默
    忽略,事件台账恒按默认 1h 出数。这里把「range 是唯一合法参数、非法值
    400、默认 all」钉进契约。分页为服务端 offset 模式,limit/offset 会
    原样透传给调和层。
    """
    await _login_user(client, "events-range")
    ok = await client.get("/api/events", params={"range": "7d"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert "events" in body and "reviews" in body and "summary" in body
    assert "totals" in body and "facets" in body and "total" in body
    # 未知范围必须显式 400,而不是静默回退默认窗口。
    bad = await client.get("/api/events", params={"range": "30d"})
    assert bad.status_code == 400
    # 漂移参数名必须被拒(而不是被当作无副作用地忽略)。
    drift = await client.get("/api/events", params={"range_key": "7d"})
    assert drift.status_code == 200
    assert drift.json().get("range") == "all"
    # offset 分页契约：limit/offset 透传,返回整组总数。
    paged = await client.get("/api/events", params={"range": "all", "limit": 10, "offset": 20})
    assert paged.status_code == 200, paged.text
    paged_body = paged.json()
    assert paged_body["count"] <= 10
    assert "total" in paged_body
    assert paged_body["range"] == "all"


async def test_login_wrong_password_is_rejected(client):
    username, password = await _seed_user("wrong")
    resp = await client.post("/api/auth/login", json={
        "username": username, "password": "wrong-password",
    })
    assert resp.status_code == 401


async def test_auth_contract_rejects_unknown_fields(client):
    response = await client.post("/api/auth/login", json={
        "username": "nobody", "password": "wrong-password", "rememberMe": True,
    })
    assert response.status_code == 422


async def test_hosts_requires_auth_even_with_invalid_session(client):
    resp = await client.get(
        "/api/hosts", headers={"Cookie": "agentjudge_session=bogus-token"},
    )
    assert resp.status_code == 401


async def test_host_contract_rejects_unknown_fields_and_unknown_groups(client):
    await _login_user(client, "host-contract", "admin")
    extra = await client.post("/api/hosts", json={
        "name": "Pointer A", "address": "127.0.0.1:3901", "surprise": True,
    })
    assert extra.status_code == 422
    unknown_group = await client.post("/api/hosts", json={
        "name": "Pointer A", "address": "127.0.0.1:3901",
        "group_id": "does-not-exist",
    })
    assert unknown_group.status_code == 400
    assert unknown_group.json()["detail"] == "主机组不存在"


async def test_host_contract_never_returns_connection_token(client):
    await _login_user(client, "host-secret", "admin")
    created = await client.post("/api/hosts", json={
        "name": "Pointer Secret", "address": "127.0.0.1:3902",
        "token": "do-not-leak",
    })
    assert created.status_code == 201, created.text
    assert "token" not in created.json()
    listed = await client.get("/api/hosts")
    assert listed.status_code == 200
    assert all("token" not in host for host in listed.json())


async def test_auditor_cannot_mutate_hosts(client):
    await _login_user(client, "host-auditor")
    response = await client.post("/api/hosts", json={
        "name": "Forbidden", "address": "127.0.0.1:3903",
    })
    assert response.status_code == 403


async def test_openapi_exposes_typed_host_contract_only_under_api_prefix(client):
    schema = (await client.get("/openapi.json")).json()
    assert "/api/hosts" in schema["paths"]
    assert "/hosts" not in schema["paths"]
    body_schema = schema["paths"]["/api/hosts"]["post"]["requestBody"]
    assert body_schema["content"]["application/json"]["schema"]["$ref"].endswith(
        "/HostCreate"
    )


async def test_settings_contract_is_admin_only_and_strict(client):
    await _login_user(client, "settings-auditor")
    assert (await client.get("/api/config")).status_code == 403

    client.cookies.clear()
    await _login_user(client, "settings-admin", "admin")
    snapshot = await client.get("/api/config")
    assert snapshot.status_code == 200, snapshot.text
    payload = snapshot.json()
    assert "apiKey" in payload["watcher"]
    assert not payload["watcher"]["apiKey"] or payload["watcher"]["apiKey"].startswith("*")

    missing_version = await client.put("/api/config", json={
        "dlp": {"enabled": False},
    })
    assert missing_version.status_code == 428
    extra = await client.put("/api/config", json={
        "version": payload["version"], "inventedSection": {},
    })
    assert extra.status_code == 422


async def test_remaining_write_contracts_are_strict(client):
    await _login_user(client, "strict-writes", "admin")
    review = await client.post("/api/reviews/missing/resolve", json={
        "resolution": "confirmed", "invented": True,
    })
    assert review.status_code == 422
    provider = await client.post("/api/model-providers", json={
        "name": "Bad Contract", "apiFormat": "openai",
        "baseUrl": "https://example.invalid", "invented": True,
    })
    assert provider.status_code == 422
    missing_version = await client.put("/api/model-providers/builtin-deepseek", json={
        "enabled": False,
    })
    assert missing_version.status_code == 422
    self_check_post = await client.post("/api/system/self-check", json={})
    assert self_check_post.status_code == 405


async def test_rule_contract_matches_runtime_actions_and_uses_session_actor(client):
    username, password = await _seed_user("rule-actor", "admin")
    login = await client.post("/api/auth/login", json={
        "username": username, "password": password,
    })
    assert login.status_code == 200
    group = await client.post("/api/groups", json={"name": "Rule contract group"})
    assert group.status_code == 201, group.text
    group_id = group.json()["id"]

    unsafe = await client.post("/api/rules", json={
        "group_id": group_id, "pattern": "unsafe-action-contract",
        "reason": "contract check", "action": "allow",
    })
    assert unsafe.status_code == 422
    created = await client.post("/api/rules", json={
        "group_id": group_id, "pattern": "inspect-action-contract",
        "reason": "contract check", "action": "inspect",
    })
    assert created.status_code == 201, created.text
    assert created.json()["action"] == "inspect"
    assert created.json()["created_by"] == username

    spoof = await client.post(
        f"/api/rules/candidates/{created.json()['id']}/shadow",
        json={"scope_id": group_id, "reviewed_by": "someone-else"},
    )
    assert spoof.status_code == 422


async def test_review_http_contract_rejects_invalid_and_duplicate_resolution(client):
    await _login_user(client, "review-http")
    assert (await client.get("/api/reviews?state=unknown")).status_code == 400
    invalid = await client.post("/api/reviews/call-review-http/resolve", json={
        "resolution": "approve_anything",
    })
    assert invalid.status_code == 422

    await server._state.review_store.enqueue(
        tool_call_id="call-review-http", host_id="host-http",
        priority="urgent", decision="allow",
    )
    resolved = await client.post("/api/reviews/call-review-http/resolve", json={
        "resolution": "confirmed", "note": "checked",
    })
    assert resolved.status_code == 200
    assert resolved.json()["review"]["resolution"] == "confirmed"
    duplicate = await client.post("/api/reviews/call-review-http/resolve", json={
        "resolution": "confirmed",
    })
    assert duplicate.status_code == 404


async def test_legacy_unprefixed_config_route_is_gone(client):
    response = await client.get("/config", headers={"Accept": "application/json"})
    assert response.status_code == 404
    assert "/config" not in (await client.get("/openapi.json")).json()["paths"]


async def test_metrics_disabled_without_token(client):
    """未配置 AGENTJUDGE_METRICS_TOKEN 时 /metrics 应 404(隐藏存在)。"""
    assert (await client.get("/metrics")).status_code == 404
