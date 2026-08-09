# backend/tests/test_skill_diff.py
"""Skill 版本差异：diff_scans 纯函数单测 + versions/diff API 集成测试。

API 集成测试沿用 test_approval_version.py 的模式：直接把真实 SkillStore 挂到
server._state.skill_store 上，调用路由处理协程并解析 JSONResponse。
"""
import json

import pytest

import server
from skill.contract import SkillContract
from skill.diff import diff_scans
from skill.store import SkillStore


# ── 纯函数测试的扫描夹具 ──────────────────────────────────────────────────────

def _scan(scan_id, package_hash, *, risk="low", subscores=None, findings=None,
          can=None, must=None, cannot=None, dicv_items=None,
          decl_vs_impl="consistent", intent_grade="ok", injection_alert=False):
    return {
        "scan_id": scan_id,
        "name": "demo",
        "hash": package_hash,
        "risk": risk,
        "status": "completed",
        "scanner_version": "2",
        "scanned_at": "2026-01-01T00:00:00+00:00",
        "contract": {
            "skill": "demo",
            "package_hash": package_hash,
            "can": can or {"tools": ["read"], "fs_read": [], "fs_write": [], "net": [], "exec": False},
            "must": must or [],
            "cannot": cannot or [],
            "trifecta": {"reads_private": False, "handles_untrusted": False, "external_comms": False},
            "decl_vs_impl": decl_vs_impl,
            "intent_grade": intent_grade,
            "injection_alert": injection_alert,
            "risk_subscores": subscores or {},
            "dicv_items": dicv_items or [],
        },
        "findings": findings or [],
    }


_FINDING_A = {"rule_id": "DANGEROUS_EVAL", "category": "dangerous", "severity": "high",
              "message": "eval", "evidence": "eval(x)", "where": "a.py", "line": 3,
              "confidence": 0.9}
_FINDING_B = {"rule_id": "NET_EXFIL", "category": "network", "severity": "medium",
              "message": "post", "evidence": "requests.post", "where": "b.py", "line": 9,
              "confidence": 0.8}


def test_diff_identical_scans_is_empty():
    scan = _scan(1, "h1", findings=[_FINDING_A], must=[{"trigger": "t", "before": "b"}],
                 cannot=[{"rule": "r", "action": "block"}])
    diff = diff_scans(scan, {**scan, "scan_id": 2})
    assert diff["risk"]["changed"] is False
    assert diff["risk"]["direction"] == "same"
    assert diff["findings"]["added"] == [] and diff["findings"]["removed"] == []
    assert diff["findings"]["changed"] == [] and diff["findings"]["unchanged_count"] == 1
    for section in ("must", "cannot"):
        assert diff["contracts"][section] == {"added": [], "removed": [], "changed": []}
    assert diff["contracts"]["can"]["exec"]["changed"] is False
    assert diff["dicv"]["decl_vs_impl"]["changed"] is False
    assert diff["dicv"]["items"] == {"added": [], "removed": [], "changed": []}


def test_diff_risk_and_subscore_changes():
    a = _scan(1, "h1", risk="low", subscores={"dangerous": 0.1, "taint": 0.0})
    b = _scan(2, "h2", risk="high", subscores={"dangerous": 0.6, "taint": 0.2})
    diff = diff_scans(a, b)
    assert diff["risk"]["from"] == "low" and diff["risk"]["to"] == "high"
    assert diff["risk"]["changed"] is True and diff["risk"]["direction"] == "up"
    assert diff["risk"]["subscores"]["dangerous"]["delta"] == pytest.approx(0.5)
    # 五路维度齐全，缺的按 0 补齐
    assert set(diff["risk"]["subscores"]) == {
        "dangerous", "over_privilege", "decl_mismatch", "injection", "taint"}


def test_diff_risk_direction_down():
    diff = diff_scans(_scan(1, "h1", risk="critical"), _scan(2, "h2", risk="medium"))
    assert diff["risk"]["direction"] == "down"


