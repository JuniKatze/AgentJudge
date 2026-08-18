# backend/tests/test_model_providers.py
"""模型服务（provider）注册表测试：CRUD、凭据存取、模型拉取/连通性、
Watcher provider_id 关联、运行时解析与 HTTP 鉴权边界。"""

import json
import os

import httpx
import pytest

import server
from api.providers import delete_provider, fetch_models, provider_model_call
from api.settings import SettingsUpdate, apply_settings, settings_snapshot
from setting.credentials import CredentialStore
from setting.model_providers import (
    PLACEHOLDER_KEY,
    ModelProviderStore,
    build_model_client_mapping,
    credential_name,
    resolve_watcher_runtime,
)
from setting.service import ConfigStore


def test_model_client_mapping_does_not_overwrite_duplicate_model_ids():
    mapping = build_model_client_mapping([
        {"id": "p1", "enabled": True, "models": [{"id": "shared"}], "api_key": "k1"},
        {"id": "p2", "enabled": True, "models": [{"id": "shared"}, {"id": "unique"}], "api_key": "k2"},
    ])
    assert mapping["p1::shared"]["api_key"] == "k1"
    assert mapping["p2::shared"]["api_key"] == "k2"
    assert mapping["shared"]["ambiguous"] is True
    assert mapping["unique"]["provider_id"] == "p2"


@pytest.fixture
async def credentials() -> CredentialStore:
    store = CredentialStore()
    await store.init()
    return store


@pytest.fixture
async def providers(credentials) -> ModelProviderStore:
    return ModelProviderStore(credentials)


class _FakeRequest:
    def __init__(self, body: dict):
        self._body = body
        self.state = type("S", (), {"admin": {"username": "test-admin"}})()

    async def json(self):
        return self._body


class _FakeModels:
    def __init__(self):
        self.data = [
            type("M", (), {"id": "model-a", "name": "Model A"})(),
            type("M", (), {"id": "model-b", "name": "Model B"})(),
        ]

    def list(self):
        return self


class _FakeOpenAIClient:
    instances = []

    def __init__(self, api_key=None, base_url=None, timeout=None, max_retries=0):
        type(self).instances.append({"api_key": api_key, "base_url": base_url})
        self.models = _FakeModels()


class _FakeAnthropicClient(_FakeOpenAIClient):
    pass


class _FailingClient:
    def __init__(self, **kwargs):
        class _M:
            def list(self):
                raise RuntimeError("boom")
        self.models = _M()


class _FakeWatcher:
    def __init__(self):
        self.configured = []
        self.model_clients = None

    def configure(self, cfg):
        self.configured.append(cfg)

    def set_model_clients(self, mapping):
        self.model_clients = mapping

    def set_concurrency(self, value):
        pass

    def set_timeout(self, value):
        pass


class _FakePolicy:
    def configure(self, cfg):
        pass


class _FakePipeline:
    def configure_dlp(self, cfg):
        pass

    def set_session_allow(self, value):
        pass


async def _mount(monkeypatch, providers, credentials) -> ConfigStore:
    config_store = ConfigStore()
    await config_store.init()
    monkeypatch.setattr(server._state, "model_providers", providers, raising=False)
    monkeypatch.setattr(server._state, "credential_store", credentials, raising=False)
    monkeypatch.setattr(server._state, "config_store", config_store, raising=False)
    monkeypatch.setattr(server._state, "watcher", _FakeWatcher(), raising=False)
    monkeypatch.setattr(server._state, "policy", _FakePolicy(), raising=False)
    monkeypatch.setattr(server._state, "pipeline", _FakePipeline(), raising=False)
    return config_store


# ── Store CRUD 与凭据 ───────────────────────────────────────────────────────

async def test_provider_crud_and_credential(providers, credentials):
    created = await providers.create(
        name="DeepSeek", api_format="openai",
        base_url="https://api.deepseek.com", api_key="sk-deepseek-1234",
        actor="admin",
    )
    assert created["name"] == "DeepSeek"
    assert created["credential_configured"] is True
    assert created["models"] == []

    # 密钥进入凭据库(信封加密),明文可解密、last_four 正确。
    assert await credentials.get(credential_name(created["id"])) == "sk-deepseek-1234"
    meta = await credentials.metadata(credential_name(created["id"]))
    assert meta["configured"] is True and meta["lastFour"] == "1234"

    listed = await providers.list()
    assert len(listed) == 1 and listed[0]["id"] == created["id"]

    # update: 改名 + 轮换密钥 + 停用
    updated = await providers.update(
        created["id"], name="DeepSeek CN", api_key="sk-new-5678", enabled=False,
        actor="admin",
    )
    assert updated["name"] == "DeepSeek CN"
    assert updated["enabled"] is False
    assert updated["version"] == created["version"] + 1
    assert await providers.resolve_key(created["id"]) == "sk-new-5678"

    # 掩码密钥不触发更新
    await providers.update(created["id"], api_key="****", actor="admin")
    assert await providers.resolve_key(created["id"]) == "sk-new-5678"

    # delete: 行删除 + 凭据 revoke
    assert await providers.delete(created["id"], actor="admin") is True
    assert await providers.get(created["id"]) is None
    assert await providers.resolve_key(created["id"]) == ""
    meta = await credentials.metadata(credential_name(created["id"]))
    assert meta["configured"] is False


