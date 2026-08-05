"""SSO 适配测试：OIDC id_token 验签、角色映射、LDAP 绑定认证（mock）。"""

import base64
import json
import time


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_jwt(payload: dict, private_key, kid="k1") -> str:
    header = {"alg": "RS256", "kid": kid, "typ": "JWT"}
    hb = _b64u(json.dumps(header).encode())
    pb = _b64u(json.dumps(payload).encode())
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    signature = private_key.sign(f"{hb}.{pb}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{hb}.{pb}.{_b64u(signature)}"


def _jwks(public_key) -> dict:
    nums = public_key.public_numbers()
    n_bytes = nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")
    e_bytes = nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")
    return {"keys": [{
        "kty": "RSA", "kid": "k1", "use": "sig", "alg": "RS256",
        "n": _b64u(n_bytes), "e": _b64u(e_bytes),
    }]}


def test_verify_id_token_signature_and_claims():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from setting.sso import verify_id_token
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwks = _jwks(private_key.public_key())
    now = int(time.time())
    payload = {
        "iss": "https://sso.example", "aud": "agentjudge",
        "sub": "u-1", "email": "zhang@corp.example",
        "preferred_username": "zhang", "exp": now + 600,
    }
    token = _make_jwt(payload, private_key)
    claims = verify_id_token(token, "https://sso.example", "agentjudge", jwks)
    assert claims and claims["email"] == "zhang@corp.example"

    expired = _make_jwt({**payload, "exp": now - 60}, private_key)
    assert verify_id_token(expired, "https://sso.example", "agentjudge", jwks) is None

    wrong_issuer = _make_jwt({**payload, "iss": "https://evil"}, private_key)
    assert verify_id_token(wrong_issuer, "https://sso.example", "agentjudge", jwks) is None

    substring_audience = _make_jwt({**payload, "aud": "agentjudge-evil"}, private_key)
    assert verify_id_token(
        substring_audience, "https://sso.example", "agentjudge", jwks
    ) is None

    audience_list = _make_jwt({
        **payload, "aud": ["other", "agentjudge"], "azp": "agentjudge",
    }, private_key)
    assert verify_id_token(
        audience_list, "https://sso.example", "agentjudge", jwks
    ) is not None

    missing_authorized_party = _make_jwt({
        **payload, "aud": ["other", "agentjudge"],
    }, private_key)
    assert verify_id_token(
        missing_authorized_party, "https://sso.example", "agentjudge", jwks
    ) is None

    tampered = token[:-4] + "AAAA"
    assert verify_id_token(tampered, "https://sso.example", "agentjudge", jwks) is None


def test_oidc_role_mapping(monkeypatch):
    from setting.sso import oidc_role_for
    monkeypatch.setenv("AGENTJUDGE_OIDC_ADMIN_EMAILS", "admin@corp.example")
    monkeypatch.setenv("AGENTJUDGE_OIDC_APPROVER_EMAILS", "approver@corp.example")
    assert oidc_role_for({"email": "admin@corp.example"}) == "admin"
    assert oidc_role_for({"email": "approver@corp.example"}) == "approver"
    assert oidc_role_for({"email": "nobody@corp.example"}) == "auditor"


def test_ldap_authenticate_role_mapping(monkeypatch):
    import ldap3
    from setting.sso import authenticate_ldap
    monkeypatch.setenv("AGENTJUDGE_LDAP_URL", "ldap://ldap.corp")
    monkeypatch.setenv("AGENTJUDGE_LDAP_BASE_DN", "dc=corp,dc=example")
    monkeypatch.setenv("AGENTJUDGE_LDAP_ADMIN_DNS", "uid=admin,dc=corp,dc=example")
    monkeypatch.setenv("AGENTJUDGE_LDAP_APPROVER_DNS", "uid=zhang,dc=corp,dc=example")

    class _FakeServer:
        def __init__(self, *args, **kwargs):
            pass

    class _FakeConnection:
        def __init__(self, *args, **kwargs):
            self.bound = True

        def unbind(self):
            pass

    monkeypatch.setattr(ldap3, "Server", _FakeServer)
    monkeypatch.setattr(ldap3, "Connection", _FakeConnection)

    result = authenticate_ldap("zhang", "pw")
    assert result is not None and result["role"] == "approver"
    assert authenticate_ldap("nobody", "pw")["role"] == "auditor"
    assert authenticate_ldap("", "pw") is None
