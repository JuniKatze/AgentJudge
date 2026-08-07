"""D1 补齐：FastAPI app 级 HTTP 集成测试（401/403、会话 Cookie、路由接线）。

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
async def client():
    """启动完整 FastAPI app lifespan(连 PG、migrate、初始化 store)。"""
    assert "_test" in (os.environ.get("AGENTJUDGE_DB_DSN", "").rsplit("/", 1)[-1]), \
        "HTTP 集成测试必须指向 _test 数据库"
    async with server.app.router.lifespan_context(server.app):
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver",
        ) as test_client:
            yield test_client


async def _seed_user(suffix: str) -> tuple[str, str]:
    """用唯一用户名创建安全审计员账户(避开 conftest TRUNCATE 与 initialize 语义)。"""
    store = server._state.auth_store
    username, password = f"http-user-{suffix}", "http-pass-0123456789"
    await store.create_user(username, password, "auditor")
    return username, password


async def test_auth_status_is_public(client):
    resp = await client.get("/api/auth/status")
    assert resp.status_code == 200


async def test_unauthenticated_admin_api_is_rejected(client):
    """未带会话 Cookie 访问受保护管理 API → 401(require_auth 依赖链生效)。"""
    assert (await client.get("/hosts")).status_code == 401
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


async def test_signed_decision_rejects_invalid_token(client, monkeypatch):
    """签名端点走完整路由接线:无效令牌 → 403(而不是 500/404)。"""
    monkeypatch.setenv("AGENTJUDGE_SIGNING_SECRET", "test-secret-0123456789abcdef")
    resp = await client.post("/api/approvals/signed-decision", json={
        "host_id": "host-x", "tool_call_id": "call-x",
        "action": "allow", "token": "invalid.token", "reason": "x",
    })
    assert resp.status_code == 403


async def test_signed_decision_requires_action_and_reason(client):
    resp = await client.post("/api/approvals/signed-decision", json={
        "host_id": "host-x", "tool_call_id": "call-x",
        "action": "allow", "token": "x", "reason": "",
    })
    assert resp.status_code == 400


async def test_hosts_requires_auth_even_with_invalid_session(client):
    resp = await client.get(
        "/hosts", headers={"Cookie": "agentjudge_session=bogus-token"},
    )
    assert resp.status_code == 401


async def test_metrics_disabled_without_token(client):
    """未配置 AGENTJUDGE_METRICS_TOKEN 时 /metrics 应 404(隐藏存在)。"""
    assert (await client.get("/metrics")).status_code == 404