def test_diff_findings_added_removed_changed():
    changed_after = {**_FINDING_A, "severity": "critical"}  # 同身份键、严重度变化
    a = _scan(1, "h1", findings=[_FINDING_A, {**_FINDING_B, "rule_id": "OLD_RULE"}])
    b = _scan(2, "h2", findings=[changed_after, _FINDING_B])
    diff = diff_scans(a, b)["findings"]
    assert [f["rule_id"] for f in diff["added"]] == ["NET_EXFIL"]
    assert [f["rule_id"] for f in diff["removed"]] == ["OLD_RULE"]
    assert len(diff["changed"]) == 1
    assert diff["changed"][0]["before"]["severity"] == "high"
    assert diff["changed"][0]["after"]["severity"] == "critical"
    assert diff["unchanged_count"] == 0


def test_diff_finding_evidence_noise_is_not_a_change():
    """同身份键仅 evidence 文本不同（行内容微调）不算语义变化。"""
    a = _scan(1, "h1", findings=[_FINDING_A])
    b = _scan(2, "h2", findings=[{**_FINDING_A, "evidence": "eval( x )"}])
    diff = diff_scans(a, b)["findings"]
    assert diff["changed"] == [] and diff["unchanged_count"] == 1


def test_diff_contract_can_must_cannot():
    a = _scan(
        1, "h1",
        can={"tools": ["read"], "fs_read": ["/etc"], "fs_write": [], "net": [], "exec": False},
        must=[{"trigger": "deploy", "before": "backup", "action": "block_if_missing"}],
        cannot=[{"rule": "private_data_to_external_network", "action": "block"}],
    )
    b = _scan(
        2, "h2",
        can={"tools": ["read", "exec"], "fs_read": [], "fs_write": ["/tmp"],
             "net": ["api.example.com"], "exec": True},
        must=[{"trigger": "deploy", "before": "backup", "action": "block_if_missing",
               "verifiability": "declared"}],
        cannot=[{"rule": "no_secrets_to_external", "action": "inspect"}],
    )
    contracts = diff_scans(a, b)["contracts"]
    can = contracts["can"]
    assert can["tools"] == {"added": ["exec"], "removed": []}
    assert can["fs_read"] == {"added": [], "removed": ["/etc"]}
    assert can["fs_write"] == {"added": ["/tmp"], "removed": []}
    assert can["net"] == {"added": ["api.example.com"], "removed": []}
    assert can["exec"] == {"from": False, "to": True, "changed": True}
    # must：同 (trigger,before) 但 verifiability 变化 → changed
    assert contracts["must"]["added"] == [] and contracts["must"]["removed"] == []
    assert len(contracts["must"]["changed"]) == 1
    # cannot：rule 增删
    assert [c["rule"] for c in contracts["cannot"]["added"]] == ["no_secrets_to_external"]
    assert [c["rule"] for c in contracts["cannot"]["removed"]] == [
        "private_data_to_external_network"]


def test_diff_dicv_verdict_and_items():
    a = _scan(1, "h1", decl_vs_impl="consistent", intent_grade="ok",
              dicv_items=[{"capability": "network.get", "status": "matched", "detail": "d1"}])
    b = _scan(2, "h2", decl_vs_impl="divergent", intent_grade="suspicious",
              injection_alert=True,
              dicv_items=[{"capability": "network.get", "status": "under-declared", "detail": "d2"},
                          {"capability": "fs.write", "status": "matched", "detail": "d3"}])
    dicv = diff_scans(a, b)["dicv"]
    assert dicv["decl_vs_impl"] == {"from": "consistent", "to": "divergent", "changed": True}
    assert dicv["intent_grade"]["changed"] is True
    assert dicv["injection_alert"] == {"from": False, "to": True, "changed": True}
    assert [i["capability"] for i in dicv["items"]["added"]] == ["fs.write"]
    assert dicv["items"]["removed"] == []
    assert len(dicv["items"]["changed"]) == 1
    assert dicv["items"]["changed"][0]["before"]["status"] == "matched"
    assert dicv["items"]["changed"][0]["after"]["status"] == "under-declared"


def test_diff_base_target_metadata():
    diff = diff_scans(_scan(1, "h1"), _scan(2, "h2", risk="high"))
    assert diff["base"]["scan_id"] == 1 and diff["base"]["hash"] == "h1"
    assert diff["target"]["scan_id"] == 2 and diff["target"]["risk"] == "high"


# ── API 集成测试（真实 SkillStore + 路由处理协程）──────────────────────────────

