"""TDD for SessionResolver — 把 approval_request 的 runId 还原成真实 sessionId。

approval_request 通常只带 runId、不带 sessionId;llm_input 同时带 runId+sessionId
且先于同 run 的工具调用到达。SessionResolver 维护 runId→sessionId 映射，按优先级
解析真实会话键，并对「关联不可靠」的降级路径明确标记(reliable=False)。

解析优先级:
1. 插件直传 sessionId(plugin)          → reliable
2. runId→sessionId 映射(run_map)        → reliable
3. host 兜底(host_fallback,仅单会话安全) → reliable;并发会话则不用,避免串台
4. 都拿不到 → runId 兜底(runid_fallback) → 不可靠
"""

from agentjudge.engine.session_resolver import SessionResolver


def test_explicit_plugin_session_id_wins():
    """插件直传 sessionId → 最高优先级,可靠。"""
    r = SessionResolver()
    res = r.resolve(run_id="run-1", host_id="h1", explicit_session_id="sess-real")
    assert res.session_id == "sess-real"
    assert res.source == "plugin"
    assert res.reliable is True


def test_run_map_resolves_runid_to_session():
    """llm_input 建立 run→session 映射后,approval_request 的 runId 能还原为真实 sessionId。"""
    r = SessionResolver()
    r.note_llm_input(run_id="run-1", session_id="sess-7c", host_id="h1")
    res = r.resolve(run_id="run-1", host_id="h1")
    assert res.session_id == "sess-7c"
    assert res.source == "run_map"
    assert res.reliable is True


def test_host_fallback_when_run_unknown_single_session():
    """run_map 查不到、但该 host 只有一个已知会话 → host 兜底,可靠。"""
    r = SessionResolver()
    r.note_llm_input(run_id="run-1", session_id="sess-7c", host_id="h1")
    # 另一个 run 的工具调用先到、其 llm_input 还没建立映射
    res = r.resolve(run_id="run-UNSEEN", host_id="h1")
    assert res.session_id == "sess-7c"
    assert res.source == "host_fallback"
    assert res.reliable is True


def test_host_fallback_refused_when_concurrent_sessions():
    """同一 host 上有多个并发会话时,host 兜底会串台 → 拒绝用它,降级且标不可靠。"""
    r = SessionResolver()
    r.note_llm_input(run_id="run-A", session_id="sess-A", host_id="h1")
    r.note_llm_input(run_id="run-B", session_id="sess-B", host_id="h1")
    res = r.resolve(run_id="run-UNSEEN", host_id="h1")
    # 不能挂到 A 或 B 任一(会串台);退到 runId 兜底,明确不可靠
    assert res.source == "runid_fallback"
    assert res.reliable is False
    assert res.session_id == "run-UNSEEN"


def test_runid_fallback_when_nothing_known():
    """既无插件 sid、又无映射、host 也没记录 → 用 runId 兜底,标不可靠。"""
    r = SessionResolver()
    res = r.resolve(run_id="run-x", host_id="h-unknown")
    assert res.session_id == "run-x"
    assert res.source == "runid_fallback"
    assert res.reliable is False


def test_run_map_precedence_over_concurrent_host():
    """即便 host 有并发会话,只要 runId 在映射里命中,就精确解析、可靠。"""
    r = SessionResolver()
    r.note_llm_input(run_id="run-A", session_id="sess-A", host_id="h1")
    r.note_llm_input(run_id="run-B", session_id="sess-B", host_id="h1")
    res = r.resolve(run_id="run-B", host_id="h1")
    assert res.session_id == "sess-B"
    assert res.source == "run_map"
    assert res.reliable is True


def test_empty_runid_with_known_single_host_uses_host():
    """approval_request 连 runId 都没有,但 host 单会话 → host 兜底。"""
    r = SessionResolver()
    r.note_llm_input(run_id="run-1", session_id="sess-only", host_id="h1")
    res = r.resolve(run_id="", host_id="h1")
    assert res.session_id == "sess-only"
    assert res.source == "host_fallback"
    assert res.reliable is True


def test_run_map_is_bounded():
    """run_map 有上界,超出后淘汰最旧条目,不会无界增长。"""
    r = SessionResolver(max_runs=10)
    for i in range(50):
        r.note_llm_input(run_id=f"run-{i}", session_id=f"sess-{i}", host_id="h1")
    # 最旧的早被淘汰
    assert r.resolve(run_id="run-0", host_id="hX").source != "run_map"
    # 最新的仍在
    assert r.resolve(run_id="run-49", host_id="hX").session_id == "sess-49"
