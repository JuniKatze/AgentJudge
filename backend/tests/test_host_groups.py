"""Tests for HostRegistry agent group CRUD operations."""

import pytest
from agentjudge.store.store_pg import HostRegistry
from agentjudge.store.pg import get_pool


async def _clear_hosts():
    """Clear agents and agent_groups tables."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agents")
        await conn.execute("DELETE FROM agent_groups")


@pytest.fixture
async def registry():
    await _clear_hosts()
    reg = HostRegistry()
    await reg.init()
    return reg


# ── Group CRUD ─────────────────────────────────────────────────────────────


async def test_add_group(registry):
    g = await registry.add_group("production")
    assert g["name"] == "production"
    assert "id" in g
    assert g["config"] == {}
    assert len(registry.groups()) == 1


async def test_get_group(registry):
    g = await registry.add_group("staging")
    found = registry.get_group(g["id"])
    assert found is not None
    assert found["name"] == "staging"


async def test_get_nonexistent_group(registry):
    assert registry.get_group("nonexistent") is None


async def test_update_group_name(registry):
    g = await registry.add_group("old-name")
    updated = await registry.update_group(g["id"], {"name": "new-name"})
    assert updated["name"] == "new-name"


async def test_update_group_config(registry):
    g = await registry.add_group("dev")
    cfg = {"watcher": {"model": "gpt-4"}}
    updated = await registry.update_group(g["id"], {"config": cfg})
    assert updated["config"]["watcher"]["model"] == "gpt-4"


async def test_remove_group(registry):
    g = await registry.add_group("temp")
    assert len(registry.groups()) == 1
    removed = await registry.remove_group(g["id"])
    assert removed is not None
    assert len(registry.groups()) == 0


async def test_remove_nonexistent_group(registry):
    assert await registry.remove_group("no-such-id") is None


async def test_group_config_returns_empty_for_nonexistent(registry):
    assert registry.group_config("no-such-id") == {}


async def test_group_config_returns_config(registry):
    g = await registry.add_group("with-config")
    await registry.update_group(g["id"], {"config": {"dlp": {"enabled": False}}})
    cfg = registry.group_config(g["id"])
    assert cfg["dlp"]["enabled"] is False


# ── Host-group association ──────────────────────────────────────────────────


async def test_add_host_with_group_id(registry):
    g = await registry.add_group("prod")
    host = await registry.add("agent1", "10.0.1.1:9999", "tok", group_id=g["id"])
    assert host["group_id"] == g["id"]


async def test_update_host_group_id(registry):
    g1 = await registry.add_group("g1")
    g2 = await registry.add_group("g2")
    host = await registry.add("agent2", "10.0.1.2:9999", "tok", group_id=g1["id"])
    await registry.update(host["id"], {"group_id": g2["id"]})
    updated = registry.get(host["id"])
    assert updated["group_id"] == g2["id"]


async def test_host_without_group(registry):
    host = await registry.add("agent3", "10.0.1.3:9999", "tok")
    assert "group_id" not in host or not host.get("group_id")
