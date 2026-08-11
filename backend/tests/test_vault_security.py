import pytest

from setting.vault import resolve_vault_secret, vault_configuration_status


pytestmark = pytest.mark.no_db


def _configured(monkeypatch, address: str):
    monkeypatch.setenv("AGENTJUDGE_VAULT_ADDR", address)
    monkeypatch.setenv("AGENTJUDGE_VAULT_TOKEN", "test-token")


def test_vault_requires_https(monkeypatch):
    _configured(monkeypatch, "http://vault.example:8200")
    status = vault_configuration_status()
    assert status["configured"] is True
    assert status["ok"] is False
    assert "requires HTTPS" in status["detail"]


def test_vault_https_is_accepted_without_exposing_token(monkeypatch):
    _configured(monkeypatch, "https://vault.example:8200")
    status = vault_configuration_status()
    assert status == {
        "configured": True, "ok": True, "detail": "HTTPS",
        "scheme": "https", "host": "vault.example",
    }
    assert "test-token" not in str(status)


@pytest.mark.parametrize("address", [
    "http://127.0.0.1:8200", "http://[::1]:8200", "http://localhost:8200",
])
def test_insecure_vault_needs_explicit_loopback_override(monkeypatch, address):
    _configured(monkeypatch, address)
    monkeypatch.delenv("AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK", raising=False)
    assert vault_configuration_status()["ok"] is False
    monkeypatch.setenv("AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK", "1")
    status = vault_configuration_status()
    assert status["ok"] is True
    assert status["detail"] == "insecure loopback development override"


def test_loopback_override_never_allows_remote_http(monkeypatch):
    _configured(monkeypatch, "http://vault.example:8200")
    monkeypatch.setenv("AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK", "1")
    assert vault_configuration_status()["ok"] is False


async def test_insecure_vault_is_not_contacted(monkeypatch):
    _configured(monkeypatch, "http://vault.example:8200")
    assert await resolve_vault_secret("watcher") is None
