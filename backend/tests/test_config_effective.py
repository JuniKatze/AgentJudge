# backend/tests/test_config_effective.py
import json
import pytest
from setting.service import ConfigStore, sanitize_group_config
from store.pg import get_pool


@pytest.fixture
async def config():
    cs = ConfigStore()
    await cs.init()
    return cs


async def test_effective_for_overlays_group_config(config):
    eff = config.effective_for({"policy": {"maxAutoAllowSeverity": "critical"}})
    assert eff["policy"]["maxAutoAllowSeverity"] == "critical"
    assert eff["dlp"]["enabled"] is True              # inherited default
    base = config.effective_for({})
    assert base["policy"]["maxAutoAllowSeverity"] == config.policy()["maxAutoAllowSeverity"]


async def test_dashboard_bundle_is_one_versioned_atomic_change(config):
    before = config.version
    await config.update_bundle({
        "watcher": {"enabled": True, "model": "watcher-v2"},
        "policy": {"minAllowConfidence": 0.75},
        "dlp": {"enabled": False},
        "ops": {"sessionAllow": True},
    }, actor="test-operator", reason="single-save")

    assert config.version == before + 1
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM setting_changes ORDER BY id")
        stored = await conn.fetchval("SELECT config FROM config_global WHERE id=1")
    assert len(rows) == 1
    assert rows[0]["version"] == config.version
    assert rows[0]["actor"] == "test-operator"
    assert json.loads(stored)["policy"]["minAllowConfidence"] == 0.75


async def test_stale_dashboard_bundle_is_rejected_without_mutation(config):
    from setting.service import ConfigVersionConflict

    stale = config.version
    await config.update_bundle({"dlp": {"enabled": False}}, expected_version=stale)
    current = config.version
    with pytest.raises(ConfigVersionConflict):
        await config.update_bundle(
            {"dlp": {"enabled": True}}, expected_version=stale,
        )
    assert config.version == current
    assert config.dlp()["enabled"] is False


async def test_config_and_credentials_share_one_transaction(config):
    from setting.credentials import CredentialStore

    credentials = CredentialStore()
    await credentials.init()
    before = config.version

    async def failing_hook(conn):
        await credentials.set_many_on_connection(
            conn, {"atomic-test-key": "must-not-survive"}, "test",
        )
        raise RuntimeError("simulated config persistence failure")

    with pytest.raises(RuntimeError, match="simulated"):
        await config.update_bundle(
            {"dlp": {"enabled": False}}, expected_version=before,
            transaction_hook=failing_hook,
        )
    assert config.version == before
    assert await credentials.get("atomic-test-key") == ""


async def test_dashboard_policy_keys_reach_runtime_policy(config):
    """前端提交的 policy 键必须穿过 update_bundle →
    config_store.policy() → Policy.configure 全程生效。"""
    from supervision.policy import Policy

    await config.update_bundle({
        "policy": {
            "maxAutoAllowSeverity": "low",
            "minAllowConfidence": 0.85,
            "lowConfidenceFloor": 0.3,
            "lowConfidenceAllowPriority": "critical",
            "lowConfidenceDenyPriority": "routine",
            "fallbackPriority": "urgent",
            "minDenyHighSeverityPriority": "routine",
        },
    }, actor="test-operator", reason="policy-runtime-regression")

    stored = config.policy()
    policy = Policy(stored)
    assert stored["maxAutoAllowSeverity"] == "low"
    assert stored["minAllowConfidence"] == 0.85
    assert set(stored) == {"maxAutoAllowSeverity", "minAllowConfidence"}

    # 运行时仲裁实际消费这些键:low 置信 allow 应被收紧为 deny(floor=0.3)。
    verdict = {"decision": "allow", "severity": "medium", "confidence": 0.25,
               "signals": []}
    decision = policy.arbitrate(verdict)
    assert decision.action == "deny"
    # 超过自动放行上限(severity medium > low)的 allow 也应 deny。
    over = policy.arbitrate({"decision": "allow", "severity": "medium",
                             "confidence": 0.95, "signals": []})
    assert over.action == "deny"


async def test_watcher_fallback_models_persisted_deduped_and_clamped(config):
    """备用模型顺序可持久化，去重、排除主模型并限制数量。"""
    await config.update_bundle({
        "watcher": {
            "enabled": True, "model": "primary",
            "fallback_models": ["b1", "b2", "b1", "primary", "b3", "b4", "b5", "b6"],
        },
    }, actor="test-operator", reason="fallback-models")
    assert config.watcher()["fallback_models"] == ["b1", "b2", "b3", "b4", "b5"]


async def test_watcher_credential_name_persisted(config):
    """Provider 凭据名随配置持久化，重启后仍能选中。"""
    await config.update_bundle({
        "watcher": {"model": "m", "credential": "provider-b-key"},
    }, actor="test-operator", reason="credential-name")
    assert config.watcher()["credential"] == "provider-b-key"


async def test_notify_config_persists_and_masks_secrets(config):
    """通知配置可持久化，密码/webhook 在查询时掩码。"""
    await config.update_bundle({
        "notify": {
            "enabled": True,
            "publicBaseUrl": "https://aj.example.com",
            "email": {
                "enabled": True,
                "smtpHost": "smtp.example.com",
                "password": "smtp-secret",
                "to": ["ops@example.com"],
            },
            "feishu": {"enabled": True, "webhook": "https://open.feishu.cn/hook/abc"},
        },
    }, actor="test-operator", reason="notify")
    cfg = config.notify()
    assert cfg["enabled"] is True
    assert cfg["email"]["smtpHost"] == "smtp.example.com"
    assert cfg["email"]["password"] == "smtp-secret"
    assert cfg["feishu"]["webhook"].startswith("https://open.feishu.cn")

    masked = await config.masked()
    assert masked["notify"]["email"]["password"] == "********cret"
    assert masked["notify"]["feishu"]["webhook"] == "********"

    pool = await get_pool()
    async with pool.acquire() as conn:
        persisted = json.loads(await conn.fetchval(
            "SELECT config::text FROM config_global WHERE id=1"
        ))
        changes = await conn.fetch("SELECT old_value,new_value FROM setting_changes")
    assert "password" not in persisted["notify"]["email"]
    assert "webhook" not in persisted["notify"]["feishu"]
    assert all("smtp-secret" not in json.dumps(dict(row)) for row in changes)
    assert all("open.feishu.cn" not in json.dumps(dict(row)) for row in changes)


def test_legacy_approver_fields_are_dropped():
    cleaned = sanitize_group_config({
        "approverIds": [], "approvers": ["renamed-user"],
    })
    assert "approverIds" not in cleaned
    assert "approvers" not in cleaned
