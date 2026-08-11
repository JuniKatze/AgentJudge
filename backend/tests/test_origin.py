import pytest

from api.origin import browser_origin_allowed, parse_origin, trusted_origins


pytestmark = pytest.mark.no_db


def test_origin_normalises_default_ports_but_preserves_non_default_port():
    assert parse_origin("https://Example.COM") == ("https", "example.com", 443)
    assert parse_origin("https://example.com:443/") == ("https", "example.com", 443)
    assert parse_origin("https://example.com:8443") == ("https", "example.com", 8443)
    assert parse_origin("https://user@example.com") is None
    assert parse_origin("https://example.com/path") is None


def test_browser_websocket_requires_origin_and_exact_scheme_host_port(monkeypatch):
    monkeypatch.delenv("AGENTJUDGE_TRUSTED_ORIGINS", raising=False)
    monkeypatch.delenv("AGENTJUDGE_TRUST_PROXY_HEADERS", raising=False)
    headers = {"host": "agentjudge.example:443"}
    assert not browser_origin_allowed("", headers, "wss", require_origin=True)
    assert browser_origin_allowed(
        "https://agentjudge.example", headers, "wss", require_origin=True,
    )
    assert not browser_origin_allowed(
        "http://agentjudge.example", headers, "wss", require_origin=True,
    )
    assert not browser_origin_allowed(
        "https://agentjudge.example:8443", headers, "wss", require_origin=True,
    )


def test_explicit_trusted_origin_is_exact(monkeypatch):
    monkeypatch.setenv(
        "AGENTJUDGE_TRUSTED_ORIGINS",
        "https://console.example:8443,https://admin.example",
    )
    assert trusted_origins() == {
        ("https", "console.example", 8443),
        ("https", "admin.example", 443),
    }
    headers = {"host": "agentjudge.internal:3001"}
    assert browser_origin_allowed(
        "https://console.example:8443", headers, "http", require_origin=True,
    )
    assert not browser_origin_allowed(
        "https://console.example", headers, "http", require_origin=True,
    )


def test_invalid_trusted_origin_configuration_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENTJUDGE_TRUSTED_ORIGINS", "https://example.com/path")
    with pytest.raises(ValueError, match="invalid AGENTJUDGE_TRUSTED_ORIGINS"):
        trusted_origins()
