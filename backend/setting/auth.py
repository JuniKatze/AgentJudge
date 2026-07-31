"""Single-administrator authentication and revocable browser sessions."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from store.pg import get_pool


SESSION_TTL_SECONDS = 12 * 60 * 60
_USERNAME_RE = re.compile(r"^[^\x00-\x1f\x7f]{2,40}$")
_PASSWORD_MIN_LENGTH = 8
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_user (
    id SMALLINT PRIMARY KEY CHECK (id = 1), username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, avatar_mime TEXT NOT NULL DEFAULT '',
    avatar_data BYTEA, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS admin_sessions (
    session_id UUID PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expires_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), revoked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_admin_sessions_active
    ON admin_sessions (token_hash, expires_at) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS auth_events (
    id BIGSERIAL PRIMARY KEY, event TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '', remote_addr TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def validate_username(value: str) -> str:
    username = str(value or "").strip()
    if not _USERNAME_RE.fullmatch(username):
        raise ValueError("用户名需要 2–40 个可见字符")
    return username


def validate_password(value: str) -> str:
    password = str(value or "")
    if len(password) < _PASSWORD_MIN_LENGTH:
        raise ValueError(f"密码至少需要 {_PASSWORD_MIN_LENGTH} 个字符")
    if len(password) > 256:
        raise ValueError("密码不能超过 256 个字符")
    return password


def _password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N,
                             r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N, _SCRYPT_R, _SCRYPT_P,
        base64.urlsafe_b64encode(salt).decode(),
        base64.urlsafe_b64encode(derived).decode(),
    )


def _password_verify(password: str, encoded: str) -> bool:
    try:
        kind, n, r, p, salt_text, expected_text = encoded.split("$", 5)
        if kind != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_text.encode())
        expected = base64.urlsafe_b64decode(expected_text.encode())
        actual = hashlib.scrypt(password.encode(), salt=salt, n=int(n), r=int(r),
                                p=int(p), dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthStore:
    def __init__(self, session_ttl_seconds: int = SESSION_TTL_SECONDS) -> None:
        self._session_ttl = max(300, int(session_ttl_seconds))
        self._dummy_hash = _password_hash(secrets.token_urlsafe(24))

    async def init(self) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_SCHEMA)
            await conn.execute(
                "DELETE FROM admin_sessions WHERE expires_at < NOW() - INTERVAL '1 day'"
            )

    async def is_initialized(self) -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            return bool(await conn.fetchval("SELECT EXISTS(SELECT 1 FROM admin_user WHERE id=1)"))

    async def initialize(self, username: str, password: str) -> bool:
        username, password = validate_username(username), validate_password(password)
        encoded = await asyncio.to_thread(_password_hash, password)
        pool = await get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(61824731)")
            if await conn.fetchval("SELECT EXISTS(SELECT 1 FROM admin_user WHERE id=1)"):
                return False
            await conn.execute(
                "INSERT INTO admin_user (id,username,password_hash) VALUES (1,$1,$2)",
                username, encoded,
            )
        return True

    async def bootstrap_from_environment(self) -> str:
        if await self.is_initialized():
            return ""
        password = (os.environ.get("AGENTJUDGE_ADMIN_PASSWORD")
                    or os.environ.get("AGENTJUDGE_DASHBOARD_TOKEN", "")).strip()
        if not password:
            return ""
        username = os.environ.get("AGENTJUDGE_ADMIN_USERNAME", "admin").strip() or "admin"
        return username if await self.initialize(username, password) else ""

    @staticmethod
    def _public_user(row: dict) -> dict:
        updated = row.get("updated_at")
        return {
            "username": str(row.get("username") or ""),
            "hasAvatar": bool(row.get("avatar_data")),
            "avatarVersion": updated.isoformat() if isinstance(updated, datetime) else str(updated or ""),
        }

    async def authenticate(self, username: str, password: str) -> dict | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM admin_user WHERE id=1 AND username=$1", str(username or "").strip())
        encoded = row["password_hash"] if row else self._dummy_hash
        valid = await asyncio.to_thread(_password_verify, str(password or ""), encoded)
        return self._public_user(dict(row)) if row and valid else None

    async def create_session(self) -> tuple[str, dict]:
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(seconds=self._session_ttl)
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "INSERT INTO admin_sessions (session_id,token_hash,expires_at) "
                "VALUES (gen_random_uuid(),$1,$2) RETURNING session_id,expires_at",
                _token_hash(token), expires,
            )
        return token, {"sessionId": str(row["session_id"]), "expiresAt": row["expires_at"].isoformat()}

    async def session(self, token: str, touch: bool = True) -> dict | None:
        if not token:
            return None
        token_hash = _token_hash(token)
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT s.session_id,s.expires_at,u.* FROM admin_sessions s "
                "JOIN admin_user u ON u.id=1 WHERE s.token_hash=$1 AND s.revoked_at IS NULL "
                "AND s.expires_at>NOW()", token_hash,
            )
            if row and touch:
                await conn.execute("UPDATE admin_sessions SET last_seen_at=NOW() WHERE token_hash=$1", token_hash)
        if not row:
            return None
        return {**self._public_user(dict(row)), "sessionId": str(row["session_id"]),
                "expiresAt": row["expires_at"].isoformat(), "tokenHash": token_hash}

    async def revoke(self, token: str) -> str:
        if not token:
            return ""
        pool = await get_pool()
        async with pool.acquire() as conn:
            session_id = await conn.fetchval(
                "UPDATE admin_sessions SET revoked_at=NOW() WHERE token_hash=$1 "
                "AND revoked_at IS NULL RETURNING session_id", _token_hash(token),
            )
        return str(session_id or "")

    async def profile(self) -> dict | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM admin_user WHERE id=1")
        return self._public_user(dict(row)) if row else None

    async def avatar(self) -> tuple[bytes, str, str] | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT avatar_data,avatar_mime,updated_at FROM admin_user WHERE id=1")
        if not row or not row["avatar_data"]:
            return None
        return bytes(row["avatar_data"]), row["avatar_mime"], row["updated_at"].isoformat()

    async def update_profile(self, username: str, avatar_data: bytes | None = None,
                             avatar_mime: str = "", remove_avatar: bool = False) -> dict:
        username = validate_username(username)
        pool = await get_pool()
        async with pool.acquire() as conn:
            if remove_avatar:
                await conn.execute("UPDATE admin_user SET username=$1,avatar_data=NULL,avatar_mime='',updated_at=NOW() WHERE id=1", username)
            elif avatar_data is not None:
                await conn.execute("UPDATE admin_user SET username=$1,avatar_data=$2,avatar_mime=$3,updated_at=NOW() WHERE id=1", username, avatar_data, avatar_mime)
            else:
                await conn.execute("UPDATE admin_user SET username=$1,updated_at=NOW() WHERE id=1", username)
        return (await self.profile()) or {}

    async def change_password(self, token: str, current_password: str, new_password: str) -> bool:
        profile = await self.profile()
        if not profile or not await self.authenticate(profile["username"], current_password):
            return False
        encoded = await asyncio.to_thread(_password_hash, validate_password(new_password))
        pool = await get_pool()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("UPDATE admin_user SET password_hash=$1,updated_at=NOW() WHERE id=1", encoded)
            await conn.execute(
                "UPDATE admin_sessions SET revoked_at=NOW() WHERE token_hash<>$1 AND revoked_at IS NULL",
                _token_hash(token),
            )
        return True

    async def record_event(self, event: str, username: str = "", remote_addr: str = "",
                           detail: str = "", **_ignored) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO auth_events (event,username,remote_addr,detail) VALUES ($1,$2,$3,$4)",
                event, username, remote_addr, detail[:500],
            )