async def test_provider_validation(providers):
    with pytest.raises(ValueError):
        await providers.create(name="", api_format="openai", base_url="https://x")
    with pytest.raises(ValueError):
        await providers.create(name="x", api_format="bad", base_url="https://x")
    with pytest.raises(ValueError):
        await providers.create(name="x", api_format="openai", base_url="ftp://x")
    with pytest.raises(ValueError):
        await providers.create(name="x", api_format="openai", base_url="")

    await providers.create(name="dup", api_format="openai", base_url="https://x")
    with pytest.raises(ValueError, match="已存在"):
        await providers.create(name="dup", api_format="openai", base_url="https://y")

    other = await providers.create(name="other", api_format="openai", base_url="https://z")
    with pytest.raises(ValueError, match="已存在"):
        await providers.update(other["id"], name="dup")


async def test_provider_rejects_non_ascii_api_key(providers, credentials):
    # 非 ASCII 密钥（如粘贴了带 ✓ 的文本/路径）必须在保存阶段被拒绝,
    # 否则调用时 httpx 对 Authorization 头做 ascii 编码会抛 UnicodeEncodeError。
    with pytest.raises(ValueError, match="ASCII"):
        await providers.create(
            name="bad-key", api_format="openai", base_url="https://x",
            api_key="sk-valid-prefix\u2713" + "y" * 420,
        )
    # 表与凭据库都不应有残留。
    assert await providers.get("bad-key") is None
    assert await credentials.get(credential_name("bad-key")) == ""

    provider = await providers.create(
        name="ok", api_format="openai", base_url="https://x", api_key="sk-ok",
    )
    with pytest.raises(ValueError, match="ASCII"):
        await providers.update(provider["id"], api_key="sk-\u2713-invalid")
    # 密钥保持原值未被污染。
    assert await providers.resolve_key(provider["id"]) == "sk-ok"


async def test_set_models_cache(providers):
    provider = await providers.create(
        name="m", api_format="openai", base_url="https://x",
    )
    await providers.set_models(
        provider["id"], [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
    )
    got = await providers.get(provider["id"])
    assert [m["id"] for m in got["models"]] == ["a", "b"]
    assert got["models_fetched_at"]


async def test_ensure_default_provider(providers):
    # 空表 → 写入内置 DeepSeek 预设供应商（不含密钥）。
    await providers.ensure_default()
    builtin = await providers.get("builtin-deepseek")
    assert builtin is not None
    assert builtin["name"] == "DeepSeek"
    assert builtin["api_format"] == "openai"
    assert builtin["base_url"] == "https://api.deepseek.com"
    assert builtin["credential_configured"] is False

    # 幂等：重复调用不重复、不报错。
    await providers.ensure_default()
    assert len([p for p in await providers.list() if p["id"] == "builtin-deepseek"]) == 1

    # 预设名称/地址随代码更新（UPSERT 同步）。
    await providers.ensure_default()
    assert (await providers.get("builtin-deepseek"))["name"] == "DeepSeek"

    # 已有其他 provider 时同样安全。
    await providers.create(name="custom", api_format="openai", base_url="https://x")
    await providers.ensure_default()
    listed = await providers.list()
    assert len([p for p in listed if p["id"] == "builtin-deepseek"]) == 1
    assert any(p["name"] == "custom" for p in listed)


# ── resolve_watcher_runtime ─────────────────────────────────────────────────

async def test_resolve_watcher_runtime_manual_mode(providers, credentials):
    w = {"enabled": True, "baseUrl": "https://manual", "apiKey": "manual-key",
         "model": "m"}
    out = await resolve_watcher_runtime(w, providers, credentials)
    assert out == w


async def test_resolve_watcher_runtime_applies_provider(providers, credentials):
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk-1",
    )
    out = await resolve_watcher_runtime(
        {"provider_id": provider["id"], "model": "deepseek-chat"},
        providers, credentials,
    )
    assert out["provider_id"] == provider["id"]
    assert out["provider_name"] == "ds"
    assert out["baseUrl"] == "https://api.deepseek.com"
    assert out["apiFormat"] == "openai"
    assert out["apiKey"] == "sk-1"
    assert out["model"] == "deepseek-chat"