def _contract(package_hash: str, *, skill: str = "versioned") -> SkillContract:
    return SkillContract(
        skill=skill,
        package_hash=package_hash,
        can={"tools": ["read"], "fs_read": [], "fs_write": [], "net": [], "exec": False},
        must=[],
        cannot=[],
        trifecta={"reads_private": False, "handles_untrusted": False, "external_comms": False},
        decl_vs_impl="consistent",
        intent_grade="ok",
        risk_subscores={"dangerous": 0.0, "over_privilege": 0.0, "decl_mismatch": 0.0,
                        "injection": 0.0, "taint": 0.0},
    )


@pytest.fixture
async def skill_store_with_versions():
    store = SkillStore()
    await store.init()
    await store.upsert(_contract("hash-v1"), [], "low")
    await store.upsert(_contract("hash-v2"), [
        {"rule_id": "NET_EXFIL", "category": "network", "severity": "high",
         "message": "外发", "evidence": "requests.post", "where": "x.py", "line": 1,
         "confidence": 0.9},
    ], "high")
    await store.record_deployment("host-1", "versioned", "hash-v2")
    await store.record_deployment("host-2", "versioned", "hash-v1")
    await store.mark_deployment_removed("host-2", "versioned")
    return store


@pytest.fixture
def mounted_store(skill_store_with_versions):
    old = getattr(server._state, "skill_store", None)
    had = hasattr(server._state, "skill_store")
    server._state.skill_store = skill_store_with_versions
    yield skill_store_with_versions
    if had:
        server._state.skill_store = old
    else:
        delattr(server._state, "skill_store")


async def test_versions_api_lists_all_package_hashes(mounted_store):
    resp = await server.skill_versions("versioned")
    versions = json.loads(resp.body)["versions"]
    assert len(versions) == 2
    assert versions[0]["hash"] == "hash-v2"  # 最新在前
    assert versions[1]["hash"] == "hash-v1"
    by_hash = {v["hash"]: v for v in versions}
    assert by_hash["hash-v2"]["risk"] == "high"
    assert by_hash["hash-v2"]["deployment_count"] == 1
    assert by_hash["hash-v2"]["deployment_status"] == "active"
    # host-2 的 v1 部署已移除 → removed
    assert by_hash["hash-v1"]["deployment_count"] == 0
    assert by_hash["hash-v1"]["deployment_status"] == "removed"
    assert all(v["scanner_version"] for v in versions)
    assert all(v["scanned_at"] for v in versions)


async def test_versions_api_empty_for_unknown_skill(mounted_store):
    resp = await server.skill_versions("no-such-skill")
    assert json.loads(resp.body)["versions"] == []


async def _scan_id(store, package_hash):
    scan = await store.get_by_hash(package_hash)
    return scan["scan_id"]


async def test_diff_api_returns_structured_diff(mounted_store):
    id_a = await _scan_id(mounted_store, "hash-v1")
    id_b = await _scan_id(mounted_store, "hash-v2")
    resp = await server.skill_scan_diff(str(id_a), str(id_b))
    diff = json.loads(resp.body)
    assert diff["base"]["scan_id"] == id_a and diff["target"]["scan_id"] == id_b
    assert diff["risk"] == {
        "from": "low", "to": "high", "changed": True, "direction": "up",
        "subscores": diff["risk"]["subscores"],
    }
    assert [f["rule_id"] for f in diff["findings"]["added"]] == ["NET_EXFIL"]
    assert diff["findings"]["removed"] == []


async def test_diff_api_404_for_missing_scan(mounted_store):
    from fastapi import HTTPException
    id_a = await _scan_id(mounted_store, "hash-v1")
    with pytest.raises(HTTPException) as exc:
        await server.skill_scan_diff(str(id_a), "999999")
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await server.skill_scan_diff("999999", str(id_a))
    assert exc.value.status_code == 404


async def test_diff_api_400_across_skills(mounted_store):
    await mounted_store.upsert(_contract("hash-other", skill="other-skill"), [], "low")
    id_a = await _scan_id(mounted_store, "hash-v1")
    id_other = await _scan_id(mounted_store, "hash-other")
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await server.skill_scan_diff(str(id_a), str(id_other))
    assert exc.value.status_code == 400
