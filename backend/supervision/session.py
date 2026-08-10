"""SessionResolver — 运行时会话归属:把 approval_request 的 runId 还原成真实 sessionId。
维护 runId→sessionId 映射(由 llm_input 建立),解析优先级:
1. 插件直传 sessionId(plugin) → 2. run_map → 3. host 兜底(仅单 host 单会话安全)
→ 4. runid 兜底(标不可靠,门照常拦)。
诚实盲区:host 兜底会把并发会话串台——host 已知 ≥2 个 session 时拒绝兜底,
宁可标「关联不可靠」;host 会话集合保守累积,偏安全方向。
"""

from collections import OrderedDict
from dataclasses import dataclass


@dataclass(frozen=True)
class Resolution:
    """一次会话归属解析的结果。

    - session_id: 解析出的会话键(降级时可能等于 runId,甚至为空串)。
    - source: 命中的解析路径,见上文四档。
    - reliable: 跨步污点/漂移是否可信。False 时门照常拦,但跨步关联按低置信看待,
                前端在时间轴上标「⚠ 关联不可靠」角标。
    """

    session_id: str
    source: str       # "plugin" | "run_map" | "host_fallback" | "runid_fallback"
    reliable: bool


class SessionResolver:
    def __init__(self, max_runs: int = 4000, max_hosts: int = 2000):
        self._max_runs = max_runs
        self._max_hosts = max_hosts
        # runId → sessionId(LRU,有界)
        self._run_map: "OrderedDict[str, str]" = OrderedDict()
        # hostId → 该 host 已知的 sessionId 集合(保守累积,用于并发检测)
        self._host_sessions: "OrderedDict[str, OrderedDict[str, None]]" = OrderedDict()

    # ── 由 llm_input 喂入(它带 runId+sessionId) ──
    def note_llm_input(self, run_id: str, session_id: str, host_id: str) -> None:
        """记录一次 llm_input,建立 run→session 映射并登记 host 的会话集合。"""
        if not session_id:
            return
        if run_id:
            if run_id in self._run_map:
                self._run_map.move_to_end(run_id)
            elif len(self._run_map) >= self._max_runs:
                self._run_map.popitem(last=False)
            self._run_map[run_id] = session_id

        if host_id:
            sset = self._host_sessions.get(host_id)
            if sset is None:
                if len(self._host_sessions) >= self._max_hosts:
                    self._host_sessions.popitem(last=False)
                sset = OrderedDict()
                self._host_sessions[host_id] = sset
            else:
                self._host_sessions.move_to_end(host_id)
            sset[session_id] = None
            sset.move_to_end(session_id)

    # ── approval_request 到达时解析真实会话键 ──
    def resolve(self, run_id: str, host_id: str, explicit_session_id: str = "") -> Resolution:
        # 1) 插件直传 sessionId —— 最高优先级
        if explicit_session_id:
            return Resolution(explicit_session_id, "plugin", True)

        # 2) run_map 精确命中
        if run_id:
            sid = self._run_map.get(run_id)
            if sid:
                self._run_map.move_to_end(run_id)
                return Resolution(sid, "run_map", True)

        # 3) host 兜底 —— 仅当该 host 恰好只有一个已知会话(单会话安全)
        sole = self._host_single_session(host_id)
        if sole is not None:
            return Resolution(sole, "host_fallback", True)

        # 4) 安全降级:用 runId 兜底,明确标不可靠(门照常拦,跨步关联低置信)
        return Resolution(run_id, "runid_fallback", False)

    def _host_single_session(self, host_id: str) -> str | None:
        """该 host 恰好只有一个已知会话则返回它,否则 None(0 个或并发多个均不兜底)。"""
        if not host_id:
            return None
        sset = self._host_sessions.get(host_id)
        if not sset or len(sset) != 1:
            return None
        return next(iter(sset))
