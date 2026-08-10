"""企业 SSO 适配。

- OIDC:授权码流程(authorize → callback 换 code → 校验 id_token 签名/iss/aud/exp
  → 按邮箱映射角色 → 自动开立本地账户并颁发会话)。
- LDAP:绑定认证(用户 DN 模板),按 DN 名单映射 admin/auditor(两角色模型)。
全部通过环境变量启用,未配置时完全关闭,不影响本地登录。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
import urllib.parse

import httpx
from time_budget import SSO_HTTP_TIMEOUT_S, SSO_LISTENER_TIMEOUT_S

_logger = logging.getLogger("setting.sso")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _emails(name: str) -> set[str]:
    return {item.strip().lower() for item in _env(name).split(",") if item.strip()}


# ── OIDC ──────────────────────────────────────────────────────────────────────

def oidc_enabled() -> bool:
    # OIDC 授权码与 client_secret 必须经 TLS 传输;明文 http:// 一律禁用。
    issuer = _env("AGENTJUDGE_OIDC_ISSUER")
    if issuer and not issuer.startswith("https://"):
        _logger.warning(
            "AGENTJUDGE_OIDC_ISSUER 必须以 https:// 开头,已禁用 OIDC "
            "(client_secret 与授权码不允许明文传输)"
        )
        return False
    return bool(issuer and _env("AGENTJUDGE_OIDC_CLIENT_ID"))


async def _oidc_discovery() -> dict | None:
    issuer = _env("AGENTJUDGE_OIDC_ISSUER").rstrip("/")
    if not issuer:
        return None
    if not issuer.startswith("https://"):
        _logger.warning("OIDC issuer 非 https,拒绝拉取 discovery")
        return None
    try:
        async with httpx.AsyncClient(
            timeout=SSO_HTTP_TIMEOUT_S, follow_redirects=True, verify=True
        ) as client:
            response = await client.get(f"{issuer}/.well-known/openid-configuration")
            response.raise_for_status()
            return response.json()
    except Exception:
        return None


async def build_authorize_url(state: str, nonce: str = "") -> str | None:
    discovery = await _oidc_discovery()
    if not discovery:
        return None
    params = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": _env("AGENTJUDGE_OIDC_CLIENT_ID"),
        "redirect_uri": _env("AGENTJUDGE_OIDC_REDIRECT_URI"),
        "scope": _env("AGENTJUDGE_OIDC_SCOPES", "openid profile email"),
        "state": state,
        "nonce": nonce,
    })
    return f"{discovery['authorization_endpoint']}?{params}"


async def exchange_and_verify(code: str, state: str, expected_state: str,
                              expected_nonce: str = ""
                              ) -> tuple[str, dict] | None:
    """换 code 得 id_token，验签后返回 (subject, claims)。失败返回 None。"""
    if state != expected_state:
        return None
    discovery = await _oidc_discovery()
    if not discovery:
        return None
    async with httpx.AsyncClient(timeout=SSO_HTTP_TIMEOUT_S, verify=True) as client:
        token_response = await client.post(discovery["token_endpoint"], data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _env("AGENTJUDGE_OIDC_REDIRECT_URI"),
            "client_id": _env("AGENTJUDGE_OIDC_CLIENT_ID"),
            "client_secret": _env("AGENTJUDGE_OIDC_CLIENT_SECRET"),
        })
        token_response.raise_for_status()
        tokens = token_response.json()
        id_token = tokens.get("id_token", "")
        if not id_token:
            return None
        jwks_response = await client.get(discovery["jwks_uri"])
        jwks_response.raise_for_status()
        jwks = jwks_response.json()
    claims = verify_id_token(
        id_token,
        issuer=_env("AGENTJUDGE_OIDC_ISSUER").rstrip("/"),
        audience=_env("AGENTJUDGE_OIDC_CLIENT_ID"),
        jwks=jwks,
    )
    if claims is None:
        return None
    if expected_nonce and claims.get("nonce") != expected_nonce:
        return None
    return _subject_of(claims), claims


def _b64url_decode(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded)


def verify_id_token(token: str, issuer: str, audience: str,
                    jwks: dict) -> dict | None:
    """校验 RS256 id_token：签名、iss、aud、exp。失败返回 None。"""
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(signature_b64)
    except Exception:
        return None

    if header.get("alg") != "RS256":
        return None
    kid = header.get("kid", "")
    key = None
    for entry in jwks.get("keys", []):
        if not kid or entry.get("kid") == kid:
            key = entry
            break
    if not key or key.get("kty") != "RSA":
        return None
    try:
        from cryptography.hazmat.primitives.asymmetric import rsa, padding
        from cryptography.hazmat.primitives import hashes
        public = rsa.RSAPublicNumbers(
            int.from_bytes(_b64url_decode(key["e"]), "big"),
            int.from_bytes(_b64url_decode(key["n"]), "big"),
        ).public_key()
        message = f"{header_b64}.{payload_b64}".encode()
        public.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        return None

    now = int(time.time())
    if payload.get("iss") != issuer:
        return None
    token_audience = payload.get("aud")
    if isinstance(token_audience, str):
        audience_ok = token_audience == audience
    elif isinstance(token_audience, list):
        audience_ok = audience in token_audience
        if audience_ok and len(token_audience) > 1:
            audience_ok = payload.get("azp") == audience
    else:
        audience_ok = False
    if not audience_ok:
        return None
    if int(payload.get("exp", 0)) <= now:
        return None
    return payload


def _subject_of(claims: dict) -> str:
    return str(
        claims.get("preferred_username")
        or claims.get("email")
        or claims.get("sub") or "sso-user"
    )[:40]


def oidc_role_for(claims: dict) -> str:
    email = str(claims.get("email") or "").lower()
    if email in _emails("AGENTJUDGE_OIDC_ADMIN_EMAILS"):
        return "admin"
    return "auditor"


# ── LDAP ──────────────────────────────────────────────────────────────────────

def ldap_enabled() -> bool:
    # LDAP 绑定口令不允许明文传输;只接受 ldaps://。
    url = _env("AGENTJUDGE_LDAP_URL")
    if url and not url.startswith("ldaps://"):
        _logger.warning(
            "AGENTJUDGE_LDAP_URL 必须以 ldaps:// 开头,已禁用 LDAP "
            "(绑定口令不允许明文传输)"
        )
        return False
    return bool(url and _env("AGENTJUDGE_LDAP_BASE_DN"))


def authenticate_ldap(username: str, password: str) -> dict | None:
    """LDAP 绑定认证；返回 {username, dn, role} 或 None。"""
    if not (ldap_enabled() and username and password):
        return None
    try:
        import ssl
        from ldap3 import Connection, Server, Tls
        template = _env("AGENTJUDGE_LDAP_BIND_TEMPLATE",
                        "uid={username},{base_dn}")
        base_dn = _env("AGENTJUDGE_LDAP_BASE_DN")
        user_dn = template.format(username=username, base_dn=base_dn)
        ldap_url = _env("AGENTJUDGE_LDAP_URL")
        # ldaps:// 必须校验证书,防止 MITM 冒充目录服务器窃取绑定口令。
        server = Server(
            ldap_url,
            tls=Tls(validate=ssl.CERT_REQUIRED),
        )
        conn = Connection(server, user=user_dn, password=password,
                          receive_timeout=SSO_LISTENER_TIMEOUT_S, auto_bind=True)
        conn.unbind()
    except Exception:
        return None
    admin_dns = {item.strip().lower() for item in
                 _env("AGENTJUDGE_LDAP_ADMIN_DNS").split(";") if item.strip()}
    if user_dn.lower() in admin_dns:
        role = "admin"
    else:
        role = "auditor"
    return {"username": username, "dn": user_dn, "role": role}
