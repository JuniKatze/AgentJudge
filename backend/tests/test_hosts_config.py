# dashboard/tests/test_hosts_config.py
import pytest
from agentjudge.store.store_pg import HostRegistry
from agentjudge.store.pg import get_pool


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


async def test_update_ignores_unknown_keys_and_missing_host(registry):
    h = await registry.add("a", "h:1", "")
    out = await registry.update(h["id"], {"id": "hacked", "bogus": 1, "enabled": False})
    assert out["id"] == h["id"] and out["enabled"] is False and "bogus" not in out
    assert await registry.update("nope", {"name": "x"}) is None


async def test_host_config_roundtrip(registry):
    h = await registry.add("a", "h:1", "")
    assert registry.host_config(h["id"]) == {}
    await registry.set_host_config(h["id"], {"policy": {"maxAutoAllowSeverity": "low"}})
    assert registry.host_config(h["id"]) == {"policy": {"maxAutoAllowSeverity": "low"}}
    await registry.set_host_config(h["id"], {})         # empty clears it
    assert registry.host_config(h["id"]) == {}


async def test_set_host_config_unknown_host_and_no_aliasing(registry):
    assert await registry.set_host_config("nope", {"policy": {}}) is None
    h = await registry.add("a", "h:1", "")
    override = {"policy": {"maxAutoAllowSeverity": "low"}}
    await registry.set_host_config(h["id"], override)
    override["policy"]["maxAutoAllowSeverity"] = "critical"
    assert registry.host_config(h["id"])["policy"]["maxAutoAllowSeverity"] == "low"
