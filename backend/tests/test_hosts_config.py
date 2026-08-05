# backend/tests/test_hosts_config.py
import pytest
from setting.service import HostRegistry
from store.pg import get_pool


async def _clear():
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agents")


@pytest.fixture
async def registry():
    await _clear()
    reg = HostRegistry()
    await reg.init()
    return reg


async def test_update_renames_and_persists(registry):
    h = await registry.add("prod-01", "1.2.3.4:9000", "tok")
    out = await registry.update(h["id"], {"name": "测试机-广州", "address": "5.6.7.8:9000"})
    assert out["name"] == "测试机-广州" and out["address"] == "5.6.7.8:9000"
    assert registry.get(h["id"])["name"] == "测试机-广州"
    assert registry.get(h["id"])["token"] == "tok"
    pool = await get_pool()
    async with pool.acquire() as conn:
        stored_token = await conn.fetchval("SELECT token FROM agents WHERE id=$1", h["id"])
    assert stored_token == ""


async def test_update_ignores_unknown_keys_and_missing_host(registry):
    h = await registry.add("a", "h:1", "")
    out = await registry.update(h["id"], {"id": "hacked", "bogus": 1, "enabled": False})
    assert out["id"] == h["id"] and out["enabled"] is False and "bogus" not in out
    assert await registry.update("nope", {"name": "x"}) is None
