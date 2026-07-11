"""PostgreSQL-backed configuration and host-registry stores.

Replaces the file-based ``store/config.py`` (ConfigStore) and
``store/hosts.py`` (HostRegistry) with async PostgreSQL counterparts
using ``asyncpg`` via ``agentjudge.store.pg.get_pool()``.

Schema:

    config_global  (id=1, config JSONB)
    agent_groups   (id TEXT, name TEXT, config JSONB)
    agents         (id TEXT, name TEXT, address TEXT, token TEXT,
                    enabled BOOLEAN, group_id TEXT, config JSONB)

All public methods are async.
"""

from __future__ import annotations

import asyncio
import copy
import json
import uuid

import asyncpg

from .pg import get_pool

# ── Resolution helpers ──────────────────────────────────────────────────────

_SECTIONS = ("watcher", "policy", "dlp")


def resolve_effective(global_cfg: dict, group_cfg: dict | None = None,
                      override: dict | None = None) -> dict:
    """Merge config across three tiers: global → group → host.

    Each tier only overrides keys it explicitly sets; missing keys fall through
    to the broader tier. Host override beats group, group beats global.

    Backward-compatible: when group_cfg is None/empty, behaves identically to
    the old two-tier merge.
    """
    override = override or {}
    group_cfg = group_cfg or {}
    out: dict = {}
    for seg in _SECTIONS:
        # Start from global defaults
        base = dict(global_cfg.get(seg, {}))
        # Layer group overrides
        grp = group_cfg.get(seg) if isinstance(group_cfg.get(seg), dict) else {}
        base.update(grp)
        # Layer host overrides (highest priority)
        ov = override.get(seg) if isinstance(override.get(seg), dict) else {}
        base.update(ov)
        out[seg] = base
    return out

# ── Session skill extraction ────────────────────────────────────────────────

import re as _re

_XML_NAME_RE = _re.compile(
    r'<skill[^>]*\bname\s*=\s*["\']([^"\']+)["\']',
    _re.IGNORECASE,
)

_PATH_RE = _re.compile(
    r'skills/([A-Za-z0-9][\w-]+)/SKILL\.md',
)


def active_skills(system_prompt: str, known: list[str] | None = None) -> list[str]:
    """从 system prompt 解析本会话启用的 skill 名单。

    Args:
        system_prompt: 完整系统提示词文本。
        known: 已注册的 skill 名称列表；若提供则仅在其中过滤。

    Returns:
        已排序、去重的 skill 名称列表。
    """
    if not system_prompt:
        return []

    if known:
        found: set[str] = set()
        for name in known:
            escaped = _re.escape(name)
            pattern = r'(?<![A-Za-z0-9_-])' + escaped + r'(?![A-Za-z0-9_-])'
            if _re.search(pattern, system_prompt, _re.IGNORECASE):
                found.add(name)
            elif f'skills/{name}/' in system_prompt:
                found.add(name)
        return sorted(found)

    found_set: set[str] = set()
    for m in _XML_NAME_RE.finditer(system_prompt):
        found_set.add(m.group(1))
    for m in _PATH_RE.finditer(system_prompt):
        found_set.add(m.group(1))
    return sorted(found_set)

# ── Default configuration (same shape as store/config.py) ───────────────────

DEFAULT_CONFIG: dict = {
    "watcher": {
        "enabled": False,
        "baseUrl": "https://api.deepseek.com",
        "apiKey": "",
        "apiFormat": "openai",
        "model": "deepseek-v4-pro",
        "concurrency": 5,
        "timeout": 30,
    },
    "policy": {
        "maxAutoAllowSeverity": "low",
        "minAllowConfidence": 0.6,
        "fallbackAction": "ask",
        "denyDowngrade": False,
        "denyDowngradeBelow": 0.4,
        "askHighSeverity": "high",
        "askHighConfidence": 0.8,
    },
    "dlp": {
        "enabled": True,
        "trustedHosts": [
            "api.github.com", "raw.githubusercontent.com", "github.com",
            "api.openai.com", "api.anthropic.com", "api.deepseek.com",
            "pypi.org", "files.pythonhosted.org",
        ],
    },
    "ops": {
        "noViewerGraceSeconds": 20,
    },
}

