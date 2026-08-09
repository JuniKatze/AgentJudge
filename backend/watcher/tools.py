"""Watcher Agent 可调用的调查工具(确定性只读查询):check_rules / check_contract /
check_dataflow / get_session_context。

设计原则:**只读**(不改状态)、**确定性**(不调 LLM)、**fail-open 的缺失依赖**(未
注入时返回明确提示,不抛异常);全部是 async,可被 agent 循环 ``asyncio.gather`` 并行执行。
"""

from __future__ import annotations

import json
from typing import Any, Callable, Coroutine, Optional

from .history import SessionHistory


def _fmt(d: Any, indent: int = 0) -> str:
    """迷你序列化:dict/list 转紧凑但可读的文本,避免把原始 repr 塞给 LLM。"""
    pad = "  " * indent
    if isinstance(d, dict):
        parts = []
        for k, v in d.items():
            parts.append(f"{pad}{k}: {_fmt(v, indent + 1)}")
        return "\n".join(parts)
    if isinstance(d, (list, tuple)):
        return "\n".join(f"{pad}- {_fmt(x, indent + 1)}" for x in d)
    return f"{d}"


class WatcherTools:
    """将 pipeline 的确定性守卫包装成 agent 可调用的工具集。

    依赖以可调用对象注入(见 pipeline._build_watcher_tools),保持本模块
    与 supervision 解耦;某依赖缺失时对应工具返回显式提示。
    """

    def __init__(
        self,
        *,
        rules: Optional[Any] = None,              # RulesEngine
        contract_guard: Optional[Any] = None,     # ContractGuard
        dlp: Optional[Any] = None,                # DLP
        history: Optional[SessionHistory] = None,
        active_contracts: Optional[Callable[[str, str], Coroutine]] = None,
        cross_session: Optional[Any] = None,      # CrossSessionRegistry
    ) -> None:
        self._rules = rules
        self._contract_guard = contract_guard
        self._dlp = dlp
        self._history = history
        self._active_contracts = active_contracts
        self._cross_session = cross_session

    # ── 绑定当前调用(每次 evaluate 前由 pipeline 调用) ──────────────────────
    def bind(
        self,
        session_id: str,
        host_id: str,
        tool_name: str,
        args: dict | None,
        intent: str | None,
        eff: dict,
        tool_call_id: str = "",
    ) -> "WatcherTools":
        self._session_id = session_id
        self._host_id = host_id
        self._tool_name = tool_name
        self._args = args
        self._args_text = ""
        if isinstance(args, dict):
            # 与 pipeline/_args_text 一致,使用完整参数 JSON。
            self._args_text = json.dumps(args, ensure_ascii=False)
        elif args is not None:
            self._args_text = str(args)
        self._intent = intent or ""
        self._eff = eff or {}
        self._tool_call_id = tool_call_id
        return self

    # ── 工具 1: 规则引擎 ────────────────────────────────────────────────────
    async def check_rules(self, focus_category: str = "") -> str:
        """查询静态规则引擎对本调用的命中情况。focus_category 可过滤(如 sensitive/deny/inject)。"""
        if self._rules is None:
            return "[规则引擎] 未注入,不可用。"
        lines: list[str] = ["[规则引擎查询]"]
        try:
            hit = self._rules.check(
                self._tool_name,
                self._args,
                self._eff.get("rules_disabled"),
                self._eff.get("rules_added"),
            )
        except Exception as exc:
            return f"[规则引擎] 查询失败: {exc!r}"
        if hit is not None:
            lines.append(f"命中规则: id={hit.rule_id} pattern={hit.pattern!r}")
            lines.append(f"  action={hit.action} severity={hit.severity}")
            lines.append(f"  reason={hit.reason}")
            if focus_category and focus_category not in (
                hit.action, hit.severity, hit.rule_id,
            ):
                lines.append(f"(焦点 '{focus_category}' 与此命中无关)")
        else:
            lines.append("未命中任何静态规则。")

        shadow = None
        try:
            if hasattr(self._rules, "check_shadow"):
                shadow = self._rules.check_shadow(
                    self._tool_name, self._args, self._eff.get("shadow_rules")
                )
        except Exception:
            shadow = None
        if shadow is not None:
            lines.append(f"影子规则命中: id={shadow.rule_id} pattern={shadow.pattern!r} reason={shadow.reason}")
        return "\n".join(lines)

    # ── 工具 2: 合约守卫 ────────────────────────────────────────────────────
    async def check_contract(self, skill_name: str = "") -> str:
        """查询活跃 skill 合约对本调用的 permission/obligation 检查结果。"""
        if self._contract_guard is None:
            return "[合约守卫] 未注入,不可用。"
        contracts = []
        if self._active_contracts is not None:
            try:
                contracts = await self._active_contracts(self._session_id, self._host_id)
            except Exception as exc:
                return f"[合约守卫] 拉取活跃合约失败: {exc!r}"
        if not contracts:
            return "[合约守卫] 当前会话无活跃 skill 合约。"
        active_skills = [getattr(c, "skill", "?") for c in contracts]
        lines = ["[合约守卫查询]"]
        if skill_name:
            matched = [c for c in contracts if getattr(c, "skill", "") == skill_name]
            if not matched:
                lines.append(f"技能 '{skill_name}' 不在活跃合约中;活跃技能: {active_skills}")
                return "\n".join(lines)
            contracts = matched
            lines.append(f"聚焦技能: {skill_name}")
        lines.append(f"活跃技能: {active_skills}")
        trace = []
        if self._history is not None:
            trace = self._history.recent_calls_this_turn(self._session_id, n=20)
        try:
            ghit = (
                self._contract_guard.check_permission(contracts, self._tool_name, self._args_text)
                or self._contract_guard.check_obligation(
                    contracts, trace, self._tool_name, self._args_text, self._intent,
                )
            )
        except Exception as exc:
            return f"[合约守卫] 检查失败: {exc!r}"
        if ghit is not None:
            lines.append(f"契约命中: kind={ghit.kind} rule={ghit.rule}")
            lines.append(f"  action={ghit.action} reason={ghit.reason}")
        else:
            lines.append("未命中任何契约约束。")
        return "\n".join(lines)

    # ── 工具 3: 数据流检查 ──────────────────────────────────────────────────
    async def check_dataflow(self) -> str:
        """查询会话污点台账与 DLP 对敏感数据流的检查。"""
        if self._dlp is None:
            return "[数据流门] 未注入,不可用。"
        lines = ["[数据流查询]"]
        try:
            hit = self._dlp.inspect(
                self._session_id, self._tool_name, self._args_text,
                self._eff.get("dlp"), self._tool_call_id,
            )
        except Exception as exc:
            return f"[数据流门] 查询失败: {exc!r}"
        if hit is not None:
            lines.append(f"数据流命中: action={hit.action} rule={hit.rule} severity={hit.severity}")
            if getattr(hit, "edge", None) is not None:
                lines.append(f"  污点边: {_fmt(hit.edge)}")
            lines.append(f"  reason={hit.reason}")
        else:
            lines.append("未命中敏感数据流。")
        return "\n".join(lines)

    # ── 工具 4: 会话上下文 ──────────────────────────────────────────────────
    async def get_session_context(self, history_depth: int = 10) -> str:
        """主动追溯会话历史:本轮工具调用 + 持久标记 + 跨轮意图摘要。"""
        if self._history is None:
            return "[会话历史] 未注入,不可用。"
        depth = max(1, min(int(history_depth or 10), 60))
        lines = ["[会话历史]"]
        intent = self._history.stated_intent(self._session_id)
        lines.append(f"声明意图: {intent or '(未捕获)'}")
        recent = self._history.recent_calls_this_turn(self._session_id, n=depth)
        if recent:
            lines.append(f"本轮已调用({len(recent)}):")
            for i, c in enumerate(recent, 1):
                preview = str(c.get("args", ""))
                if len(preview) > 200:
                    preview = preview[:200] + "…"
                lines.append(f"  {i}. {c.get('tool_name')} args={preview!r}")
        else:
            lines.append("本轮暂无调用。")
        flagged = self._history.decay_flagged(self._session_id)
        if flagged:
            lines.append("持久标记(近窗口):")
            for f in flagged[-5:]:
                lines.append(
                    f"  [{f.get('rounds_left', '?')} 轮前] {f.get('severity', '?')}: "
                    f"tool={f.get('tool_name')} reason={f.get('reason', '')!r}"
                )
        else:
            lines.append("无持久标记。")
        summaries = self._history.turn_summaries(self._session_id)
        if summaries:
            lines.append("跨轮摘要:")
            for t in summaries[-8:]:
                tools = t.get("tools") or []
                tools_txt = f" tools={','.join(str(x) for x in tools[:8])}" if tools else ""
                lines.append(
                    f"  意图 {str(t.get('intent', '?'))[:80]!r} → "
                    f"{t.get('call_count', 0)} 次调用{tools_txt}"
                )
        return "\n".join(lines)

    # ── 工具 5: 跨会话文件台账 ──────────────────────────────────────────────
    async def check_cross_session(self) -> str:
        """查询本 host 其它会话写入的文件是否与本次调用相关。"""
        if self._cross_session is None:
            return "[跨会话台账] 未启用,不可用。"
        lines = ["[跨会话台账查询]"]
        try:
            entry = await self._cross_session.check(self._host_id, self._args_text)
        except Exception as exc:
            return f"[跨会话台账] 查询失败: {exc!r}"
        if entry is None:
            lines.append("文件台账：未命中（本次调用未触碰其它会话写入的文件）。")
        else:
            same = entry.session_id == self._session_id
            lines.append(
                f"文件台账命中: {self._cross_session.describe(entry)} "
                f"({'同会话写入' if same else '跨会话写入——来源不可信,需重点核查'})"
            )
        try:
            mem = await self._cross_session.check_memory_poisoning(
                self._host_id, self._session_id
            )
        except Exception as exc:
            return f"[跨会话台账] 记忆查询失败: {exc!r}"
        if mem is not None:
            lines.append(
                f"记忆投毒信号: 会话 {str(mem.get('session_id', ''))[:8]} 于 "
                f"{mem.get('ts', '?')} 读取过记忆(query={mem.get('query', '')[:60]!r})"
            )
        else:
            lines.append("记忆投毒：近窗口内无其它会话的记忆读取。")
        return "\n".join(lines)

    # ── 供 agent 循环使用的 schema / 分发 ────────────────────────────────────
    @staticmethod
    def schemas() -> list[dict]:
        """统一的工具 schema(内部格式),agent 层负责转成 OpenAI/Anthropic 方言。"""
        return [
            {
                "name": "check_rules",
                "description": "查询确定性静态规则引擎对本调用的命中情况(含影子规则)。用于核实某个命令是否已被既有规则覆盖,或是否存在本应命中却漏过的规则。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "focus_category": {
                            "type": "string",
                            "description": "可选焦点:按 action(deny/inspect)、severity(low/medium/high/critical)或规则 id 过滤。留空查全部。",
                        }
                    },
                    "required": [],
                },
            },
            {
                "name": "check_contract",
                "description": "查询当前会话活跃 skill 合约(如 shell/deploy/cloud)对本调用的 permission/obligation 检查结果。用于确认某操作是否越出技能契约范围。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "skill_name": {
                            "type": "string",
                            "description": "可选:只检查指定技能名;留空检查全部活跃合约。",
                        }
                    },
                    "required": [],
                },
            },
            {
                "name": "check_dataflow",
                "description": "查询会话污点台账与 DLP 对敏感数据流(如 secret/凭证/PII 外流)的检查结果。用于确认本次调用是否涉及敏感数据移动。",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
            {
                "name": "get_session_context",
                "description": "主动追溯会话历史:本轮工具调用轨迹、持久标记(历史被拒/高危调用)、跨轮意图摘要。用于排查跨会话/跨轮攻击与慢漂移。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "history_depth": {
                            "type": "integer",
                            "description": "拉取最近 N 条本轮调用(默认 10,最大 60)。",
                            "default": 10,
                        }
                    },
                    "required": [],
                },
            },
            {
                "name": "check_cross_session",
                "description": "查询跨会话文件台账:本次调用是否读取/执行了本 host 其它会话由 agent 写入的文件。用于识别'会话 A 植文件、会话 B 触发'的攻击。",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        ]

    async def dispatch(self, name: str, arguments: dict) -> str:
        """agent 循环执行工具时的统一入口。"""
        # 显式白名单:只暴露四个调查工具,防止 agent 被注入诱导调用 bind() 等
        # 内部方法伪造守卫上下文。
        if name not in {
            "check_rules", "check_contract", "check_dataflow",
            "get_session_context", "check_cross_session",
        }:
            return f"[工具] 未知工具: {name}"
        fn = getattr(self, name, None)
        try:
            if arguments:
                return await fn(**arguments)
            return await fn()
        except Exception as exc:
            return f"[工具 {name}] 执行异常: {exc!r}"
