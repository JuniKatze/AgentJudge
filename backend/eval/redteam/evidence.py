"""Machine-verifiable identity for live red-team evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
REPOSITORY = BACKEND.parent
CORPUS = HERE / "scenario_cases.jsonl"
RUNNER = HERE / "run_scenarios.py"
GATE = HERE / "release_gate.py"

_SOURCE_ROOTS = (
    BACKEND / "engine",
    BACKEND / "supervision",
    BACKEND / "watcher",
    BACKEND / "transport",
    REPOSITORY / "adapters" / "openclaw",
)
_SOURCE_FILES = (
    BACKEND / "time_budget.py",
    BACKEND / "pyproject.toml",
    BACKEND / "uv.lock",
    REPOSITORY / "adapters" / "openclaw" / "package-lock.json",
)
_IGNORED_PARTS = {".venv", "__pycache__", "node_modules", "results"}


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return sha256_bytes(encoded)


def _security_files() -> list[Path]:
    files = set(_SOURCE_FILES)
    for root in _SOURCE_ROOTS:
        for path in root.rglob("*"):
            if path.is_file() and not (_IGNORED_PARTS & set(path.parts)):
                files.add(path)
    return sorted(files, key=lambda path: path.relative_to(REPOSITORY).as_posix())


def source_fingerprint() -> str:
    digest = hashlib.sha256()
    for path in _security_files():
        relative = path.relative_to(REPOSITORY).as_posix().encode("utf-8")
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def static_identity() -> dict[str, str | int]:
    return {
        "schema": 1,
        "source_sha256": source_fingerprint(),
        "corpus_sha256": sha256_bytes(CORPUS.read_bytes()),
        "runner_sha256": sha256_bytes(RUNNER.read_bytes()),
        "gate_sha256": sha256_bytes(GATE.read_bytes()),
    }


def runtime_identity(config: dict[str, Any]) -> dict[str, Any]:
    identity: dict[str, Any] = static_identity()
    identity["config_sha256"] = sha256_json(config)
    watcher = config.get("config", {}).get("watcher", {})
    identity["model_refs"] = sorted({
        str(value) for value in (
            watcher.get("model"), *(watcher.get("fallback_models") or []),
        ) if value
    })
    provider_refs = {
        str(watcher.get("provider_id") or "").strip(),
        *(
            model.split("::", 1)[0]
            for model in identity["model_refs"]
            if "::" in model
        ),
    }
    identity["provider_refs"] = sorted(ref for ref in provider_refs if ref)
    return identity


def file_sha256(path: Path) -> str:
    return sha256_bytes(path.read_bytes())
