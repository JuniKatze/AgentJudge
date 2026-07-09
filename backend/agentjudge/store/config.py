"""Dashboard configuration persistence.

Replaces the module-global `_config` / `_config_lock` and the
`_load_config` / `_save_config` / `_get_watcher_config` helpers.
"""

import asyncio
import copy
import json
import os
from pathlib import Path

from ..engine.policy import DEFAULT_POLICY
from .resolve import resolve_effective

DEFAULT_CONFIG = {
    "watcher": {
        "enabled": False,
        "baseUrl": "https://api.deepseek.com",
        "apiKey": "",
        "apiFormat": "openai",
        # deepseek-chat / deepseek-reasoner deprecate 2026-07-24; v4-pro is current.
        "model": "deepseek-v4-pro",
        "concurrency": 5,
        # Hard cap per watcher LLM call (seconds). A heavy reasoning model can
        # take minutes/call; without this the card would freeze at 研判中.
        "timeout": 30,
    },
    "policy": dict(DEFAULT_POLICY),
    "dlp": {
        "enabled": True,
        # External hosts that legitimate tool calls may send data to (allowlist —
        # prevents over-defense on normal API usage).
        "trustedHosts": [
            "api.github.com", "raw.githubusercontent.com", "github.com",
            "api.openai.com", "api.anthropic.com", "api.deepseek.com",
            "pypi.org", "files.pythonhosted.org",
        ],
    },
    "ops": {
        # Grace before pending asks are auto-denied once the last viewer leaves —
        # so briefly closing a tab doesn't fail-close everything.
        "noViewerGraceSeconds": 20,
    },
}

_SEVERITIES = {"low", "medium", "high", "critical"}

# Environment variables (loaded from data/.env) are for SECRETS only
# (API key). Non-secret watcher config is managed via the UI + config.json.
_ENV_PREFIX = "AGENTJUDGE_WATCHER_"
_ENV_PREFIX_OLD = "SUPERVISION_WATCHER_"         # backward compat, remove after v2
_POLICY_ENV_PREFIX = "AGENTJUDGE_POLICY_"
_POLICY_ENV_PREFIX_OLD = "SUPERVISION_POLICY_"    # backward compat, remove after v2


def _env_get(key_suffix: str) -> str | None:
    """Read env var: new name first, old name as fallback for backward compat."""
    v = os.environ.get(_ENV_PREFIX + key_suffix)
    if v is not None:
        return v
    return os.environ.get(_ENV_PREFIX_OLD + key_suffix)


def _policy_env_get(key_suffix: str) -> str | None:
    v = os.environ.get(_POLICY_ENV_PREFIX + key_suffix)
    if v is not None:
        return v
    return os.environ.get(_POLICY_ENV_PREFIX_OLD + key_suffix)


