"""外部密钥适配（DESIGN 14.3 第 1 项）：HashiCorp Vault KV v2 只读解析。

通过环境变量启用：
  AGENTJUDGE_VAULT_ADDR   Vault 地址（如 https://vault.example.com）
  AGENTJUDGE_VAULT_TOKEN  Vault Token
  AGENTJUDGE_VAULT_PATH   KV v2 挂载路径（默认 secret/data）

按凭据名取 ``data.data.value`` / ``password`` / ``api_key`` 字段；
未配置或失败一律返回 None，由调用方回退到凭据库/环境变量。
"""

from __future__ import annotations

import os


def _configured() -> tuple[str, str, str]:
    addr = os.environ.get("AGENTJUDGE_VAULT_ADDR", "").strip().rstrip("/")
    token = os.environ.get("AGENTJUDGE_VAULT_TOKEN", "").strip()
    path = os.environ.get("AGENTJUDGE_VAULT_PATH", "secret/data").strip().strip("/")
    return addr, token, path


async def resolve_vault_secret(name: str) -> str | None:
    addr, token, path = _configured()
    if not (addr and token and name):
        return None
    try:
        import httpx
        async with httpx.AsyncClient(timeout=8.0) as client:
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
