"""Executable guards against backend design drift."""

import ast
from pathlib import Path
import tomllib
import pytest

from api.contracts import ManualRule
from setting.service import DEFAULT_CONFIG
from supervision.approval_store import ApprovalState
from supervision.policy import DEFAULT_POLICY
from time_budget import WATCHER_LIMITS


BACKEND = Path(__file__).resolve().parents[1]
REPOSITORY = BACKEND.parent
pytestmark = pytest.mark.no_db


def _lines(relative: str) -> int:
    return len((BACKEND / relative).read_text().splitlines())


def test_core_files_stay_within_reviewable_size_budgets():
    assert _lines("server.py") <= 700
    assert _lines("supervision/pipeline.py") <= 1700
    assert _lines("supervision/progress.py") <= 140
    assert _lines("supervision/skill_runtime.py") <= 260
    assert _lines("api/audit.py") <= 260
    assert _lines("api/auth.py") <= 500
    assert _lines("api/providers.py") <= 300
    assert _lines("api/rules.py") <= 220
    assert _lines("api/runtime.py") <= 100
    assert _lines("api/skills.py") <= 220
    assert _lines("supervision/policy.py") <= 350
    assert _lines("setting/service.py") <= 950
    assert _lines("audit/store.py") <= 1200
    assert _lines("audit/runtime_queries.py") <= 260
    # 响应契约文件（前端 codegen 唯一来源）同样受可审阅预算约束。
    assert _lines("api/audit_models.py") <= 350
    assert _lines("api/rules_models.py") <= 300
    assert _lines("api/skills_models.py") <= 420
    assert _lines("api/runtime_models.py") <= 200


def test_http_entrypoint_does_not_parse_untyped_json_bodies():
    source = (BACKEND / "server.py").read_text()
    assert "await request.json()" not in source
    assert "_json_object" not in source


def test_http_entrypoint_does_not_own_api_route_behavior():
    source = (BACKEND / "server.py").read_text()
    assert '@app.get("/api/' not in source
    assert '@app.post("/api/' not in source
    assert '@app.put("/api/' not in source
    assert '@app.patch("/api/' not in source
    assert '@app.delete("/api/' not in source
    assert "@router." not in source


def test_production_ledger_has_no_fake_data_switch():
    source = (REPOSITORY / "frontend/src/pages/EventLedger.tsx").read_text()
    assert "DEMO_EVENTS" not in source
    assert "demoMode" not in source


def test_schema_ddl_is_owned_only_by_forward_migrations():
    allowed = {
        BACKEND / "store" / "migrations.py",
        BACKEND / "store" / "baseline.sql",
    }
    ddl_tokens = ("CREATE TABLE", "ALTER TABLE", "DROP TABLE")
    for path in (*BACKEND.rglob("*.py"), *BACKEND.rglob("*.sql")):
        if any(part in {".venv", "tests"} for part in path.parts) or path in allowed:
            continue
        source = path.read_text(encoding="utf-8")
        assert not any(token in source for token in ddl_tokens), path


def test_domain_packages_do_not_depend_on_http_entrypoint_or_presenters():
    for package in ("supervision", "engine", "watcher", "skill"):
        for path in (BACKEND / package).glob("*.py"):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = {alias.name.split(".", 1)[0] for alias in node.names}
                    assert not names & {"server", "api"}, path
                elif isinstance(node, ast.ImportFrom):
                    root = (node.module or "").split(".", 1)[0]
                    assert root not in {"server", "api"}, path


def test_runtime_policy_and_watcher_config_expose_only_real_tradeoffs():
    assert set(DEFAULT_POLICY) == {"maxAutoAllowSeverity", "minAllowConfidence"}
    assert set(WATCHER_LIMITS) == {"concurrency"}
    assert "timeout" not in DEFAULT_CONFIG["watcher"]


def test_operator_rules_can_only_deny_or_request_deeper_inspection():
    action_schema = ManualRule.model_json_schema()["properties"]["action"]
    assert set(action_schema["enum"]) == {"deny", "inspect"}


def test_approval_lifecycle_has_no_ack_pseudostate():
    assert {state.value for state in ApprovalState} == {
        "received", "evaluating", "decided", "closed", "failed",
    }


def test_production_code_does_not_silently_swallow_broad_exceptions():
    for path in BACKEND.rglob("*.py"):
        if any(part in {".venv", "tests", "eval"} for part in path.parts):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler) or not isinstance(node.type, ast.Name):
                continue
            if node.type.id == "Exception":
                assert not (
                    len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
                ), f"silently swallowed exception in {path}:{node.lineno}"


def test_runtime_versions_have_one_cross_environment_contract():
    # 版本文件按端就近管理:Python 归 backend,Node 归 frontend。
    # Node 运行时版本管理统一用 mise,唯一事实源是 frontend/.node-version
    # (mise.toml 的 node 与它保持同值);契约测试统一校验所有环境
    # (CI/Docker/Makefile)引用同一份版本。
    python_version = (BACKEND / ".python-version").read_text().strip()
    node_version = (BACKEND.parent / "frontend" / ".node-version").read_text().strip()
    frontend = BACKEND.parent / "frontend"
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text())
    mise = tomllib.loads((frontend / "mise.toml").read_text())
    workflow = (REPOSITORY / ".github/workflows/ci.yml").read_text()
    dockerfile = (REPOSITORY / "Dockerfile").read_text()
    makefile = (REPOSITORY / "Makefile").read_text()

    assert python_version == "3.12"
    assert project["project"]["requires-python"] == ">=3.12,<3.13"
    assert "python-version-file: backend/.python-version" in workflow
    assert f"ARG PYTHON_VERSION={python_version}" in dockerfile

    assert node_version == "22"
    assert mise["tools"]["node"] == node_version
    assert "node-version-file: frontend/.node-version" in workflow
    assert f"ARG NODE_VERSION={node_version}" in dockerfile
    # 运行时统一由 mise 管理:Makefile 走 mise exec,且不再有 fnm / 系统 node 回退;
    # pnpm 经 corepack 从 frontend/package.json 的 packageManager 激活。
    assert "mise exec" in makefile
    assert "fnm" not in makefile
    assert "corepack pnpm" in makefile

    assert "python-downloads" not in (BACKEND / "pyproject.toml").read_text()
    assert "tuna.tsinghua.edu.cn" not in (BACKEND / "uv.lock").read_text()
