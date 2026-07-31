"""Skill 版本差异计算（纯函数，可单测，无 IO）。

输入是两份 ``SkillStore.get_scan`` 返回的扫描 dict（contract/findings 已解析为
Python 对象），输出结构化的版本差异，供 ``/api/skills/scans/{a}/diff/{b}`` 直接
序列化给前端。

diff 字段语义：
- 方向固定为 base(A) → target(B)："added" 表示 B 相对 A 新增，"removed" 表示
  B 相对 A 消失，"changed" 表示同一身份键下内容发生了变化。
- 身份键：finding = (rule_id, where, line)；must = (trigger, before)；
  cannot = rule；dicv 条目 = capability；can 列表字段 = 集合成员。
- 风险方向 direction：按 low < medium < high < critical 比较，
  "up" = 变严，"down" = 变松，"same" = 不变。
"""

RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}

_RISK_DIMENSIONS = ("dangerous", "over_privilege", "decl_mismatch", "injection", "taint")

_CAN_LIST_FIELDS = ("tools", "fs_read", "fs_write", "net")


def _risk_direction(band_a: str, band_b: str) -> str:
    a = RISK_ORDER.get(band_a, -1)
    b = RISK_ORDER.get(band_b, -1)
    if b > a:
        return "up"
    if b < a:
        return "down"
    return "same"


def _diff_scalar(value_a, value_b) -> dict:
    return {"from": value_a, "to": value_b, "changed": value_a != value_b}


def _diff_list_field(values_a: list, values_b: list) -> dict:
    set_a, set_b = set(values_a or []), set(values_b or [])
    return {"added": sorted(set_b - set_a), "removed": sorted(set_a - set_b)}


def _diff_keyed_items(items_a: list[dict], items_b: list[dict], key_fn, watch_fields: tuple[str, ...]) -> dict:
    """按键对齐两组条目，输出 added/removed/changed。

    changed 的判定只看 watch_fields（语义字段），忽略 evidence 等易变噪声。
    """
    map_a = {key_fn(item): item for item in items_a or []}
    map_b = {key_fn(item): item for item in items_b or []}
    added = [map_b[k] for k in map_b.keys() - map_a.keys()]
    removed = [map_a[k] for k in map_a.keys() - map_b.keys()]
    changed = []
    for key in map_a.keys() & map_b.keys():
        before, after = map_a[key], map_b[key]
        if any(before.get(f) != after.get(f) for f in watch_fields):
            changed.append({"key": key, "before": before, "after": after})
    return {"added": added, "removed": removed, "changed": changed}


def _finding_key(finding: dict):
    return (finding.get("rule_id", ""), finding.get("where", ""), finding.get("line") or 0)


def _diff_can(can_a: dict, can_b: dict) -> dict:
    can_a, can_b = can_a or {}, can_b or {}
    result = {field: _diff_list_field(can_a.get(field), can_b.get(field)) for field in _CAN_LIST_FIELDS}
    result["exec"] = _diff_scalar(bool(can_a.get("exec")), bool(can_b.get("exec")))
    return result


def diff_scans(scan_a: dict, scan_b: dict) -> dict:
    """计算两份 SkillScan 的版本差异（方向：A → B）。"""
    contract_a = scan_a.get("contract") or {}
    contract_b = scan_b.get("contract") or {}
    findings_a = scan_a.get("findings") or []
    findings_b = scan_b.get("findings") or []

    risk_a = scan_a.get("risk") or contract_a.get("risk") or "low"
    risk_b = scan_b.get("risk") or contract_b.get("risk") or "low"
    subscores_a = contract_a.get("risk_subscores") or {}
    subscores_b = contract_b.get("risk_subscores") or {}
    subscores = {
        dim: {
            "from": subscores_a.get(dim, 0) or 0,
            "to": subscores_b.get(dim, 0) or 0,
            "delta": round((subscores_b.get(dim, 0) or 0) - (subscores_a.get(dim, 0) or 0), 4),
        }
        for dim in _RISK_DIMENSIONS
    }

    findings = _diff_keyed_items(
        findings_a, findings_b, _finding_key, ("severity", "message", "confidence"),
    )
    findings["unchanged_count"] = (
        len(findings_a) - len(findings["removed"]) - len(findings["changed"])
    )

    must = _diff_keyed_items(
        contract_a.get("must"), contract_b.get("must"),
        lambda m: (m.get("trigger", ""), m.get("before", "")),
        ("action", "verifiability"),
    )
    cannot = _diff_keyed_items(
        contract_a.get("cannot"), contract_b.get("cannot"),
        lambda c: c.get("rule", ""),
        ("action", "verifiability"),
    )
    dicv_items = _diff_keyed_items(
        contract_a.get("dicv_items"), contract_b.get("dicv_items"),
        lambda i: i.get("capability", ""),
        ("status", "detail"),
    )

    return {
        "base": {
            "scan_id": scan_a.get("scan_id"),
            "hash": scan_a.get("hash"),
            "risk": risk_a,
            "scanner_version": scan_a.get("scanner_version"),
            "scanned_at": scan_a.get("scanned_at"),
        },
        "target": {
            "scan_id": scan_b.get("scan_id"),
            "hash": scan_b.get("hash"),
            "risk": risk_b,
            "scanner_version": scan_b.get("scanner_version"),
            "scanned_at": scan_b.get("scanned_at"),
        },
        "risk": {
            "from": risk_a,
            "to": risk_b,
            "changed": risk_a != risk_b,
            "direction": _risk_direction(risk_a, risk_b),
            "subscores": subscores,
        },
        "findings": findings,
        "contracts": {
            "can": _diff_can(contract_a.get("can"), contract_b.get("can")),
            "must": must,
            "cannot": cannot,
        },
        "dicv": {
            "decl_vs_impl": _diff_scalar(contract_a.get("decl_vs_impl"), contract_b.get("decl_vs_impl")),
            "intent_grade": _diff_scalar(contract_a.get("intent_grade"), contract_b.get("intent_grade")),
            "injection_alert": _diff_scalar(
                bool(contract_a.get("injection_alert")), bool(contract_b.get("injection_alert")),
            ),
            "items": dicv_items,
        },
    }
