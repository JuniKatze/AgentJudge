"""Encrypted system credential storage.

Credential ciphertext and rotation metadata live in PostgreSQL.  The envelope
master key is kept separately in a mode-0600 file (or an explicitly mounted
secret file in production), so a database dump alone cannot reveal API keys.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from store.pg import get_pool, require_tables


_BACKEND_DIR = Path(__file__).resolve().parents[1]
def _master_key_file() -> tuple[Path, bool]:
    explicit = os.environ.get("AGENTJUDGE_CREDENTIAL_MASTER_KEY_FILE", "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_absolute():
            path = _BACKEND_DIR / path
        return path, False

    configured_data_dir = os.environ.get("AGENTJUDGE_DATA_DIR", "").strip()
    data_dir = Path(configured_data_dir).expanduser() if configured_data_dir else _BACKEND_DIR / "data"
    if not data_dir.is_absolute():
        data_dir = _BACKEND_DIR / data_dir
    return data_dir / "secrets" / "credentials.master.key", True


def _load_or_create_master_key() -> bytes:
    path, may_create = _master_key_file()
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise RuntimeError(f"credential master key permissions must be 0600: {path}")
        key = path.read_bytes().strip()
        Fernet(key)  # validate before accepting the file
        return key
    if not may_create:
        raise RuntimeError(f"credential master key file does not exist: {path}")

    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _load_or_create_master_key()
    with os.fdopen(fd, "wb") as stream:
        stream.write(key)
    return key


def is_masked(value: str) -> bool:
    return value.count("*") >= 3 or value.startswith("••••")


class CredentialStore:
    def __init__(self) -> None:
        self._fernet: Fernet | None = None

    async def init(self) -> None:
        self._fernet = Fernet(_load_or_create_master_key())
        await require_tables("system_credentials", "credential_changes")

    def _cipher(self) -> Fernet:
        if self._fernet is None:
            raise RuntimeError("credential store is not initialized")
        return self._fernet

    async def get(self, name: str) -> str:
        pool = await get_pool()
        async with pool.acquire() as conn:
            value = await conn.fetchval(
                "SELECT ciphertext FROM system_credentials "
                "WHERE name=$1 AND status='active'", name,
            )
        if value is None:
            return ""
        try:
            return self._cipher().decrypt(bytes(value)).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise RuntimeError(f"credential decryption failed: {name}") from exc

    async def set_many_on_connection(
        self, conn, secrets: dict[str, str], actor: str = "system",
    ) -> dict[str, dict]:
        """Rotate credentials on an existing transaction connection."""
        results: dict[str, dict] = {}
        for name, secret in secrets.items():
            value = str(secret or "").strip()
            if not value:
                raise ValueError("credential must not be empty")
            ciphertext = self._cipher().encrypt(value.encode("utf-8"))
            last_four = value[-4:] if len(value) >= 4 else value
            row = await conn.fetchrow(
                "INSERT INTO system_credentials "
                "(name,ciphertext,last_four,version,rotated_by) VALUES ($1,$2,$3,1,$4) "
                "ON CONFLICT (name) DO UPDATE SET ciphertext=EXCLUDED.ciphertext, "
                "last_four=EXCLUDED.last_four, version=system_credentials.version+1, "
                "status='active', rotated_by=EXCLUDED.rotated_by, updated_at=NOW() "
                "RETURNING version,last_four,status,updated_at",
                name, ciphertext, last_four, actor,
            )
            await conn.execute(
                "INSERT INTO credential_changes (name,action,version,last_four,actor) "
                "VALUES ($1,'rotate',$2,$3,$4)",
                name, int(row["version"]), last_four, actor,
            )
            results[name] = self._metadata_row(row)
        return results

    async def set(self, name: str, secret: str, actor: str = "system") -> dict:
        value = secret.strip()
        if not value:
            raise ValueError("credential must not be empty")
        pool = await get_pool()
        async with pool.acquire() as conn, conn.transaction():
            rows = await self.set_many_on_connection(conn, {name: value}, actor)
        return rows[name]

    async def metadata(self, name: str) -> dict:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT version,last_four,status,updated_at "
                "FROM system_credentials WHERE name=$1", name,
            )
        if row is None:
            return {"configured": False, "status": "missing", "lastFour": "", "version": 0, "updatedAt": ""}
        return self._metadata_row(row)

    async def list_metadata(self) -> list[dict]:
        """列出全部凭据名与元数据（不含明文）。"""
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT name FROM system_credentials ORDER BY name"
            )
        result = []
        for row in rows:
            meta = await self.metadata(row["name"])
            meta["name"] = row["name"]
            result.append(meta)
        return result

    async def revoke(self, name: str, actor: str = "system") -> dict:
        """Revoke a credential without deleting its rotation history.

        Ciphertext remains encrypted for audit continuity, but ``get`` stops
        returning it immediately. A later ``set`` reactivates the same logical
        credential at the next version.
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "UPDATE system_credentials SET status='revoked', version=version+1, "
                    "rotated_by=$2, updated_at=NOW() "
                    "WHERE name=$1 AND status!='revoked' "
                    "RETURNING version,last_four,status,updated_at",
                    name, actor,
                )
                if row is None:
                    existing = await conn.fetchrow(
                        "SELECT version,last_four,status,updated_at "
                        "FROM system_credentials WHERE name=$1", name,
                    )
                    if existing is None:
                        return {"configured": False, "status": "missing", "lastFour": "", "version": 0, "updatedAt": ""}
                    return self._metadata_row(existing)
                await conn.execute(
                    "INSERT INTO credential_changes (name,action,version,last_four,actor) "
                    "VALUES ($1,'revoke',$2,$3,$4)",
                    name, int(row["version"]), row["last_four"] or "", actor,
                )
        return self._metadata_row(row)

    @staticmethod
    def _metadata_row(row) -> dict:
        updated = row["updated_at"]
        return {
            "configured": (row.get("status") or "active") == "active",
            "status": row.get("status") or "active",
            "lastFour": row["last_four"] or "",
            "version": int(row["version"] or 1),
            "updatedAt": updated.isoformat() if isinstance(updated, datetime) else str(updated or ""),
        }

    async def masked_value(self, name: str) -> str:
        meta = await self.metadata(name)
        return f"********{meta['lastFour']}" if meta["configured"] else ""
