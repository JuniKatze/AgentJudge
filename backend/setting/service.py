"""AgentJudge settings, host groups, and effective configuration.

Replaces the file-based ``store/config.py`` (ConfigStore) and
``store/hosts.py`` (HostRegistry) with async PostgreSQL counterparts
using ``asyncpg`` via ``store.pg.get_pool()``.

Schema:

    config_global  (id=1, config JSONB)
    agent_groups   (id TEXT, name TEXT, config JSONB)
    agents         (id TEXT, name TEXT, address TEXT, token TEXT,
                    enabled BOOLEAN, group_id TEXT)

All public methods are async.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import uuid

import asyncpg

from store.pg import get_pool

# ── Resolution helpers ──────────────────────────────────────────────────────

_SECTIONS = ("watcher", "policy", "dlp")
DEFAULT_GROUP_ID = "default"
_GROUP_WATCHER_KEYS = {"enabled", "model", "timeout"}
_WATCHER_TIMEOUT_MAX_SECONDS = 10


def resolve_effective(global_cfg: dict, group_cfg: dict | None = None) -> dict:
    """Merge the supported configuration tiers: global → group."""
    group_cfg = group_cfg or {}
    out: dict = {}
    for seg in _SECTIONS:
        base = dict(global_cfg.get(seg, {}))
        grp = group_cfg.get(seg) if isinstance(group_cfg.get(seg), dict) else {}
        if seg == "watcher":
            # A group may tune approval behaviour, but it cannot replace the
            # system Watcher endpoint, wire format, concurrency or credential.
            grp = {key: value for key, value in grp.items() if key in _GROUP_WATCHER_KEYS}
        base.update(grp)
        if seg == "watcher":
            base["timeout"] = max(
                1, min(_WATCHER_TIMEOUT_MAX_SECONDS, int(base.get("timeout", 10)))
            )
        out[seg] = base
    return out


def sanitize_group_config(config: dict) -> dict:
    """Return a group config without system-owned Watcher settings/secrets."""
    cleaned = copy.deepcopy(config)
    watcher_cfg = cleaned.get("watcher")
    if isinstance(watcher_cfg, dict):
        cleaned["watcher"] = {
            key: value for key, value in watcher_cfg.items()
            if key in _GROUP_WATCHER_KEYS
        }
    if isinstance(cleaned.get("approverIds"), list):
        approver_ids = []
        for raw in cleaned["approverIds"]:
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0 and value not in approver_ids:
                approver_ids.append(value)
        cleaned["approverIds"] = approver_ids[:500]
        # Presence of the immutable-ID field is authoritative even when empty.
        cleaned.pop("approvers", None)
    elif isinstance(cleaned.get("approvers"), list):
        # Read-only compatibility for groups saved before immutable user IDs.
        cleaned["approvers"] = [
            str(name).strip() for name in cleaned["approvers"] if str(name).strip()
        ][:500]
    return cleaned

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
        "timeout": 10,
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
        "approvalWindowSeconds": 60,
        "approvalSlaSeconds": 45,
        "allowlist": [],
        "dualReviewSeverities": ["high", "critical"],
        "sessionAllow": False,
    },
    "notify": {
        "enabled": False,
        "publicBaseUrl": "",
        "email": {
            "enabled": False,
            "smtpHost": "",
            "smtpPort": 465,
            "username": "",
            "password": "",
            "useTls": True,
            "from": "",
            "to": [],
        },
        "feishu": {
            "enabled": False,
            "webhook": "",
        },
    },
    "masking": {
        "enabled": True,
        "broadcast": True,
        "logs": True,
        "export": True,
    },
}

_SEVERITIES = {"low", "medium", "high", "critical"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS config_global (
    id     INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    version BIGINT NOT NULL DEFAULT 1
);
ALTER TABLE config_global ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS agent_groups (
    id     TEXT PRIMARY KEY,
    name   TEXT NOT NULL DEFAULT '',
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    version BIGINT NOT NULL DEFAULT 1
);
ALTER TABLE agent_groups ADD COLUMN IF NOT EXISTS version BIGINT NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS agents (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL DEFAULT '',
    address  TEXT NOT NULL DEFAULT '',
    token    TEXT NOT NULL DEFAULT '',
    enabled  BOOLEAN NOT NULL DEFAULT TRUE,
    group_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_agents_group_id ON agents(group_id);

CREATE TABLE IF NOT EXISTS setting_changes (
    id          BIGSERIAL PRIMARY KEY,
    scope_type  TEXT NOT NULL,
    scope_id    TEXT NOT NULL DEFAULT '',
    version     BIGINT NOT NULL,
    old_value   JSONB NOT NULL DEFAULT '{}'::jsonb,
    new_value   JSONB NOT NULL DEFAULT '{}'::jsonb,
    actor       TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


class ConfigStore:
    """PostgreSQL-backed dashboard configuration store.

    Holds a single global config row (``config_global``, id=1). An in-memory
    copy is maintained for fast property-like reads; writes persist to PG
    and update the cache atomically under an asyncio lock.
    """

    def __init__(self) -> None:
        self._config: dict = copy.deepcopy(DEFAULT_CONFIG)
        self._defaults: dict = copy.deepcopy(DEFAULT_CONFIG)
        self._watcher_api_key = ""
        self._version = 1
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
        self._defaults = copy.deepcopy(merged)

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)
            row = await conn.fetchrow("SELECT config, version FROM config_global WHERE id = 1")
            if row is None:
                await conn.execute(
                    "INSERT INTO config_global (id, config, version) VALUES (1, $1::jsonb, 1)",
                    json.dumps(merged, ensure_ascii=False),
                )
                self._config = merged
                self._version = 1
            else:
                loaded = json.loads(row["config"])
                self._config = _deep_merge(copy.deepcopy(self._defaults), loaded)
                self._version = int(row["version"] or 1)

    # ── Persistence ────────────────────────────────────────────────────────

    async def _persist(self, conn: asyncpg.Connection, actor: str = "", reason: str = "") -> None:
        """Persist config and its change record in the caller's transaction."""
        cfg = self._without_secrets(self._config)

        old = await conn.fetchrow("SELECT config, version FROM config_global WHERE id=1 FOR UPDATE")
        row = await conn.fetchrow(
            "INSERT INTO config_global (id, config, version) VALUES (1, $1::jsonb, 1) "
            "ON CONFLICT (id) DO UPDATE SET config = EXCLUDED.config, "
            "version = config_global.version + 1 RETURNING version",
            json.dumps(cfg, ensure_ascii=False),
        )
        self._version = int(row["version"])
        await conn.execute(
            "INSERT INTO setting_changes "
            "(scope_type, scope_id, version, old_value, new_value, actor, reason) "
            "VALUES ('global','',$1,$2::jsonb,$3::jsonb,$4,$5)",
            self._version,
            json.dumps(
                self._without_secrets(_json_object(old["config"]) if old else {}),
                ensure_ascii=False,
            ),
            json.dumps(cfg, ensure_ascii=False), actor[:128], reason[:500],
        )

    @staticmethod
    def _without_secrets(value: dict) -> dict:
        cfg = copy.deepcopy(value or {})
        if isinstance(cfg.get("watcher"), dict):
            cfg["watcher"].pop("apiKey", None)
        notify = cfg.get("notify")
        if isinstance(notify, dict):
            if isinstance(notify.get("email"), dict):
                notify["email"].pop("password", None)
            if isinstance(notify.get("feishu"), dict):
                notify["feishu"].pop("webhook", None)
        return cfg

    async def scrub_persisted_secrets(self) -> None:
        """Remove legacy plaintext secrets from config and change snapshots."""
        pool = await get_pool()
        strip_sql = (
            "#- '{watcher,apiKey}' #- '{notify,email,password}' "
            "#- '{notify,feishu,webhook}'"
        )
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(f"UPDATE config_global SET config = config {strip_sql}")
            await conn.execute(
                f"UPDATE setting_changes SET old_value = old_value {strip_sql}, "
                f"new_value = new_value {strip_sql}"
            )

    def set_notify_secrets(self, smtp_password: str = "", feishu_webhook: str = "") -> None:
        notify = self._config.setdefault("notify", copy.deepcopy(DEFAULT_CONFIG["notify"]))
        email = notify.setdefault("email", copy.deepcopy(DEFAULT_CONFIG["notify"]["email"]))
        feishu = notify.setdefault("feishu", copy.deepcopy(DEFAULT_CONFIG["notify"]["feishu"]))
        email["password"] = str(smtp_password or "")
        feishu["webhook"] = str(feishu_webhook or "")

    async def save(self, actor: str = "", reason: str = "") -> None:
        """Atomically persist the current in-memory config and change record."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn, conn.transaction():
                await self._persist(conn, actor, reason)

    async def _reload(self, conn: asyncpg.Connection) -> None:
        """Refresh the in-memory copy from the PG row (call under lock)."""
        row = await conn.fetchrow("SELECT config, version FROM config_global WHERE id = 1")
        if row:
            self._config = _deep_merge(
                copy.deepcopy(self._defaults), json.loads(row["config"])
            )
            self._version = int(row["version"] or 1)

    # ── Accessors (sync — read from in-memory cache) ──
    @property
    def raw(self) -> dict:
        return self._config

    @property
    def version(self) -> int:
        return self._version

    def watcher(self) -> dict:
        watcher_cfg = dict(self._config.get("watcher", DEFAULT_CONFIG["watcher"]))
        watcher_cfg["timeout"] = max(
            1, min(_WATCHER_TIMEOUT_MAX_SECONDS, int(watcher_cfg.get("timeout", 10)))
        )
        watcher_cfg["apiKey"] = self._watcher_api_key
        return watcher_cfg

    def set_watcher_api_key(self, value: str) -> None:
        """Set the decrypted runtime credential without persisting it in config."""
        self._watcher_api_key = value.strip()

    def policy(self) -> dict:
        return self._config.get("policy", DEFAULT_CONFIG["policy"])

    def dlp(self) -> dict:
        return self._config.get("dlp", DEFAULT_CONFIG["dlp"])

    def ops(self) -> dict:
        return self._config.get("ops", DEFAULT_CONFIG["ops"])

    def notify(self) -> dict:
        return self._config.get("notify", DEFAULT_CONFIG["notify"])

    def masking(self) -> dict:
        return self._config.get("masking", DEFAULT_CONFIG["masking"])

    def effective_for(self, group_cfg: dict | None = None) -> dict:
        global_cfg = copy.deepcopy(self._config)
        global_cfg.setdefault("watcher", {})["apiKey"] = self._watcher_api_key
        return resolve_effective(global_cfg, group_cfg)

    # ── Mutators ───────────────────────────────────────────────────────────

    def _apply_watcher(self, w: dict) -> None:
        cur = self._config.setdefault("watcher", dict(DEFAULT_CONFIG["watcher"]))
        primary = str(w.get("model", cur.get("model", ""))).strip()
        fallback_models: list[str] = []
        for raw in (w.get("fallback_models") or []):
            name = str(raw).strip()
            if name and name != primary and name not in fallback_models:
                fallback_models.append(name)
        cur.update({
            "enabled": bool(w.get("enabled", cur.get("enabled", True))),
            "baseUrl": str(w.get("baseUrl", cur.get("baseUrl", ""))).strip(),
            "apiFormat": str(w.get("apiFormat", cur.get("apiFormat", "openai"))).strip(),
            "model": str(w.get("model", cur.get("model", ""))).strip(),
            "credential": (
                str(w.get("credential", cur.get("credential", "watcher_api_key"))).strip()
                or "watcher_api_key"
            ),
            "concurrency": max(1, min(20, int(w.get("concurrency", cur.get("concurrency", 5))))),
            "timeout": max(1, min(_WATCHER_TIMEOUT_MAX_SECONDS,
                                  int(w.get("timeout", cur.get("timeout", 10))))),
            "fallback_models": fallback_models[:5],
        })

    def _apply_notify(self, n: dict) -> None:
        """Apply the notify config patch（秘密字段按掩码保留原值）。"""
        from setting.credentials import is_masked
        cur = self._config.setdefault("notify", dict(DEFAULT_CONFIG["notify"]))
        cur["enabled"] = bool(n.get("enabled", cur.get("enabled", False)))
        cur["publicBaseUrl"] = str(n.get("publicBaseUrl", cur.get("publicBaseUrl", ""))).strip()

        email = cur.setdefault("email", dict(DEFAULT_CONFIG["notify"]["email"]))
        incoming_email = n.get("email") if isinstance(n.get("email"), dict) else {}
        email["enabled"] = bool(incoming_email.get("enabled", email.get("enabled", False)))
        for key in ("smtpHost", "username", "from"):
            if key in incoming_email:
                email[key] = str(incoming_email[key]).strip()
        if "smtpPort" in incoming_email:
            try:
                email["smtpPort"] = max(1, min(65535, int(incoming_email["smtpPort"])))
            except (TypeError, ValueError):
                pass
        if "useTls" in incoming_email:
            email["useTls"] = bool(incoming_email["useTls"])
        password = str(incoming_email.get("password", "")).strip()
        if password and not is_masked(password):
            email["password"] = password
        if isinstance(incoming_email.get("to"), list):
            email["to"] = [
                str(addr).strip() for addr in incoming_email["to"]
                if str(addr).strip()
            ][:20]

        feishu = cur.setdefault("feishu", dict(DEFAULT_CONFIG["notify"]["feishu"]))
        incoming_feishu = n.get("feishu") if isinstance(n.get("feishu"), dict) else {}
        feishu["enabled"] = bool(incoming_feishu.get("enabled", feishu.get("enabled", False)))
        webhook = str(incoming_feishu.get("webhook", "")).strip()
        if webhook and not is_masked(webhook):
            feishu["webhook"] = webhook

    async def update_watcher(self, w: dict) -> None:
        """Apply the non-secret part of an incoming Watcher config patch."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await self._reload(conn)
                    self._apply_watcher(w)
                    await self._persist(conn)

    async def update_policy(self, p: dict) -> None:
        """Apply an incoming policy config patch (validated + clamped)."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await self._reload(conn)
                    self.set_policy(p)
                    await self._persist(conn)

    async def update(self, body: dict) -> None:
        """Apply a general config patch. Top-level keys (watcher, policy, dlp,
        ops) are deep-merged into the stored config.

        For watcher/policy, prefer the dedicated ``update_watcher`` /
        ``update_policy`` methods which include validation and clamping.
        """
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await self._reload(conn)
                    _deep_merge(self._config, body)
                    await self._persist(conn)

    async def update_bundle(self, body: dict, actor: str = "", reason: str = "dashboard") -> None:
        """Validate and persist one dashboard save as a single config version."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn, conn.transaction():
                await self._reload(conn)
                watcher = body.get("watcher")
                if isinstance(watcher, dict):
                    self._apply_watcher(watcher)
                policy = body.get("policy")
                if isinstance(policy, dict):
                    self.set_policy(policy)
                dlp = body.get("dlp")
                if isinstance(dlp, dict):
                    cur_dlp = self._config.setdefault("dlp", dict(DEFAULT_CONFIG["dlp"]))
                    if "enabled" in dlp:
                        cur_dlp["enabled"] = bool(dlp["enabled"])
                    if isinstance(dlp.get("trustedHosts"), list):
                        cur_dlp["trustedHosts"] = [
                            str(host).strip().lower() for host in dlp["trustedHosts"]
                            if str(host).strip()
                        ][:500]
                ops = body.get("ops")
                if isinstance(ops, dict):
                    cur_ops = self._config.setdefault("ops", dict(DEFAULT_CONFIG["ops"]))
                    if "noViewerGraceSeconds" in ops:
                        try:
                            cur_ops["noViewerGraceSeconds"] = max(
                                0, min(300, int(ops["noViewerGraceSeconds"]))
                            )
                        except (TypeError, ValueError):
                            pass
                    if "approvalWindowSeconds" in ops:
                        try:
                            cur_ops["approvalWindowSeconds"] = max(
                                15, min(300, int(ops["approvalWindowSeconds"]))
                            )
                        except (TypeError, ValueError):
                            pass
                    if "approvalSlaSeconds" in ops:
                        try:
                            cur_ops["approvalSlaSeconds"] = max(
                                10, min(295, int(ops["approvalSlaSeconds"]))
                            )
                        except (TypeError, ValueError):
                            pass
                    if "allowlist" in ops and isinstance(ops["allowlist"], list):
                        cleaned = []
                        for entry in ops["allowlist"]:
                            if not isinstance(entry, dict):
                                continue
                            pattern = str(entry.get("pattern") or "")
                            if not pattern:
                                continue
                            cleaned.append({
                                "tool": str(entry.get("tool") or "*"),
                                "pattern": pattern,
                                "reason": str(entry.get("reason") or "")[:200],
                            })
                        cur_ops["allowlist"] = cleaned[:100]
                    if "sessionAllow" in ops:
                        cur_ops["sessionAllow"] = bool(ops["sessionAllow"])
                    if "dualReviewSeverities" in ops and isinstance(
                        ops["dualReviewSeverities"], list
                    ):
                        cur_ops["dualReviewSeverities"] = [
                            str(level).lower() for level in ops["dualReviewSeverities"]
                            if str(level).lower() in ("low", "medium", "high", "critical")
                        ]
                notify = body.get("notify")
                if isinstance(notify, dict):
                    self._apply_notify(notify)
                masking = body.get("masking")
                if isinstance(masking, dict):
                    cur_masking = self._config.setdefault(
                        "masking", dict(DEFAULT_CONFIG["masking"])
                    )
                    if "enabled" in masking:
                        cur_masking["enabled"] = bool(masking["enabled"])
                    for channel in ("broadcast", "logs", "export"):
                        if channel in masking:
                            cur_masking[channel] = bool(masking[channel])
                await self._persist(conn, actor, reason)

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
        w["timeout"] = max(
            1, min(_WATCHER_TIMEOUT_MAX_SECONDS, int(w.get("timeout", 10)))
        )
        key = self._watcher_api_key
        w["apiKey"] = f"********{key[-4:]}" if key else ""
        notify_cfg = cfg.setdefault("notify", dict(DEFAULT_CONFIG["notify"]))
        email_password = str((notify_cfg.get("email") or {}).get("password") or "")
        if email_password:
            notify_cfg["email"]["password"] = (
                f"********{email_password[-4:]}"
                if len(email_password) >= 4 else "********"
            )
        if (notify_cfg.get("feishu") or {}).get("webhook"):
            notify_cfg["feishu"]["webhook"] = "********"
        return cfg