_SEVERITIES = {"low", "medium", "high", "critical"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS config_global (
    id     INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    config JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS agent_groups (
    id     TEXT PRIMARY KEY,
    name   TEXT NOT NULL DEFAULT '',
    config JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS agents (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL DEFAULT '',
    address  TEXT NOT NULL DEFAULT '',
    token    TEXT NOT NULL DEFAULT '',
    enabled  BOOLEAN NOT NULL DEFAULT TRUE,
    group_id TEXT NOT NULL DEFAULT '',
    config   JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_agents_group_id ON agents(group_id);
"""


class ConfigStore:
    """PostgreSQL-backed dashboard configuration store.

    Holds a single global config row (``config_global``, id=1). An in-memory
    copy is maintained for fast property-like reads; writes persist to PG
    and update the cache atomically under an asyncio lock.
    """

    def __init__(self) -> None:
        self._config: dict = copy.deepcopy(DEFAULT_CONFIG)
        self.lock = asyncio.Lock()

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def init(self, defaults: dict | None = None) -> None:
        """Create schema and seed the default config row if it does not exist.

        If *defaults* is provided it is deep-merged into ``DEFAULT_CONFIG``
        before seeding, so callers can supply runtime overrides (e.g. an
        env-provided API key).
        """
        merged = copy.deepcopy(DEFAULT_CONFIG)
        if defaults:
            _deep_merge(merged, defaults)

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)
            row = await conn.fetchrow("SELECT config FROM config_global WHERE id = 1")
            if row is None:
                await conn.execute(
                    "INSERT INTO config_global (id, config) VALUES (1, $1::jsonb)",
                    json.dumps(merged, ensure_ascii=False),
                )
                self._config = merged
            else:
                loaded = json.loads(row["config"])
                self._config = _deep_merge(copy.deepcopy(DEFAULT_CONFIG), loaded)

    # ── Persistence ────────────────────────────────────────────────────────

    async def save(self) -> None:
        """Persist the in-memory config to PG.

        The watcher ``apiKey`` is stripped before writing — secrets are
        handled out-of-band (env vars), same as the file-based store.
        """
        cfg = copy.deepcopy(self._config)
        if isinstance(cfg.get("watcher"), dict):
            cfg["watcher"].pop("apiKey", None)

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO config_global (id, config) VALUES (1, $1::jsonb) "
                "ON CONFLICT (id) DO UPDATE SET config = EXCLUDED.config",
                json.dumps(cfg, ensure_ascii=False),
            )

    async def _reload(self, conn: asyncpg.Connection) -> None:
        """Refresh the in-memory copy from the PG row (call under lock)."""
        row = await conn.fetchrow("SELECT config FROM config_global WHERE id = 1")
        if row:
            self._config = _deep_merge(
                copy.deepcopy(DEFAULT_CONFIG), json.loads(row["config"])
            )

    # ── Accessors (sync — read from in-memory cache) ──
    @property
    def raw(self) -> dict:
        return self._config

    def watcher(self) -> dict:
        return self._config.get("watcher", DEFAULT_CONFIG["watcher"])

    def policy(self) -> dict:
        return self._config.get("policy", DEFAULT_CONFIG["policy"])

    def dlp(self) -> dict:
        return self._config.get("dlp", DEFAULT_CONFIG["dlp"])

    def ops(self) -> dict:
        return self._config.get("ops", DEFAULT_CONFIG["ops"])

    def masked(self) -> dict:
        cfg = json.loads(json.dumps(self._config))
        w = cfg.get("watcher", {})
        key = w.get("apiKey", "")
        if key:
            w["apiKey"] = key[:4] + "***" + key[-4:] if len(key) > 8 else "***"
        return cfg

    def effective_for(self, override: dict | None, group_cfg: dict | None = None) -> dict:
        return resolve_effective(self._config, group_cfg, override)

    # ── Mutators ───────────────────────────────────────────────────────────

    async def update_watcher(self, w: dict) -> None:
        """Apply an incoming watcher config patch.

        If *apiKey* looks masked (more than 2 asterisks) the existing stored
        key is kept in place.
        """
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                await self._reload(conn)

                if w.get("apiKey", "").count("*") > 2:
                    w["apiKey"] = self._config.get("watcher", {}).get("apiKey", "")

                self._config.setdefault("watcher", dict(DEFAULT_CONFIG["watcher"])).update({
                    "enabled": bool(w.get("enabled", True)),
                    "baseUrl": str(w.get("baseUrl", "")).strip(),
                    "apiKey": str(w.get("apiKey", "")).strip(),
                    "apiFormat": str(w.get("apiFormat", "openai")).strip(),
                    "model": str(w.get("model", "")).strip(),
                    "concurrency": max(1, min(20, int(w.get("concurrency", 5)))),
                    "timeout": max(1, min(300, int(w.get("timeout",
                        self._config["watcher"].get("timeout", 30))))),
                })

                await self.save()

    async def update_policy(self, p: dict) -> None:
        """Apply an incoming policy config patch (validated + clamped)."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                await self._reload(conn)
                cur = self._config.setdefault("policy", dict(DEFAULT_CONFIG["policy"]))

                if str(p.get("maxAutoAllowSeverity", "")).lower() in _SEVERITIES:
                    cur["maxAutoAllowSeverity"] = str(p["maxAutoAllowSeverity"]).lower()
                if str(p.get("askHighSeverity", "")).lower() in _SEVERITIES:
                    cur["askHighSeverity"] = str(p["askHighSeverity"]).lower()
                if p.get("fallbackAction") in ("allow", "ask", "deny"):
                    cur["fallbackAction"] = p["fallbackAction"]
                if "minAllowConfidence" in p:
                    try:
                        cur["minAllowConfidence"] = max(0.0, min(1.0, float(p["minAllowConfidence"])))
                    except (TypeError, ValueError):
                        pass
                if "denyDowngradeBelow" in p:
                    try:
                        cur["denyDowngradeBelow"] = max(0.0, min(1.0, float(p["denyDowngradeBelow"])))
                    except (TypeError, ValueError):
                        pass
                if "askHighConfidence" in p:
                    try:
                        cur["askHighConfidence"] = max(0.0, min(1.0, float(p["askHighConfidence"])))
                    except (TypeError, ValueError):
                        pass
                if "denyDowngrade" in p:
                    cur["denyDowngrade"] = bool(p["denyDowngrade"])

                await self.save()

    async def update(self, body: dict) -> None:
        """Apply a general config patch. Top-level keys (watcher, policy, dlp,
        ops) are deep-merged into the stored config.

        For watcher/policy, prefer the dedicated ``update_watcher`` /
        ``update_policy`` methods which include validation and clamping.
        """
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                await self._reload(conn)
                _deep_merge(self._config, body)
                await self.save()

    def set_policy(self, p: dict) -> None:
        """Set the policy section directly (synchronous — updates in-memory cache only).
        Call ``save()`` afterwards to persist to PG."""
        cur = self._config.setdefault("policy", dict(DEFAULT_CONFIG["policy"]))
        if "maxAutoAllowSeverity" in p and str(p["maxAutoAllowSeverity"]).lower() in _SEVERITIES:
            cur["maxAutoAllowSeverity"] = str(p["maxAutoAllowSeverity"]).lower()
        if "askHighSeverity" in p and str(p["askHighSeverity"]).lower() in _SEVERITIES:
            cur["askHighSeverity"] = str(p["askHighSeverity"]).lower()
        if "fallbackAction" in p and p["fallbackAction"] in ("allow", "ask", "deny"):
            cur["fallbackAction"] = p["fallbackAction"]
        if "minAllowConfidence" in p:
            try:
                cur["minAllowConfidence"] = max(0.0, min(1.0, float(p["minAllowConfidence"])))
            except (TypeError, ValueError):
                pass
        if "denyDowngradeBelow" in p:
            try:
                cur["denyDowngradeBelow"] = max(0.0, min(1.0, float(p["denyDowngradeBelow"])))
            except (TypeError, ValueError):
                pass
        if "askHighConfidence" in p:
            try:
                cur["askHighConfidence"] = max(0.0, min(1.0, float(p["askHighConfidence"])))
            except (TypeError, ValueError):
                pass
        if "denyDowngrade" in p:
            cur["denyDowngrade"] = bool(p["denyDowngrade"])

    def resolve_api_key(self, value: str) -> str:
        """Resolve ``{{ENV_VAR}}`` references in an API key string against
        environment variables."""
        import re as _re
        def _replacer(m):
            return os.environ.get(m.group(1), "")
        return _re.sub(r"\{\{(\w+)\}\}", _replacer, value)

    async def masked(self) -> dict:
        """Return a deep copy of the config with the watcher apiKey masked."""
        cfg = copy.deepcopy(self._config)
        w = cfg.get("watcher", {})
        key = w.get("apiKey", "")
        if key:
            w["apiKey"] = key[:4] + "***" + key[-4:] if len(key) > 8 else "***"
        return cfg


class HostRegistry:
    """PostgreSQL-backed host (agent) registry with agent group support.

    Tables: ``agents``, ``agent_groups``. An in-memory cache is kept for
    fast reads; all mutations write through to PG.
    """

    def __init__(self) -> None:
        self._hosts: list[dict] = []
        self._groups: list[dict] = []
        self.lock = asyncio.Lock()

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def init(self) -> None:
        """Create tables and load existing data into the in-memory cache."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)
            await self._reload(conn)

    async def _reload(self, conn: asyncpg.Connection) -> None:
        """Refresh in-memory hosts and groups from PG (call under lock)."""
        host_rows = await conn.fetch("SELECT * FROM agents ORDER BY id")
        self._hosts = [_host_row_to_dict(r) for r in host_rows]

        group_rows = await conn.fetch("SELECT * FROM agent_groups ORDER BY id")
        self._groups = [_group_row_to_dict(r) for r in group_rows]

    async def _load_one(self, conn: asyncpg.Connection, host_id: str) -> dict | None:
        """Fetch a single agent row from PG by id."""
        row = await conn.fetchrow("SELECT * FROM agents WHERE id = $1", host_id)
        return _host_row_to_dict(row) if row else None

    async def _load_one_group(self, conn: asyncpg.Connection, group_id: str) -> dict | None:
        """Fetch a single agent group row from PG by id."""
        row = await conn.fetchrow("SELECT * FROM agent_groups WHERE id = $1", group_id)
        return _group_row_to_dict(row) if row else None

    # ── Queries (sync — read from in-memory cache) ──

    def all(self) -> list[dict]:
        return list(self._hosts)

    def get(self, host_id: str) -> dict | None:
        return next((h for h in self._hosts if h["id"] == host_id), None)

    def name_exists(self, name: str) -> bool:
        return any(h["name"] == name for h in self._hosts)

    def host_config(self, host_id: str) -> dict:
        host = self.get(host_id)
        return dict(host.get("config", {})) if host else {}

    def groups(self) -> list[dict]:
        return list(self._groups)

    def get_group(self, group_id: str) -> dict | None:
        return next((g for g in self._groups if g["id"] == group_id), None)

    def group_config(self, group_id: str) -> dict:
        group = self.get_group(group_id)
        return dict(group.get("config", {})) if group else {}

    async def add(self, name: str, address: str, token: str,
                  group_id: str = "") -> dict:
        """Create a new agent, auto-generating its UUID. Returns the new dict."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                host = {
                    "id": str(uuid.uuid4()),
                    "name": name.strip(),
                    "address": address.strip(),
                    "token": token.strip(),
                    "enabled": True,
                    "group_id": group_id.strip() if group_id else "",
                    "config": {},
                }
                await conn.execute(
                    "INSERT INTO agents (id, name, address, token, enabled, group_id, config) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)",
                    host["id"], host["name"], host["address"], host["token"],
                    host["enabled"], host["group_id"], json.dumps(host["config"], ensure_ascii=False),
                )
                await self._reload(conn)
                return host

    async def set_enabled(self, host_id: str, enabled: bool) -> dict | None:
        """Enable or disable an agent. Disabled agents are not dialed."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "UPDATE agents SET enabled = $1 WHERE id = $2 RETURNING *",
                    bool(enabled), host_id,
                )
                if row is None:
                    return None
                await self._reload(conn)
                return _host_row_to_dict(row)

    async def remove(self, host_id: str) -> dict | None:
        """Delete an agent by id. Returns the removed dict or None."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                target = await self._load_one(conn, host_id)
                if target is None:
                    return None
                await conn.execute("DELETE FROM agents WHERE id = $1", host_id)
                await self._reload(conn)
                return target

    # Alias
    async def delete(self, host_id: str) -> dict | None:
        """Alias for ``remove``."""
        return await self.remove(host_id)

    _UPDATABLE = ("name", "address", "token", "enabled", "group_id")

    async def update(self, host_id: str, patch: dict) -> dict | None:
        """Patch an agent's updatable fields (name, address, token, enabled,
        group_id). Returns the updated dict or None."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                host = await self._load_one(conn, host_id)
                if host is None:
                    return None
                for k in self._UPDATABLE:
                    if k in patch:
                        host[k] = bool(patch[k]) if k == "enabled" else str(patch[k]).strip()
                await conn.execute(
                    "UPDATE agents SET name=$1, address=$2, token=$3, enabled=$4, group_id=$5 "
                    "WHERE id=$6",
                    host["name"], host["address"], host["token"],
                    host["enabled"], host["group_id"], host_id,
                )
                await self._reload(conn)
                return host

    async def set_host_config(self, host_id: str, override: dict) -> dict | None:
        """Set (or clear) a host-level config override. Pass an empty dict to
        remove the override entirely."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                host = await self._load_one(conn, host_id)
                if host is None:
                    return None
                if override:
                    host["config"] = copy.deepcopy(override)
                else:
                    host["config"] = {}
                await conn.execute(
                    "UPDATE agents SET config = $1::jsonb WHERE id = $2",
                    json.dumps(host["config"], ensure_ascii=False), host_id,
                )
                await self._reload(conn)
                return host

    # Alias
    async def set_config(self, host_id: str, override: dict) -> dict | None:
        """Alias for ``set_host_config``."""
        return await self.set_host_config(host_id, override)

    # ── Agent group mutations ──────────────────────────────────────────────

    async def add_group(self, name: str) -> dict:
        """Create a new agent group with an auto-generated UUID."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                group = {"id": str(uuid.uuid4()), "name": name.strip(), "config": {}}
                await conn.execute(
                    "INSERT INTO agent_groups (id, name, config) VALUES ($1, $2, $3::jsonb)",
                    group["id"], group["name"], json.dumps(group["config"], ensure_ascii=False),
                )
                await self._reload(conn)
                return group

    async def update_group(self, group_id: str, patch: dict) -> dict | None:
        """Patch an agent group's name and/or config. Returns the updated dict
        or None."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                group = await self._load_one_group(conn, group_id)
                if group is None:
                    return None
                if "name" in patch:
                    group["name"] = str(patch["name"]).strip()
                if "config" in patch and isinstance(patch["config"], dict):
                    group["config"] = copy.deepcopy(patch["config"])
                await conn.execute(
                    "UPDATE agent_groups SET name = $1, config = $2::jsonb WHERE id = $3",
                    group["name"], json.dumps(group["config"], ensure_ascii=False), group_id,
                )
                await self._reload(conn)
                return group

    async def remove_group(self, group_id: str) -> dict | None:
        """Delete an agent group by id. Returns the removed dict or None."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                group = await self._load_one_group(conn, group_id)
                if group is None:
                    return None
                await conn.execute("DELETE FROM agent_groups WHERE id = $1", group_id)
                await self._reload(conn)
                return group


# ── Helpers ─────────────────────────────────────────────────────────────────

def _host_row_to_dict(row: asyncpg.Record) -> dict:
    """Convert a PG agents row to a dict matching the HostRegistry shape."""
    config = row["config"]
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except (json.JSONDecodeError, TypeError):
            config = {}
    return {
        "id": row["id"],
        "name": row["name"],
        "address": row["address"],
        "token": row["token"],
        "enabled": bool(row["enabled"]),
        "group_id": row["group_id"] or "",
        "config": config if isinstance(config, dict) else {},
    }


def _group_row_to_dict(row: asyncpg.Record) -> dict:
    """Convert a PG agent_groups row to a dict."""
    config = row["config"]
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except (json.JSONDecodeError, TypeError):
            config = {}
    return {
        "id": row["id"],
        "name": row["name"],
        "config": config if isinstance(config, dict) else {},
    }


def _deep_merge(base: dict, overlay: dict) -> dict:
    """Recursively merge *overlay* into *base* in place. Returns *base*.

    Only dict-valued keys are recursed into; all other types (lists,
    scalars) are overwritten by the overlay value.
    """
    for k, v in overlay.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base