def _as_bool(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _apply_env_watcher(w: dict) -> None:
    """Overlay watcher API key from environment variables.

    Only the API key (a secret) is sourced from the environment. All other
    watcher settings (model, baseUrl, enabled, concurrency, etc.) are managed
    via the dashboard UI and persisted to config.json.
    """
    api_key = _env_get("API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if api_key and api_key.strip():
        w["apiKey"] = api_key.strip()


def _apply_env_policy(p: dict) -> None:
    """Overlay policy thresholds from environment variables (takes precedence)."""
    v = _policy_env_get("MAX_AUTO_ALLOW_SEVERITY")
    if v:
        v = v.strip().lower()
        if v in _SEVERITIES:
            p["maxAutoAllowSeverity"] = v
    v = _policy_env_get("MIN_ALLOW_CONFIDENCE")
    if v:
        try:
            p["minAllowConfidence"] = max(0.0, min(1.0, float(v.strip())))
        except ValueError:
            pass
    v = _policy_env_get("FALLBACK_ACTION")
    if v:
        v = v.strip().lower()
        if v in ("allow", "ask", "deny"):
            p["fallbackAction"] = v
    v = _policy_env_get("DENY_DOWNGRADE")
    if v:
        p["denyDowngrade"] = _as_bool(v.strip())
    v = _policy_env_get("DENY_DOWNGRADE_BELOW")
    if v:
        try:
            p["denyDowngradeBelow"] = max(0.0, min(1.0, float(v.strip())))
        except ValueError:
            pass


class ConfigStore:
    """Owns the on-disk config file and the in-memory config dict."""

    def __init__(self, path: Path, env_path: Path | None = None):
        self._path = path
        self._env_path = env_path
        self._config: dict = copy.deepcopy(DEFAULT_CONFIG)
        self.lock = asyncio.Lock()

    def load(self) -> dict:
        merged = copy.deepcopy(DEFAULT_CONFIG)
        # 1) config.json overlay — runtime / Settings-UI overrides (secret-free)
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(raw.get("watcher"), dict):
                    merged["watcher"].update(raw["watcher"])
                if isinstance(raw.get("policy"), dict):
                    merged["policy"].update(raw["policy"])
                if isinstance(raw.get("dlp"), dict):
                    merged["dlp"].update(raw["dlp"])
                if isinstance(raw.get("ops"), dict):
                    merged["ops"].update(raw["ops"])
            except Exception:
                pass
        # 2) environment overlay — secrets only (API key from .env)
                set_key(str(self._env_path), "AGENTJUDGE_WATCHER_API_KEY", api_key)
        _apply_env_policy(merged["policy"])
        self._config = merged
        return self._config

    def save(self) -> None:
        # Non-secret config → config.json (secret-free)
        cfg = copy.deepcopy(self._config)
        if isinstance(cfg.get("watcher"), dict):
            cfg["watcher"].pop("apiKey", None)
        self._path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        # API key (secret) → .env
        api_key = self._config.get("watcher", {}).get("apiKey", "")
        if api_key and self._env_path:
            try:
                from dotenv import set_key
                set_key(str(self._env_path), "SUPERVISION_WATCHER_API_KEY", api_key)
            except Exception:
                pass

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

    def update_policy(self, p: dict) -> None:
        """Apply an incoming policy config patch (validated + clamped)."""
        cur = self._config.setdefault("policy", dict(DEFAULT_POLICY))
        if str(p.get("maxAutoAllowSeverity", "")).lower() in _SEVERITIES:
            cur["maxAutoAllowSeverity"] = str(p["maxAutoAllowSeverity"]).lower()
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
        if "denyDowngrade" in p:
            cur["denyDowngrade"] = bool(p["denyDowngrade"])

    def update_watcher(self, w: dict) -> None:
        """Apply an incoming watcher config patch (mirrors handle_put_config)."""
        # Mask handling: if apiKey is masked, keep existing
        if w.get("apiKey", "").count("*") > 2:
            w["apiKey"] = self._config.get("watcher", {}).get("apiKey", "")
        self._config["watcher"].update({
            "enabled": bool(w.get("enabled", True)),
            "baseUrl": str(w.get("baseUrl", "")).strip(),
            "apiKey": str(w.get("apiKey", "")).strip(),
            "apiFormat": w.get("apiFormat", "openai"),
            "model": str(w.get("model", "")).strip(),
            "concurrency": max(1, min(20, int(w.get("concurrency", 5)))),
        })

    def masked(self) -> dict:
        """Return a deep copy of the config with apiKey masked."""
        cfg = json.loads(json.dumps(self._config))
        w = cfg.get("watcher", {})
        key = w.get("apiKey", "")
        if key:
            w["apiKey"] = key[:4] + "***" + key[-4:] if len(key) > 8 else "***"
        return cfg

    def effective_for(self, override: dict | None) -> dict:
        return resolve_effective(self._config, override)

    def resolve_api_key(self, provided: str) -> str:
        """If the provided key is masked, fall back to the stored key."""
        if provided.count("*") > 2:
            return self._config.get("watcher", {}).get("apiKey", "")
        return provided
