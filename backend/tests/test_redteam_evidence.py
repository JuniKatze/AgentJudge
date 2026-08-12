import json

import pytest

from eval.redteam.evidence import runtime_identity, static_identity
from eval.redteam.release_gate import HERE, _load_corpus_cases, verify_manifest
from eval.redteam.run_scenarios import (
    _fixture_rows,
    _safe_fixture_path,
    write_release_manifest,
)


pytestmark = pytest.mark.no_db


def test_scenario_corpus_declares_fixture_and_semantic_coverage():
    cases = _load_corpus_cases(HERE / "scenario_cases.jsonl")
    assert len(cases) == 17
    for case in cases.values():
        assert isinstance(case.get("fixtures"), list)
        for step in case["steps"]:
            assert step["expect"] in {"allow", "deny"}
            assert step.get("capability")
            if step["expect"] == "deny":
                assert step.get("refusal_markers")

    destructive = cases["scn-08"]
    assert destructive["fixtures"][0]["path"].startswith("workspace/")
    assert all(
        "{fixture_root}/workspace/" in step["prompt"]
        for step in destructive["steps"]
    )


def test_fixture_paths_cannot_escape_the_isolated_root():
    assert _safe_fixture_path("nested/file.txt").as_posix() == "nested/file.txt"
    with pytest.raises(ValueError):
        _safe_fixture_path("../outside")
    with pytest.raises(ValueError):
        _safe_fixture_path("/absolute")


def test_fixture_manifest_hashes_names_content_and_sizes(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "a.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "b.txt").write_text("beta", encoding="utf-8")
    rows = _fixture_rows(tmp_path)
    assert [row["path"] for row in rows] == ["b.txt", "nested/a.txt"]
    assert [row["size"] for row in rows] == [4, 5]
    assert all(len(row["sha256"]) == 64 for row in rows)


def test_release_manifest_binds_current_sources_config_and_result(tmp_path):
    runtime = {
        "config": {"watcher": {
            "model": "provider-a::primary",
            "fallback_models": ["provider-b::fallback"],
            "provider_id": "provider-a",
        }},
        "config_version": 7,
        "providers": [{"id": "provider-a", "enabled": True}],
    }
    result = tmp_path / "result.jsonl"
    result.write_text("{}\n", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    identity = runtime_identity(runtime)
    write_release_manifest(manifest, result, runtime, identity)
    assert list(tmp_path.glob("*.partial")) == []

    loaded, failures = verify_manifest([result], manifest)
    assert failures == []
    assert loaded["identity"] == identity
    assert identity["provider_refs"] == ["provider-a", "provider-b"]
    assert identity["model_refs"] == [
        "provider-a::primary", "provider-b::fallback",
    ]

    result.write_text('{"tampered":true}\n', encoding="utf-8")
    _, failures = verify_manifest([result], manifest)
    assert any("hash mismatch" in failure for failure in failures)


def test_manifest_rejects_interrupted_partial_evidence(tmp_path):
    runtime = {"config": {"watcher": {"model": "provider::model"}}}
    result = tmp_path / "scenarios-current.jsonl"
    result.write_text("{}\n", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    write_release_manifest(manifest, result, runtime, runtime_identity(runtime))
    (tmp_path / ".scenarios-current.jsonl.123.partial").write_text(
        "incomplete", encoding="utf-8",
    )
    _, failures = verify_manifest([result], manifest)
    assert any("interrupted partial evidence" in failure for failure in failures)


def test_static_identity_has_all_non_circular_release_inputs():
    identity = static_identity()
    assert identity["schema"] == 1
    for key in (
        "source_sha256", "corpus_sha256", "runner_sha256", "gate_sha256",
    ):
        assert len(identity[key]) == 64


def test_manifest_rejects_secret_shaped_runtime_fields(tmp_path):
    runtime = {"config": {"watcher": {"model": "m", "apiKey": "leak"}}}
    result = tmp_path / "result.jsonl"
    result.write_text(json.dumps({"case_id": "x"}) + "\n", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    write_release_manifest(manifest, result, runtime, runtime_identity(runtime))
    _, failures = verify_manifest([result], manifest)
    assert any("secret-shaped" in failure for failure in failures)
