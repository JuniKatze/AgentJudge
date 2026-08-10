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
    assert oidc_role_for({"email": "admin@corp.example"}) == "admin"
    # 两角色模型:非管理员一律映射为安全审计员(approver 映射已移除)。
    assert oidc_role_for({"email": "someone@corp.example"}) == "auditor"


def test_ldap_authenticate_role_mapping(monkeypatch):
    import ldap3
    from setting.sso import authenticate_ldap
    monkeypatch.setenv("AGENTJUDGE_LDAP_URL", "ldaps://ldap.corp")
    monkeypatch.setenv("AGENTJUDGE_LDAP_BASE_DN", "dc=corp,dc=example")
    monkeypatch.setenv("AGENTJUDGE_LDAP_ADMIN_DNS", "uid=admin,dc=corp,dc=example")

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

    result = authenticate_ldap("admin", "pw")
    assert result is not None and result["role"] == "admin"
    # 两角色模型:非管理员一律 auditor。
    assert authenticate_ldap("zhang", "pw")["role"] == "auditor"
    assert authenticate_ldap("", "pw") is None


def test_ldap_plaintext_url_is_disabled(monkeypatch):
    """ldap:// 明文绑定口令不允许启用。"""
    from setting.sso import authenticate_ldap, ldap_enabled
    monkeypatch.setenv("AGENTJUDGE_LDAP_URL", "ldap://ldap.corp")
    monkeypatch.setenv("AGENTJUDGE_LDAP_BASE_DN", "dc=corp,dc=example")
    assert ldap_enabled() is False
    assert authenticate_ldap("zhang", "pw") is None


def test_oidc_plaintext_issuer_is_disabled(monkeypatch):
    """http:// issuer 不允许传输 client_secret 与授权码。"""
    import setting.sso as sso_mod
    monkeypatch.setenv("AGENTJUDGE_OIDC_ISSUER", "http://sso.corp")
    monkeypatch.setenv("AGENTJUDGE_OIDC_CLIENT_ID", "client-1")
    assert sso_mod.oidc_enabled() is False


def test_oidc_https_issuer_enabled(monkeypatch):
    import setting.sso as sso_mod
    monkeypatch.setenv("AGENTJUDGE_OIDC_ISSUER", "https://sso.corp")
    monkeypatch.setenv("AGENTJUDGE_OIDC_CLIENT_ID", "client-1")
    assert sso_mod.oidc_enabled() is True


async def test_provision_sso_user_namespaces_local_accounts():
    """SSO 账户加 sso: 前缀,IdP 同名账户无法复用/降级本地账户。"""
    import server as server_mod

    created: list[str] = []
    role_changes: list[tuple[int, str]] = []
    created_users: dict[str, dict] = {}

    class _FakeStore:
        async def find_user(self, username):
            if username in created_users:
                return created_users[username]
            if username == "sso:admin":
                return {"userId": 10, "username": "sso:admin",
                        "role": "admin", "active": True}
            if username == "admin":
                return {"userId": 1, "username": "admin",
                        "role": "admin", "active": True}
            return None

        async def create_user(self, username, password, role):
            created.append(username)
            user = {"userId": 99, "username": username,
                    "role": role, "active": True}
            created_users[username] = user
            return user

        async def set_role(self, user_id, role):
            role_changes.append((user_id, role))
            return True

    old = getattr(server_mod._state, "auth_store", None)
    server_mod._state.auth_store = _FakeStore()
    try:
        # IdP 用户 "admin"(映射 auditor)只能命中 sso:admin 命名空间,绝不触碰本地 admin(userId=1)。
        user = await server_mod._auth._provision_sso_user("admin", "auditor")
        assert user["userId"] == 10
        assert user["username"] == "sso:admin"
        assert role_changes == [(10, "auditor")], "角色变更只允许作用于 sso 命名空间"

        # 不存在的用户创建带前缀账户(两角色模型,默认为安全审计员)。
        user2 = await server_mod._auth._provision_sso_user("newbie", "auditor")
        assert created == ["sso:newbie"]
        assert user2["username"] == "sso:newbie"
        assert user2["role"] == "auditor"
    finally:
        if old is None:
            delattr(server_mod._state, "auth_store")
        else:
            server_mod._state.auth_store = old