async def test_resolve_watcher_runtime_placeholder_key(providers, credentials):
    provider = await providers.create(
        name="ollama", api_format="openai", base_url="http://localhost:11434/v1",
    )
    out = await resolve_watcher_runtime(
        {"provider_id": provider["id"]}, providers, credentials,
    )
    assert out["apiKey"] == PLACEHOLDER_KEY
    assert out["baseUrl"] == "http://localhost:11434/v1"


async def test_resolve_watcher_runtime_missing_and_disabled(providers, credentials):
    # provider 不存在 → 清空关联,保留手工配置。
    out = await resolve_watcher_runtime(
        {"provider_id": "ghost", "apiKey": "keep"}, providers, credentials,
    )
    assert out["provider_id"] == "" and out["apiKey"] == "keep"

    # provider 被停用 → 同样回退手工模式。
    provider = await providers.create(
        name="off", api_format="openai", base_url="https://x", api_key="k",
    )
    await providers.update(provider["id"], enabled=False)
    out = await resolve_watcher_runtime(
        {"provider_id": provider["id"], "apiKey": "keep"}, providers, credentials,
    )
    assert out["provider_id"] == "" and out["apiKey"] == "keep"


# ── API 端点（直调 handler）────────────────────────────────────────────────

async def test_fetch_models_endpoint(monkeypatch, providers, credentials):
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk",
    )
    await _mount(monkeypatch, providers, credentials)
    monkeypatch.setattr("watcher.watcher.OpenAIClient", _FakeOpenAIClient)
    status, payload = await fetch_models(server._state, provider["id"])
    assert status == 200
    assert payload["ok"] is True
    assert [m["id"] for m in payload["models"]] == ["model-a", "model-b"]
    assert payload["fetched_at"]
    # 模型已缓存
    got = await providers.get(provider["id"])
    assert [m["id"] for m in got["models"]] == ["model-a", "model-b"]


async def test_fetch_models_endpoint_anthropic(monkeypatch, providers, credentials):
    provider = await providers.create(
        name="anthropic", api_format="anthropic", base_url="https://api.anthropic.com",
        api_key="sk-ant",
    )
    await _mount(monkeypatch, providers, credentials)
    monkeypatch.setattr("watcher.watcher.AnthropicClient", _FakeAnthropicClient)
    status, payload = await fetch_models(server._state, provider["id"])
    assert status == 200 and payload["ok"] is True


async def test_fetch_models_endpoint_failure(monkeypatch, providers, credentials):
    provider = await providers.create(
        name="bad", api_format="openai", base_url="https://bad", api_key="sk",
    )
    await _mount(monkeypatch, providers, credentials)
    monkeypatch.setattr("watcher.watcher.OpenAIClient", _FailingClient)
    status, payload = await fetch_models(server._state, provider["id"])
    assert status == 400
    assert payload["ok"] is False
    assert "boom" in payload["error"]


async def test_provider_endpoints_404(monkeypatch, providers, credentials):
    await _mount(monkeypatch, providers, credentials)
    with pytest.raises(Exception) as exc:
        await fetch_models(server._state, "ghost")
    assert exc.value.status_code == 404


async def test_test_provider_endpoint(monkeypatch, providers, credentials):
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk",
    )
    await _mount(monkeypatch, providers, credentials)
    monkeypatch.setattr("watcher.watcher.OpenAIClient", _FakeOpenAIClient)
    current = await providers.get(provider["id"])
    ok, models = await provider_model_call(server._state, current)
    assert ok is True and models


async def test_put_config_rejects_unknown_provider(monkeypatch, providers, credentials):
    config_store = await _mount(monkeypatch, providers, credentials)
    update = SettingsUpdate.model_validate({
        "version": config_store.version,
        "watcher": {"provider_id": "ghost"},
    })
    with pytest.raises(Exception) as exc:
        await apply_settings(
            server._state, update, "test-admin", server._refresh_watcher_model_clients,
        )
    assert exc.value.status_code == 400


async def test_put_config_requires_snapshot_version(monkeypatch, providers, credentials):
    await _mount(monkeypatch, providers, credentials)
    with pytest.raises(Exception) as exc:
        await apply_settings(
            server._state,
            SettingsUpdate.model_validate({"dlp": {"enabled": False}}),
            "test-admin",
            server._refresh_watcher_model_clients,
        )
    assert exc.value.status_code == 428