class HostRegistry:
    """PostgreSQL-backed host (agent) registry with agent group support.

    Tables: ``agents``, ``agent_groups``. An in-memory cache is kept for
    fast reads; all mutations write through to PG.
    """

    def __init__(self) -> None:
        self._hosts: list[dict] = []
        self._groups: list[dict] = []
        self._host_tokens: dict[str, str] = {}
        self.lock = asyncio.Lock()

    # ── Lifecycle ──────────────────────────────────────────────────────────

    async def init(self) -> None:
        """Create tables and load existing data into the in-memory cache."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)
            await conn.execute(
                "INSERT INTO agent_groups (id, name, config, version) "
                "VALUES ($1, '默认组', '{}'::jsonb, 1) ON CONFLICT (id) DO NOTHING",
                DEFAULT_GROUP_ID,
            )
            await conn.execute(
                "UPDATE agents SET group_id=$1 WHERE group_id='' OR group_id IS NULL",
                DEFAULT_GROUP_ID,
            )
            await self._reload(conn)

    async def _reload(self, conn: asyncpg.Connection) -> None:
        """Refresh in-memory hosts and groups from PG (call under lock)."""
        host_rows = await conn.fetch("SELECT * FROM agents ORDER BY id")
        self._hosts = [_host_row_to_dict(r) for r in host_rows]
        for host in self._hosts:
            runtime_token = self._host_tokens.get(host["id"])
            if runtime_token is not None:
                host["token"] = runtime_token

        group_rows = await conn.fetch("SELECT * FROM agent_groups ORDER BY id")
        self._groups = [_group_row_to_dict(r) for r in group_rows]

    async def _load_one(self, conn: asyncpg.Connection, host_id: str) -> dict | None:
        """Fetch a single agent row from PG by id."""
        row = await conn.fetchrow("SELECT * FROM agents WHERE id = $1", host_id)
        return _host_row_to_dict(row) if row else None

    async def _load_one_group(self, conn: asyncpg.Connection, group_id: str) -> dict | None:
        """Fetch a single agent group row from PG by id."""
        row = await conn.fetchrow("SELECT * FROM agent_groups WHERE id=$1", group_id)
        return _group_row_to_dict(row) if row else None

    # ── Queries (sync — read from in-memory cache) ──

    def all(self) -> list[dict]:
        return list(self._hosts)

    def get(self, host_id: str) -> dict | None:
        return next((h for h in self._hosts if h["id"] == host_id), None)

    def name_exists(self, name: str) -> bool:
        return any(h["name"] == name for h in self._hosts)

    def groups(self) -> list[dict]:
        return list(self._groups)

    def get_group(self, group_id: str) -> dict | None:
        return next((g for g in self._groups if g["id"] == group_id), None)

    def group_config(self, group_id: str) -> dict:
        group = self.get_group(group_id)
        return dict(group.get("config", {})) if group else {}

    def set_runtime_token(self, host_id: str, token: str) -> None:
        value = str(token or "").strip()
        self._host_tokens[host_id] = value
        host = self.get(host_id)
        if host is not None:
            host["token"] = value

    async def scrub_persisted_tokens(self) -> None:
        """Erase legacy plaintext agent tokens after credential migration."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute("UPDATE agents SET token='' WHERE token<>''")

    async def add(self, name: str, address: str, token: str,
                  group_id: str = DEFAULT_GROUP_ID) -> dict:
        """Create a new agent, auto-generating its UUID. Returns the new dict."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                resolved_group = group_id.strip() if group_id else DEFAULT_GROUP_ID
                if await self._load_one_group(conn, resolved_group) is None:
                    resolved_group = DEFAULT_GROUP_ID
                host = {
                    "id": str(uuid.uuid4()),
                    "name": name.strip(),
                    "address": address.strip(),
                    "token": token.strip(),
                    "enabled": True,
                    "group_id": resolved_group,
                }
                self._host_tokens[host["id"]] = host["token"]
                await conn.execute(
                    "INSERT INTO agents (id, name, address, token, enabled, group_id) "
                    "VALUES ($1, $2, $3, $4, $5, $6)",
                    host["id"], host["name"], host["address"], "",
                    host["enabled"], host["group_id"],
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
                self._host_tokens.pop(host_id, None)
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
                host["token"] = self._host_tokens.get(host_id, host.get("token", ""))
                for k in self._UPDATABLE:
                    if k in patch:
                        host[k] = bool(patch[k]) if k == "enabled" else str(patch[k]).strip()
                if "group_id" in patch:
                    target_group = host["group_id"] or DEFAULT_GROUP_ID
                    if await self._load_one_group(conn, target_group) is None:
                        raise ValueError("group does not exist")
                    host["group_id"] = target_group
                await conn.execute(
                    "UPDATE agents SET name=$1, address=$2, token=$3, enabled=$4, group_id=$5 "
                    "WHERE id=$6",
                    host["name"], host["address"], "",
                    host["enabled"], host["group_id"], host_id,
                )
                self._host_tokens[host_id] = host["token"]
                await self._reload(conn)
                return host

    # ── Agent group mutations ──────────────────────────────────────────────

    async def add_group(self, name: str) -> dict:
        """Create a new agent group with an auto-generated UUID."""
        async with self.lock:
            pool = await get_pool()
            async with pool.acquire() as conn:
                group = {
                    "id": str(uuid.uuid4()), "name": name.strip(),
                    "config": {}, "version": 1,
                }
                await conn.execute(
                    "INSERT INTO agent_groups (id,name,config,version) VALUES ($1,$2,$3::jsonb,1)",
                    group["id"], group["name"], json.dumps(group["config"], ensure_ascii=False),
                )
                await self._reload(conn)
                return self.get_group(group["id"]) or group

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
                    group["config"] = sanitize_group_config(patch["config"])
                row = await conn.fetchrow(
                    "UPDATE agent_groups SET name=$1,config=$2::jsonb,version=version+1 "
                    "WHERE id=$3 RETURNING version",
                    group["name"], json.dumps(group["config"], ensure_ascii=False),
                    group_id,
                )
                group["version"] = int(row["version"])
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
                if group_id == DEFAULT_GROUP_ID:
                    raise ValueError("default group cannot be deleted")
                in_use = await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM agents WHERE group_id=$1)", group_id
                )
                if in_use:
                    raise ValueError("non-empty group cannot be deleted")
                await conn.execute("DELETE FROM agent_groups WHERE id = $1", group_id)
                await self._reload(conn)
                return group


# ── Helpers ─────────────────────────────────────────────────────────────────

def _host_row_to_dict(row: asyncpg.Record) -> dict:
    """Convert a PG agents row to a dict matching the HostRegistry shape."""
    return {
        "id": row["id"],
        "name": row["name"],
        "address": row["address"],
        "token": row["token"],
        "enabled": bool(row["enabled"]),
        "group_id": row["group_id"] or "",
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
        "version": int(row["version"] or 1),
    }


def _json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            loaded = json.loads(value)
            return loaded if isinstance(loaded, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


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
