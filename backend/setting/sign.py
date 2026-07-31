"""一次性签名审批令牌（HMAC-SHA256）。

用于"手机/IM 里点开链接即可对**单个**待审批事件裁决"的场景：令牌绑定
host_id + tool_call_id + action，并带有效期；验签通过才允许不登录审批。

签名密钥优先取环境变量 ``AGENTJUDGE_SIGNING_SECRET``，否则复用本安装的
审计 HMAC 密钥文件（部署侧同一信任域）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

DEFAULT_TTL_SECONDS = 86400


def load_signing_secret() -> bytes:
    env = os.environ.get("AGENTJUDGE_SIGNING_SECRET", "").strip()
    if env:
        return env.encode("utf-8")
    try:
        from audit.store import _audit_key_file
        keyfile, _ = _audit_key_file()
        if keyfile.exists():
            return keyfile.read_bytes()
    except Exception:
        pass
    return b""


def _encode(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(body: str) -> dict:
    padded = body + "=" * (-len(body) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))


def sign_decision(
    secret: bytes,
    host_id: str,
    tool_call_id: str,
    action: str,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
) -> str:
    """签发一次性裁决令牌：payload.hmac。"""
    if not secret:
        raise RuntimeError("signing secret unavailable")
    payload = {
        "h": str(host_id),
        "c": str(tool_call_id),
        "a": action,
        "exp": int(time.time()) + max(60, int(ttl_seconds)),
    }
    body = _encode(payload)
    signature = hmac.new(secret, body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


def verify_decision(
    secret: bytes,
    token: str,
    host_id: str,
    tool_call_id: str,
    action: str,
    now: float | None = None,
) -> tuple[bool, str]:
    """校验一次性裁决令牌；返回 (ok, reason)。"""
    if not secret or not token:
        return False, "令牌缺失"
    try:
        body, signature = token.rsplit(".", 1)
        expected = hmac.new(secret, body.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return False, "签名不匹配"
        payload = _decode(body)
        current = int(time.time()) if now is None else int(now)
        if payload.get("h") != str(host_id):
            return False, "事件主机不匹配"
        if payload.get("c") != str(tool_call_id):
            return False, "事件 ID 不匹配"
        if payload.get("a") != action:
            return False, "裁决动作不匹配"
        if int(payload.get("exp", 0)) < current:
            return False, "链接已过期"
        return True, "ok"
    except Exception:
        return False, "令牌无效"
