import stat

import pytest

from audit.store import AuditStore, _audit_key_file


def test_default_key_path_is_stable_across_working_directories(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTJUDGE_AUDIT_HMAC_KEY_FILE", raising=False)
    monkeypatch.delenv("AGENTJUDGE_DATA_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    path, may_create = _audit_key_file()

    assert path.parts[-3:] == ("data", "secrets", "audit.hmac.key")
    assert path.is_absolute()
    assert may_create is True


def test_explicit_key_file_must_exist(monkeypatch, tmp_path):
    key_file = tmp_path / "mounted-audit.key"
    monkeypatch.setenv("AGENTJUDGE_AUDIT_HMAC_KEY_FILE", str(key_file))
    monkeypatch.delenv("AGENTJUDGE_AUDIT_HMAC_KEY", raising=False)
    monkeypatch.delenv("SUPERVISION_AUDIT_HMAC_KEY", raising=False)

    with pytest.raises(RuntimeError, match="does not exist"):
        AuditStore()._load_key()


def test_local_key_is_created_with_owner_only_permissions(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTJUDGE_AUDIT_HMAC_KEY_FILE", raising=False)
    monkeypatch.delenv("AGENTJUDGE_AUDIT_HMAC_KEY", raising=False)
    monkeypatch.delenv("SUPERVISION_AUDIT_HMAC_KEY", raising=False)
    monkeypatch.setenv("AGENTJUDGE_DATA_DIR", str(tmp_path))

    key = AuditStore()._load_key()
    key_file = tmp_path / "secrets" / "audit.hmac.key"

    assert len(key) == 32
    assert key_file.read_bytes() == key
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
