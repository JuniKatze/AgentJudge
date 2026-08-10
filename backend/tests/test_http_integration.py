"""FastAPI app 级 HTTP 集成测试（401/403、会话 Cookie、路由接线）。

此前所有测试都直接调用 handler 并 monkeypatch ``server._state``,从未经过
FastAPI app。这里通过 ASGI 传输 + 手动 lifespan 跑完整路由,
验证真实 HTTP 面的认证边界与签名审批端点。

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
        "error": None,
    }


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
