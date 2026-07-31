import json

from setting.credentials import CredentialStore
from store.pg import get_pool


async def test_revoke_disables_secret_and_preserves_versioned_audit():
    store = CredentialStore()
    await store.init()

    created = await store.set("watcher_api_key", "secret-value-1234", actor="admin-a")
    assert created["configured"] is True
    assert created["status"] == "active"
    assert await store.get("watcher_api_key") == "secret-value-1234"

    revoked = await store.revoke("watcher_api_key", actor="admin-b")
    assert revoked["configured"] is False
    assert revoked["status"] == "revoked"
    assert revoked["version"] == created["version"] + 1
    assert await store.get("watcher_api_key") == ""

    pool = await get_pool()
    async with pool.acquire() as conn:
        actions = await conn.fetch(
            "SELECT action,actor,version FROM credential_changes ORDER BY id"
        )
    assert [(row["action"], row["actor"]) for row in actions] == [
        ("rotate", "admin-a"), ("revoke", "admin-b"),
    ]


async def test_set_after_revoke_reactivates_next_version():
    store = CredentialStore()
    await store.init()
    first = await store.set("watcher_api_key", "first-secret", actor="admin")
    revoked = await store.revoke("watcher_api_key", actor="admin")
    active = await store.set("watcher_api_key", "second-secret", actor="admin")

    assert active["configured"] is True
    assert active["status"] == "active"
    assert active["version"] == revoked["version"] + 1 == first["version"] + 2
    assert await store.get("watcher_api_key") == "second-secret"


async def test_list_metadata_returns_multiple_credentials_without_plaintext():
    """M14.3-1：多凭据（Provider 多凭据）可枚举元数据，不泄露明文。"""
    store = CredentialStore()
    await store.init()
    await store.set("provider-a-key", "secret-a-1234", actor="admin")
    await store.set("provider-b-key", "secret-b-5678", actor="admin")
    items = await store.list_metadata()
    names = {item["name"] for item in items}
    assert {"provider-a-key", "provider-b-key"} <= names
    dump = json.dumps(items)
    assert "secret-a-1234" not in dump
    assert "secret-b-5678" not in dump
