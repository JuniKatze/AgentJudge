from audit.store import AuditStore


async def _make():
    s = AuditStore()
    await s.init()
    return s


def rec(session="s1", final="allow", decided="watcher", sev="low", conf=0.9, rule=None, tool="exec"):
    return {
        "session_id": session, "host_id": "h1", "host_name": "云Agent", "agent_id": "a1",
        "ts": "2026-06-25T10:00:00Z", "tool_name": tool, "args": '{"command":"ls"}',
        "rule_hit": rule, "watcher_decision": None if rule else final, "severity": sev,
        "confidence": conf, "watcher_reason": "r", "final_action": final,
        "final_reason": "fr", "decided_by": decided,
    }


async def test_init_is_idempotent():
    s = await _make()
    await s.init()  # second init must not blow away data
    await s.record(rec())
    assert (await s.stats())["total"] == 1


async def test_record_creates_session_and_call():
    s = await _make()
    await s.record(rec())
    sessions = await s.sessions()
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "s1"
    assert sessions[0]["tool_total"] == 1
    assert sessions[0]["allowed"] == 1


async def test_session_counts_aggregate():
    s = await _make()
    await s.record(rec(final="allow", decided="watcher"))
    await s.record(rec(final="deny", decided="rules", rule="etc-shadow"))
    await s.record(rec(final="deny", decided="operator"))
    await s.record(rec(final="deny", decided="admin"))
    await s.record(rec(final="deny", decided="backend_timeout"))
    row = (await s.sessions())[0]
    assert row["tool_total"] == 5
    assert row["allowed"] == 1
    assert row["denied"] == 4
    assert row["escalated"] == 2  # legacy operator + authenticated username


async def test_session_detail_returns_ordered_calls():
    s = await _make()
    await s.record(rec(tool="first"))
    await s.record(rec(tool="second"))
    d = await s.session_detail("s1")
    assert d is not None
    assert d["session"]["session_id"] == "s1"
    assert [c["tool_name"] for c in d["calls"]] == ["first", "second"]


async def test_session_detail_missing_returns_none():
    assert await (await _make()).session_detail("nope") is None


async def test_stats_distributions():
    s = await _make()
    await s.record(rec(final="allow", decided="watcher", sev="low"))
    await s.record(rec(final="deny", decided="rules", rule="x", sev="critical"))
    await s.record(rec(final="deny", decided="policy", sev="high"))
    st = await s.stats()
    assert st["total"] == 3
    assert st["denied"] == 2
    assert st["allowed"] == 1
    assert st["interceptionRate"] == round(2 / 3, 4)
    assert st["bySeverity"]["critical"] == 1
    assert st["byDecidedBy"]["rules"] == 1
    assert st["byDecidedBy"]["policy"] == 1
    assert len(st["byHost"]) == 1
    assert st["byHost"][0]["host_id"] == "h1"
    assert st["byHost"][0]["total"] == 3
    assert st["byHost"][0]["denied"] == 2


async def test_stats_count_authenticated_username_as_human_escalation():
    s = await _make()
    await s.record(rec(final="deny", decided="security-admin"))
    await s.record(rec(final="deny", decided="operator_logout"))
    await s.record(rec(final="deny", decided="backend_timeout"))
    assert (await s.stats())["escalated"] == 1


async def test_stats_empty():
    st = await (await _make()).stats()
    assert st["total"] == 0 and st["interceptionRate"] == 0.0


async def test_note_session_fills_system_prompt_later():
    s = await _make()
    await s.record(rec())  # creates session with no system prompt
    await s.note_session("s1", "h1", "云Agent", "a1", "You are a helpful agent", "2026-06-25T10:01:00Z")
    d = await s.session_detail("s1")
    assert d["session"]["system_prompt"] == "You are a helpful agent"


async def test_note_session_does_not_clobber_with_empty():
    s = await _make()
    await s.note_session("s1", "h1", "云Agent", "a1", "prompt v1", "t0")
    await s.note_session("s1", "h1", "云Agent", "", None, "t1")  # later call without prompt
    d = await s.session_detail("s1")
    assert d["session"]["system_prompt"] == "prompt v1"  # preserved
    assert d["session"]["agent_id"] == "a1"  # preserved


async def test_sessions_page_offsets_and_reports_true_total():
    s = await _make()
    for index in range(5):
        await s.record(rec(session=f"s-{index}", tool=f"exec-{index}"))
    page1 = await s.sessions_page(limit=2, offset=0)
    page2 = await s.sessions_page(limit=2, offset=2)
    page3 = await s.sessions_page(limit=2, offset=4)
    assert page1["count"] == 2 and page2["count"] == 2 and page3["count"] == 1
    assert page1["total"] == page2["total"] == page3["total"] == 5
    keys = lambda result: {row["session_id"] for row in result["sessions"]}
    assert keys(page1).isdisjoint(keys(page2))
    assert keys(page2).isdisjoint(keys(page3))
    # 全量聚合与分页无关：三页调用聚合应一致。
    assert page1["summary"] == page2["summary"] == page3["summary"]


async def test_sessions_page_filters_by_text_and_outcome():
    s = await _make()
    for session, host, final, decided in [
        ("alpha", "生产主机", "deny", "operator"),
        ("beta", "测试主机", "allow", "watcher"),
        ("gamma", "生产主机", "deny", "rules"),
    ]:
        await s.record({**rec(session=session, final=final, decided=decided), "host_name": host})
    by_text = await s.sessions_page(query="生产主机")
    assert by_text["total"] == 2
    assert {row["session_id"] for row in by_text["sessions"]} == {"alpha", "gamma"}
    blocked = await s.sessions_page(outcome="blocked")
    assert blocked["total"] == 2
    assert {row["session_id"] for row in blocked["sessions"]} == {"alpha", "gamma"}
    allowed = await s.sessions_page(outcome="allowed")
    assert allowed["total"] == 1
    assert allowed["sessions"][0]["session_id"] == "beta"
    manual = await s.sessions_page(outcome="manual")
    assert manual["total"] == 1
    assert manual["sessions"][0]["session_id"] == "alpha"
    # 组合筛选：文本 + outcome 一起生效。
    combined = await s.sessions_page(query="生产主机", outcome="blocked")
    assert combined["total"] == 2
