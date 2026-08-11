import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from scripts.create_backup import _durable_text, _sha256


pytestmark = pytest.mark.no_db
ROOT = Path(__file__).resolve().parents[2]


def test_sha256_streams_a_large_sparse_file_without_read_bytes(tmp_path, monkeypatch):
    size = 128 * 1024 * 1024
    sparse = tmp_path / "large-sparse.dump"
    with sparse.open("wb") as stream:
        stream.seek(size - 1)
        stream.write(b"\0")
    assert sparse.stat().st_size == size

    monkeypatch.setattr(
        Path, "read_bytes",
        lambda _self: (_ for _ in ()).throw(AssertionError("read_bytes is not streaming")),
    )
    actual = _sha256(sparse)
    expected = hashlib.sha256()
    zero_chunk = b"\0" * (1024 * 1024)
    for _ in range(size // len(zero_chunk)):
        expected.update(zero_chunk)
    assert actual == expected.hexdigest()


def test_durable_metadata_replaces_atomically_and_cleans_partial(tmp_path):
    target = tmp_path / "manifest.json"
    _durable_text(target, '{"schema":1}\n')
    _durable_text(target, '{"schema":2}\n')
    assert target.read_text(encoding="utf-8") == '{"schema":2}\n'
    assert list(tmp_path.glob("*.partial")) == []


def test_backup_wrapper_resolves_repo_paths_from_any_working_directory(tmp_path):
    environment = dict(os.environ)
    environment.pop("AGENTJUDGE_DB_DSN", None)
    result = subprocess.run(
        [str(ROOT / "ops" / "backup.sh"), str(tmp_path / "backup")],
        cwd="/tmp", env=environment, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 1
    assert "AGENTJUDGE_DB_DSN is required" in result.stderr