async def test_put_config_persists_provider_id(monkeypatch, providers, credentials):
    config_store = await _mount(monkeypatch, providers, credentials)
    fake_watcher = _FakeWatcher()
    monkeypatch.setattr(server._state, "watcher", fake_watcher)
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk-rt",
    )
    await apply_settings(server._state, SettingsUpdate.model_validate({
        "version": config_store.version,
        "watcher": {"provider_id": provider["id"], "model": "deepseek-chat"},
    }), "test-admin", server._refresh_watcher_model_clients)
    wcfg = config_store.watcher()
    assert wcfg["provider_id"] == provider["id"]
    assert wcfg["model"] == "deepseek-chat"
    # watcher 运行时收到的是 provider 解析后的地址与密钥。
    assert fake_watcher.configured[-1]["baseUrl"] == "https://api.deepseek.com"
    assert fake_watcher.configured[-1]["apiKey"] == "sk-rt"


async def test_delete_referenced_provider_clears_watcher_link(
    monkeypatch, providers, credentials,
):
    config_store = await _mount(monkeypatch, providers, credentials)
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk",
    )
    await apply_settings(server._state, SettingsUpdate.model_validate({
        "version": config_store.version,
        "watcher": {"provider_id": provider["id"]},
    }), "test-admin", server._refresh_watcher_model_clients)
    assert config_store.watcher()["provider_id"] == provider["id"]

    await delete_provider(server._state, provider["id"], "test-admin")
    assert config_store.watcher()["provider_id"] == ""
    # watcher 被重新配置且关联已清除。
    fake_watcher = server._state.watcher
    assert fake_watcher.configured[-1]["provider_id"] == ""


async def test_get_config_attaches_provider_info(monkeypatch, providers, credentials):
    config_store = await _mount(monkeypatch, providers, credentials)
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk",
    )
    await apply_settings(server._state, SettingsUpdate.model_validate({
        "version": config_store.version,
        "watcher": {"provider_id": provider["id"]},
    }), "test-admin", server._refresh_watcher_model_clients)
    payload = await settings_snapshot(server._state)
    assert payload["watcher"]["provider_id"] == provider["id"]
    assert payload["watcher"]["provider"]["id"] == provider["id"]
    assert payload["watcher"]["provider"]["name"] == "ds"
    assert payload["watcher"]["provider"]["configured"] is True


async def test_snapshot_credential_configured_via_bound_provider(
    monkeypatch, providers, credentials,
):
    """Watcher 关联模型服务且密钥已配时，即便系统凭据未写入也应显示已配置。

    回归：主机组页的「系统 API Key」此前只查独立的 watcher_api_key 凭据，
    与运行时按 provider 密钥解析的口径不一致，导致配了模型服务仍显示未配置。
    """
    config_store = await _mount(monkeypatch, providers, credentials)
    # 确保系统凭据库中不存在 watcher_api_key。
    assert (await credentials.metadata("watcher_api_key"))["configured"] is False
    provider = await providers.create(
        name="ds", api_format="openai", base_url="https://api.deepseek.com",
        api_key="sk-bound",
    )
    await apply_settings(server._state, SettingsUpdate.model_validate({
        "version": config_store.version,
        "watcher": {"provider_id": provider["id"]},
    }), "test-admin", server._refresh_watcher_model_clients)
    payload = await settings_snapshot(server._state)
    assert payload["watcherCredential"]["configured"] is True
    assert payload["watcherCredential"]["status"] == "active"
    assert payload["watcherCredential"]["lastFour"] == "ound"


# ── HTTP 鉴权边界（完整 app）───────────────────────────────────────────────

@pytest.fixture
async def client(frontend_dist):
    """启动完整 FastAPI app lifespan（连 PG、migrate、初始化 store）。"""
    assert "_test" in (os.environ.get("AGENTJUDGE_DB_DSN", "").rsplit("/", 1)[-1]), \
        "HTTP 集成测试必须指向 _test 数据库"
    async with server.app.router.lifespan_context(server.app):
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver",
        ) as test_client:
            yield test_client


async def test_model_providers_requires_auth(client):
    assert (await client.get("/api/model-providers")).status_code == 401


async def test_model_providers_admin_only(client):
    auth_store = server._state.auth_store
    await auth_store.create_user("mp-auditor", "mp-pass-12345678", "auditor")
    await auth_store.create_user("mp-admin", "mp-pass-12345678", "admin")

    login = await client.post("/api/auth/login", json={
        "username": "mp-auditor", "password": "mp-pass-12345678",
    })
    assert login.status_code == 200, login.text
    assert (await client.get("/api/model-providers")).status_code == 403

    login = await client.post("/api/auth/login", json={
        "username": "mp-admin", "password": "mp-pass-12345678",
    })
    assert login.status_code == 200, login.text
    resp = await client.get("/api/model-providers")
    assert resp.status_code == 200
    # lifespan 会写入内置默认 provider（DeepSeek），无密钥。
    providers = resp.json()["providers"]
    assert len(providers) == 1
    assert providers[0]["id"] == "builtin-deepseek"
    assert providers[0]["credential_configured"] is False
