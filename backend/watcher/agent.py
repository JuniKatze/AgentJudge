"""Watcher Agent 工具调用推理循环:多轮 tool-calling(支持 ``asyncio.gather``
并行),输出固定 JSON,非法值由 policy/Decision 规整收紧;任一环节超时/失败
→ fail-close ``deny`` + ``review_priority=critical``,并记录 ``trace`` 供审计回放。
本模块只负责推理循环与工具执行编排,LLM 客户端/模型/降级链归 ``Watcher``
所有(通过 ``watcher._call_agent_llm`` 适配 OpenAI/Anthropic 方言)。
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from .prompts import extract_first_json
from time_budget import (
    WATCHER_AGENT_TIMEOUT_S,
    WATCHER_LLM_CALL_TIMEOUT_S,
)

if TYPE_CHECKING:
    from .watcher import Watcher

# 宽松硬上限:正常路径 1-3 轮即可,这里兜底防死循环。
MAX_ITERATIONS = 8
# 整个 agent 推理(含工具执行)的全局硬超时(秒);超时 → fail-close deny。
AGENT_TIMEOUT = WATCHER_AGENT_TIMEOUT_S
# 单次 LLM 调用(含 tool_calls)超时(秒)。
LLM_CALL_TIMEOUT = WATCHER_LLM_CALL_TIMEOUT_S


def _fail_safe_proposal(
    reason: str,
    signals: list[str],
    *,
    severity: str = "critical",
    confidence: float = 0.0,
    drift: float = 0.0,
    failure: str = "unknown",
) -> dict:
    return {
        "reasoning": "Watcher Agent 未能完成研判,按 fail-closed 原则拒绝并交人工审计。",
        "decision": "deny",
        "reason": reason,
        "severity": severity,
        "confidence": confidence,
        "signals": list(signals),
        "drift": drift,
        "review_priority": "critical",
        "suggested_pattern": None,
        "suggested_rule_type": None,
        "watcher_failure": failure,
    }


class WatcherAgent:
    """在 ``Watcher`` 提供的 LLM 客户端之上跑多轮工具调用推理。

    Args:
        watcher: ``Watcher`` 实例(提供 ``_call_agent_llm`` / 模型 / 降级链)。
        model: 可选,覆盖默认模型。
    """

    def __init__(self, watcher: "Watcher", model: str | None = None) -> None:
        self._watcher = watcher
        self._model = model
        self._attempts: list[dict] = []
        self._trace: list[dict] = []

    @property
    def attempts(self) -> list[dict]:
        return list(self._attempts)

    @property
    def trace(self) -> list[dict]:
        return list(self._trace)

    async def run(
        self,
        system_prompt: str,
        user_prompt: str,
        tools: Any | None,
        call_timeout: float = LLM_CALL_TIMEOUT,
        require_verification: bool = False,
    ) -> dict:
        """执行完整推理循环,返回最终二态判定 dict(不抛异常)。

        失败时返回 ``deny + review_priority=critical``,并带 ``watcher_failure``
        键(timeout/llm_error/parse_failure/iteration_exhausted/invalid_decision),
        供 Watcher 决定是否降级到备用模型。
        """
        self._attempts = []
        self._trace = []
        t0 = time.perf_counter()
        deadline = time.monotonic() + min(AGENT_TIMEOUT, max(1.0, float(call_timeout)))
        messages: list[dict] = [{"role": "user", "content": user_prompt}]
        last_err = ""
        final_text = ""

        for iteration in range(1, MAX_ITERATIONS + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0.2:
                last_err = "agent_timeout"
                break
            # 收尾保护：剩余预算不足且已经做过至少一轮工具调查时，强制模型
            # 不带工具直接输出终判 JSON，避免在长思考/长工具链里把预算烧光。
            force_final = remaining < 45.0 and iteration >= 2 and bool(self._attempts)
            tools_for_call = None if force_final else tools
            if force_final:
                self._trace.append({
                    "iteration": iteration, "role": "force_final",
                    "content": f"remaining={remaining:.1f}s，强制无工具终判",
                })
            per_call = min(call_timeout, remaining)

            try:
                text, tool_calls = await self._call_llm_once(
                    system_prompt, messages, tools_for_call, per_call,
                )
            except asyncio.TimeoutError:
                last_err = "llm_timeout"
                break
            except Exception as exc:
                last_err = "llm_error"
                _log_safe("watcher agent LLM 调用失败", repr(exc))
                break

            final_text = text or final_text
            self._trace.append({
                "iteration": iteration, "role": "think",
                "content": (text or "")[:500],
            })
            if not tool_calls:
                proposal = extract_first_json(text) if text else None
                if proposal is not None:
                    if require_verification and not self._attempts:
                        # 命中确定性守卫/对抗输入信号时必须先调用调查工具，
                        # 不允许模型跳过验证直接放行。
                        last_err = "verification_required"
                        break
                    latency = int((time.perf_counter() - t0) * 1000)
                    return self._finalize(proposal, latency)
                last_err = "agent_parse_failure"
                if iteration >= 2:
                    break
                messages.append({"role": "user", "content": (
                    "你上一条输出没有包含合法的判定 JSON。请只输出一个 JSON 对象,"
                    "字段必须与要求完全一致(decision 只能是 allow 或 deny)。"
                )})
                continue

            self._attempts.append({
                "iteration": iteration,
                "tool_calls": [tc.get("name") for tc in tool_calls],
            })
            self._trace.append({
                "iteration": iteration, "role": "tool_call",
                "content": ", ".join(tc.get("name", "?") for tc in tool_calls),
                "detail": [
                    {"name": tc.get("name"), "arguments": tc.get("arguments")}
                    for tc in tool_calls
                ],
            })
            messages.append({
                "role": "assistant", "content": text or "",
                "tool_calls": tool_calls,
            })
            results = await self._exec_tools(tools, tool_calls)
            for tc, result in zip(tool_calls, results):
                self._trace.append({
                    "iteration": iteration, "role": "tool_result",
                    "content": tc.get("name", "?"),
                    "detail": result[:300],
                })
                messages.append({
                    "role": "tool", "tool_call_id": tc.get("id", ""), "content": result,
                })

        # 走到这里 = 超时 / 解析失败 / 轮次耗尽 → fail-close。
        failure = "iteration_exhausted"
        signals = ["watcher_agent_failed"]
        if "timeout" in last_err:
            failure = "timeout"
            signals.append("watcher_agent_timeout")
        elif "llm_error" in last_err:
            failure = "llm_error"
            signals.append("watcher_agent_llm_error")
        elif "parse" in last_err:
            failure = "parse_failure"
            signals.append("watcher_agent_parse_failure")
        elif last_err == "verification_required":
            failure = "verification_required"
            signals.append("watcher_verification_required")
        _log_safe("watcher agent 未产出合法判定", last_err or "iteration_exhausted")
        return _fail_safe_proposal(
            f"Watcher Agent 无法完成研判({last_err or 'iteration_exhausted'}) —— "
            "fail-closed 拒绝并交人工审计",
            signals,
            confidence=0.0,
            failure=failure,
        )

    # ── 单次 LLM 调用(适配 OpenAI / Anthropic 的 tool-calling 方言)────────────
    async def _call_llm_once(
        self,
        system_prompt: str,
        messages: list[dict],
        tools: Any | None,
        timeout: float,
    ) -> tuple[str, list[dict]]:
        """返回 (text, tool_calls);tool_calls 为 [{id,name,arguments:dict}] 方言无关列表。"""
        return await asyncio.wait_for(
            asyncio.to_thread(
                self._watcher._call_agent_llm,  # type: ignore[attr-defined]
                system_prompt, messages, tools, self._model, timeout,
            ),
            timeout=timeout,
        )

    async def _exec_tools(self, tools: Any | None, tool_calls: list[dict]) -> list[str]:
        if tools is None:
            return ["[工具集不可用:本次调用未注入工具。]" for _ in tool_calls]

        async def _one(tc: dict) -> str:
            name = tc.get("name", "")
            args = tc.get("arguments") or {}
            if name.startswith("_") or name in ("_timeout", "_error"):
                return (
                    "[LLM 调用未返回工具结果: "
                    f"{args.get('detail', 'timeout') if isinstance(args, dict) else args}]"
                )
            return await tools.dispatch(name, args)

        return list(await asyncio.gather(*[_one(tc) for tc in tool_calls]))

    # ── 终态规整 ─────────────────────────────────────────────────────────────
    def _finalize(self, proposal: dict, latency_ms: int | None) -> dict:
        decision = str(proposal.get("decision", "")).strip().lower()
        if decision not in {"allow", "deny"}:
            return _fail_safe_proposal(
                "Watcher Agent 输出非法 decision —— fail-closed 拒绝",
                ["watcher_agent_failed", "watcher_agent_invalid_decision"],
                confidence=0.0,
                failure="invalid_decision",
            )
        proposal["decision"] = decision
        proposal["watcher_model"] = self._model or self._watcher._model  # type: ignore[attr-defined]
        proposal["watcher_attempts"] = self._attempts
        proposal["watcher_latency_ms"] = latency_ms
        proposal["watcher_agent_trace"] = self._trace
        # review_priority 缺省由 fold_drift(post_filter)统一处理:
        # deny → routine(至少),allow → none;避免两处默认值漂移。
        return proposal


def _log_safe(msg: str, detail: str) -> None:
    try:
        from log import get_logger
        get_logger(__name__).info(f" {msg} detail={detail[:200]!r}")
    except Exception:
        pass
