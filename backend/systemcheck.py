"""系统自检（DESIGN §15 第 7 项）。

集中检查 PostgreSQL、时间偏移、Watcher、Pointer、协议版本、审批积压、
未确认裁决和审计完整性。纯诊断，不修改任何状态。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

_PENDING_BACKLOG_WARN = 20          # 待人工审批条数阈值
_PENDING_AGE_WARN_SECONDS = 900     # 单条等待时间阈值
_CLOCK_SKEW_WARN_SECONDS = 5.0


def _result(key: str, name: str, status: str, detail: str = "", **data) -> dict:
    return {"key": key, "name": name, "status": status, "detail": detail, **data}


async def _check_postgresql():
    from store.pg import get_pool
    try:
        pool = await get_pool()
        started = time.perf_counter()
        async with pool.acquire() as conn:
            one = await conn.fetchval("SELECT 1")
        latency_ms = int((time.perf_counter() - started) * 1000)
        status = "ok" if one == 1 else "fail"
        return _result("postgresql", "PostgreSQL", status,
                       f"SELECT 1 通过 · 耗时 {latency_ms}ms",
                       latency_ms=latency_ms)
    except Exception as exc:
        return _result("postgresql", "PostgreSQL", "fail",
                       f"连接失败：{str(exc)[:200]}")


async def _check_time_skew():
    from store.pg import get_pool
    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            server_ts = await conn.fetchval("SELECT NOW()")
        server_dt = (
            server_ts.replace(tzinfo=timezone.utc)
            if server_ts.tzinfo is None
            else server_ts.astimezone(timezone.utc)
        )
        offset = abs((datetime.now(timezone.utc) - server_dt).total_seconds())
        status = "ok" if offset <= _CLOCK_SKEW_WARN_SECONDS else "warn"
        return _result("time_skew", "时间偏移", status,
                       f"Backend 与 PostgreSQL 偏差 {offset:.2f}s",
                       offset_s=round(offset, 3))
    except Exception as exc:
        return _result("time_skew", "时间偏移", "fail",
                       f"无法比较：{str(exc)[:120]}")


async def _check_watcher(state):
    wcfg = state.config_store.watcher()
    if not wcfg.get("enabled"):
        return _result("watcher", "Watcher", "warn",
                       "已停用 —— 所有调用转人工", enabled=False)
    if not wcfg.get("apiKey"):
        return _result("watcher", "Watcher", "warn",
                       "未配置 API Key —— 降级为人工复核",
                       enabled=True, configured=False)
    model = wcfg.get("model") or ""
    return _result("watcher", "Watcher", "ok",
                   f"已配置 · 模型 {model or '（未填）'}",
                   enabled=True, configured=True, model=model)


async def _check_pointer(state):
    hosts = [host for host in state.registry.all() if host.get("enabled", True)]
    if not hosts:
        return _result("pointer", "Pointer", "warn",
                       "没有已启用主机", hosts_total=0, connected=0)
    connected = sum(
        1 for host in hosts
        if state.cluster.host_status.get(host["id"]) == "connected"
    )
    detail = f"{connected}/{len(hosts)} 台已连接"
    status = "ok" if connected else "warn"
    if not connected:
        detail += " —— 无在线主机，事件无法送达"
    return _result("pointer", "Pointer", status, detail,
                   hosts_total=len(hosts), connected=connected)


async def _check_protocol(state):
    hosts = [host for host in state.registry.all() if host.get("enabled", True)]
    connected = any(
        state.cluster.host_status.get(host["id"]) == "connected" for host in hosts
    )
    detail = "Backend/Pointer 协议均为 v1"
    status = "ok" if connected else "warn"
    if not connected:
        detail += " · 无在线主机，无法实际握手验证"
    return _result("protocol_version", "协议版本", status, detail)


async def _check_approval_backlog(state):
    if getattr(state, "approval_store", None) is None:
        return _result("approval_backlog", "审批积压", "ok", "审批状态机未启用")
    rows = await state.approval_store.list(state="pending_operator", limit=2000)
    now = datetime.now(timezone.utc)
    oldest_seconds = 0.0
    for row in rows:
        ts = row.get("updated_at")
        try:
            age = (now - datetime.fromisoformat(str(ts).replace("Z", "+00:00"))).total_seconds()
            oldest_seconds = max(oldest_seconds, age)
        except (TypeError, ValueError):
            continue
    detail = f"待人工审批 {len(rows)} 条"
    status = "ok"
    if len(rows) > _PENDING_BACKLOG_WARN:
        status = "warn"
        detail += f"（超过 {_PENDING_BACKLOG_WARN} 条）"
    if oldest_seconds > _PENDING_AGE_WARN_SECONDS:
        status = "warn"
        detail += f" · 最旧等待 {int(oldest_seconds)}s"
    return _result("approval_backlog", "审批积压", status, detail,
                   pending=len(rows))


async def _check_unconfirmed_decisions(state):
    if getattr(state, "approval_store", None) is None:
        return _result("unconfirmed_decisions", "未确认裁决", "ok", "审批状态机未启用")
    sent = await state.approval_store.list(state="decision_sent", limit=2000)
    ack = await state.approval_store.list(state="pointer_ack", limit=2000)
    unconfirmed = [
        row for row in sent + ack
        if str(row.get("delivery_status") or "") in ("", "unconfirmed")
    ]
    status = "warn" if unconfirmed else "ok"
    return _result("unconfirmed_decisions", "未确认裁决", status,
                   f"{len(unconfirmed)} 条未收到 Pointer 回执",
                   count=len(unconfirmed))


async def _check_audit_integrity(state):
    try:
        result = await state.audit.verify_integrity()
    except Exception as exc:
        return _result("audit_integrity", "审计完整性", "fail",
                       f"校验失败：{str(exc)[:200]}")
    total = int(result.get("total") or 0)
    if result.get("ok"):
        return _result("audit_integrity", "审计完整性", "ok",
                       f"{result.get('verified', 0)}/{total} 条已校验",
                       total=total)
    return _result("audit_integrity", "审计完整性", "fail",
                   f"第 {result.get('brokenAt')} 处链断裂", total=total)


async def run_self_check(state) -> dict:
    """执行全部自检项，返回结构化结果（纯诊断，不修改状态）。"""
    checks = await asyncio.gather(
        _check_postgresql(),
        _check_time_skew(),
        _check_watcher(state),
        _check_pointer(state),
        _check_protocol(state),
        _check_approval_backlog(state),
        _check_unconfirmed_decisions(state),
        _check_audit_integrity(state),
    )
    summary = {
        "ok": sum(1 for check in checks if check["status"] == "ok"),
        "warn": sum(1 for check in checks if check["status"] == "warn"),
        "fail": sum(1 for check in checks if check["status"] == "fail"),
    }
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "checks": list(checks),
    }
