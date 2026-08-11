"""外部密钥适配:HashiCorp Vault KV v2 只读解析。

通过环境变量启用:AGENTJUDGE_VAULT_ADDR / AGENTJUDGE_VAULT_TOKEN /
AGENTJUDGE_VAULT_PATH(KV v2 挂载路径,默认 secret/data)。
按凭据名取 ``data.data.value`` / ``password`` / ``api_key`` 字段;
未配置或失败一律返回 None,由调用方回退到凭据库/环境变量。
"""

from __future__ import annotations

import os
import ipaddress
from urllib.parse import urlsplit
from time_budget import VAULT_TIMEOUT_S


def _configured() -> tuple[str, str, str]:
    addr = os.environ.get("AGENTJUDGE_VAULT_ADDR", "").strip().rstrip("/")
    token = os.environ.get("AGENTJUDGE_VAULT_TOKEN", "").strip()
    path = os.environ.get("AGENTJUDGE_VAULT_PATH", "secret/data").strip().strip("/")
    return addr, token, path


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _loopback_host(hostname: str) -> bool:
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def vault_configuration_status() -> dict:
    """Return a startup-safe, token-free Vault transport self-check."""
    addr, token, path = _configured()
    configured = bool(addr or token)
    if not configured:
        return {"configured": False, "ok": True, "detail": "disabled"}
    if not addr or not token:
        return {
            "configured": True, "ok": False,
            "detail": "AGENTJUDGE_VAULT_ADDR and AGENTJUDGE_VAULT_TOKEN must be set together",
        }
    try:
        parsed = urlsplit(addr)
        _ = parsed.port
    except ValueError as exc:
        return {"configured": True, "ok": False, "detail": f"invalid Vault address: {exc}"}
    if (
        not parsed.hostname or parsed.username is not None or parsed.password is not None
        or parsed.query or parsed.fragment
    ):
        return {"configured": True, "ok": False, "detail": "invalid Vault address"}
    insecure_loopback = (
        parsed.scheme == "http"
        and _loopback_host(parsed.hostname)
        and _flag("AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK")
    )
    if parsed.scheme != "https" and not insecure_loopback:
        return {
            "configured": True, "ok": False,
            "detail": "Vault requires HTTPS; HTTP is allowed only for explicit loopback development",
        }
    if not path:
        return {"configured": True, "ok": False, "detail": "Vault KV path is empty"}
    return {
        "configured": True, "ok": True,
        "detail": "HTTPS" if parsed.scheme == "https" else "insecure loopback development override",
        "scheme": parsed.scheme,
        "host": parsed.hostname,
    }


async def resolve_vault_secret(name: str) -> str | None:
    addr, token, path = _configured()
    if not (addr and token and name):
        return None
    if not vault_configuration_status()["ok"]:
        return None
    try:
        import httpx
        async with httpx.AsyncClient(timeout=VAULT_TIMEOUT_S) as client:
            response = await client.get(
                f"{addr}/v1/{path}/{name}",
                headers={"X-Vault-Token": token},
            )
            response.raise_for_status()
            data = response.json().get("data", {}).get("data", {})
            for key in ("value", "password", "api_key", "apiKey", "token"):
                if key in data:
                    return str(data[key])
    except Exception:
        return None
    return None
