from setting.auth import AuthStore
from store.pg import get_pool


async def test_admin_password_is_hashed_and_sessions_are_revocable():
    store = AuthStore()
    await store.init()

    assert await store.is_initialized() is False
    assert await store.initialize("admin", "correct-horse") is True
    assert await store.initialize("second", "another-password") is False

    assert (await store.authenticate("admin", "correct-horse"))["username"] == "admin"
    assert await store.authenticate("admin", "wrong-password") is None

    token, meta = await store.create_session()
    session = await store.session(token)
    assert session["sessionId"] == meta["sessionId"]

    pool = await get_pool()
    async with pool.acquire() as conn:
        password_hash = await conn.fetchval("SELECT password_hash FROM admin_user WHERE id=1")
        stored_token = await conn.fetchval(
            "SELECT token_hash FROM admin_sessions WHERE session_id=$1::uuid", meta["sessionId"]
        )
    assert password_hash.startswith("scrypt$")
    assert "correct-horse" not in password_hash
    assert stored_token != token

    assert await store.revoke(token) == meta["sessionId"]
    assert await store.session(token) is None


async def test_profile_avatar_and_password_change_keep_only_current_session():
    store = AuthStore()
    await store.init()
    await store.initialize("admin", "initial-password")
    current_token, _ = await store.create_session()
    other_token, _ = await store.create_session()

    updated = await store.update_profile(
        1, "root-admin", avatar_data=b"test-image", avatar_mime="image/png"
    )
    assert updated["username"] == "root-admin"
    assert updated["hasAvatar"] is True
    assert await store.avatar() is not None

    assert await store.change_password(
        current_token, "initial-password", "replacement-password"
    ) is True
    assert await store.authenticate("root-admin", "initial-password") is None
    assert await store.authenticate("root-admin", "replacement-password") is not None
    assert await store.session(current_token) is not None
    assert await store.session(other_token) is None

    removed = await store.update_profile(1, "root-admin", remove_avatar=True)
    assert removed["hasAvatar"] is False
    assert await store.avatar() is None


async def test_environment_bootstrap_is_one_time(monkeypatch):
    monkeypatch.setenv("AGENTJUDGE_ADMIN_USERNAME", "bootstrap-admin")
    monkeypatch.setenv("AGENTJUDGE_ADMIN_PASSWORD", "bootstrap-password")
    store = AuthStore()
    await store.init()

    assert await store.bootstrap_from_environment() == "bootstrap-admin"
    monkeypatch.setenv("AGENTJUDGE_ADMIN_PASSWORD", "changed-in-environment")
    assert await store.bootstrap_from_environment() == ""
    assert await store.authenticate("bootstrap-admin", "bootstrap-password") is not None
    assert await store.authenticate("bootstrap-admin", "changed-in-environment") is None
