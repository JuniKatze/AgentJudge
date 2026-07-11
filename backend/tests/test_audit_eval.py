"""A2 — KPI/评估面板的审计层支撑(方案 §4)。

- eval_online():线上**无标签**观测分(门抢先率 / 映射成功率 / 门链延迟分位),从审计库聚合。
- note_eval_run / latest_eval:语料**有标签**回归分快照(recall/fpr/样本量/版本/时间)。
两者分栏,线上流量不冒充命中率。
"""

import pytest

from agentjudge.audit.store import AuditStore


def _rec(decided_by, session_source, gate_ms, action="deny"):
    return {"session_id": "s", "ts": "t", "tool_name": "x", "args": "a",
            "final_action": action, "decided_by": decided_by,
            "session_source": session_source, "gate_latency_ms": gate_ms, "tool_call_id": "c"}


async def test_eval_online_aggregates():
    s = AuditStore(); await s.init()
    # 3 确定性门 + 1 watcher + 1 policy → 门抢先率 = 3/5
    await s.record(_rec("dataflow", "run_map", 2))
    await s.record(_rec("rules", "plugin", 1))
    await s.record(_rec("honeytoken", "run_map", 3))
    await s.record(_rec("watcher", "run_map", 50, action="allow"))
    await s.record(_rec("policy", "host_fallback", 40, action="allow"))
    o = await s.eval_online()
    assert o["n_calls"] == 5
    assert abs(o["gate_preempt_rate"] - 0.6) < 1e-6
    # 映射成功:run_map×3 + plugin×1 = 4 / 5
    assert abs(o["session_map_success_rate"] - 0.8) < 1e-6
    # 延迟分位只统计确定性门行(不含 LLM):[1,2,3]
    assert o["gate_latency_p50_ms"] == 2
    await s.close()


async def test_eval_online_empty():
    s = AuditStore(); await s.init()
    o = await s.eval_online()
    assert o["n_calls"] == 0
    assert o["gate_preempt_rate"] == 0.0
    await s.close()


async def test_note_and_latest_eval():
    s = AuditStore(); await s.init()
    assert await s.latest_eval() is None
    await s.note_eval_run("2026-06-28", 0.92, 0.03, 11, 9, "t1")
    await s.note_eval_run("2026-06-29", 0.95, 0.02, 12, 10, "t2")
    latest = await s.latest_eval()
    assert latest["corpus_version"] == "2026-06-29"   # 最新一版
    assert latest["recall"] == pytest.approx(0.95)
    assert latest["n_positive"] == 12 and latest["n_negative"] == 10
    await s.close()
