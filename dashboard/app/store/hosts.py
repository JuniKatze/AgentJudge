"""Registered-host persistence and CRUD.

Replaces the module-global `_hosts` / `_hosts_lock` and the
`load_hosts` / `save_hosts` helpers. The async lock is exposed so the HTTP
layer can keep the exact read-modify-write critical sections it had before.
"""

import asyncio
import copy
import json
import uuid
from pathlib import Path


class HostRegistry:
    def __init__(self, path: Path):
        self._path = path
        self._hosts: list[dict] = []
        self.lock = asyncio.Lock()

    # ── Persistence ──
    def load(self) -> list[dict]:
        """Load hosts from disk into memory and return them."""
        self._hosts = self.read_disk()
        return self._hosts

    def read_disk(self) -> list[dict]:
        """Parse the hosts file fresh without touching in-memory state."""
        if not self._path.exists():
            return []
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save(self) -> None:
        self._path.write_text(json.dumps(self._hosts, indent=2, ensure_ascii=False), encoding="utf-8")

    # ── Queries ──
    def all(self) -> list[dict]:
        return self._hosts

    def get(self, host_id: str) -> dict | None:
        return next((h for h in self._hosts if h["id"] == host_id), None)

    def name_exists(self, name: str) -> bool:
        return any(h["name"] == name for h in self._hosts)

    # ── Mutations (callers hold `self.lock`) ──
    def add(self, name: str, address: str, token: str) -> dict:
        host = {"id": str(uuid.uuid4()), "name": name, "address": address, "token": token, "enabled": True}
        self._hosts.append(host)
        self._save()
        return host

    def set_enabled(self, host_id: str, enabled: bool) -> dict | None:
        """Persist a host's desired connection state. The pipeline only dials
        ``enabled`` hosts, so disabling one stops the reconnect attempts."""
        host = self.get(host_id)
        if host is None:
            return None
        host["enabled"] = bool(enabled)
        self._save()
        return host

    def remove(self, host_id: str) -> dict | None:
        target = self.get(host_id)
        if not target:
            return None
        self._hosts[:] = [h for h in self._hosts if h["id"] != host_id]
        self._save()
        return target

    _UPDATABLE = ("name", "address", "token", "enabled")

    def update(self, host_id: str, patch: dict) -> dict | None:
        host = self.get(host_id)
        if host is None:
            return None
        for k in self._UPDATABLE:
            if k in patch:
                host[k] = bool(patch[k]) if k == "enabled" else str(patch[k]).strip()
        self._save()
        return host

    def set_host_config(self, host_id: str, override: dict) -> dict | None:
        host = self.get(host_id)
        if host is None:
            return None
        if override:
            host["config"] = copy.deepcopy(override)
        else:
            host.pop("config", None)
        self._save()
        return host

    def host_config(self, host_id: str) -> dict:
        host = self.get(host_id)
        return dict(host.get("config", {})) if host else {}
