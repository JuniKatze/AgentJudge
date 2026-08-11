"""Watcher Agent 工具调用推理循环:多轮 tool-calling(支持 ``asyncio.gather``
并行),输出固定 JSON,非法值由 policy 规整收紧;供应商明确报错或内部失败
→ fail-close ``deny`` + ``review_priority=critical``,并记录 ``trace`` 供审计回放。
本模块只负责推理循环与工具执行编排,LLM 客户端/模型/降级链归 ``Watcher``
所有(通过 ``watcher._call_agent_llm`` 适配 OpenAI/Anthropic 方言)。
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

from log import get_logger
from .prompts import extract_first_json

if TYPE_CHECKING:
    from .watcher import Watcher

_log = get_logger(__name__)

# 宽松硬上限:正常路径 1-3 轮即可,这里兜底防死循环。
MAX_ITERATIONS = 8
T = TypeVar("T")


async def _run_sync_abandonable(
    fn: Callable[..., T], *args: Any, thread_name: str,
) -> T:
    """Run a synchronous SDK call without making cancellation block shutdown.

    Python cannot stop a thread that is inside a vendor SDK. This daemon bridge
    lets an explicit user or lifecycle cancellation abandon the wait safely.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[T] = loop.create_future()
    context = contextvars.copy_context()

    def settle(result: T | None, error: BaseException | None) -> None:
        if future.done():
            return
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)  # type: ignore[arg-type]

    def worker() -> None:
        try:
            result = context.run(fn, *args)
        except BaseException as exc:
            result = None
            error: BaseException | None = exc
        else:
            error = None
        try:
            loop.call_soon_threadsafe(settle, result, error)
        except RuntimeError:
            # The caller was cancelled and its event loop is already closed.
            return

    threading.Thread(
        target=worker,
        name=thread_name,
        daemon=True,
    ).start()
    return await future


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


def _provider_error_category(exc: BaseException) -> str:
    """Return a stable, low-cardinality cause without persisting error text."""
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return "provider_timeout"
    if any(token in name for token in ("connection", "connect", "network", "dns")):
        return "provider_network"
    if any(token in name for token in ("ratelimit", "status", "response", "apierror")):
        return "provider_http"
    return "provider_error"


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
        self._llm_calls: list[dict] = []
        self._tool_latency_ms = 0
        self._tool_tasks: dict[str, asyncio.Task[str]] = {}

    @property
    def attempts(self) -> list[dict]:
        return list(self._attempts)

    @property
    def trace(self) -> list[dict]:
        return list(self._trace)

    @property
    def llm_calls(self) -> list[dict]:
        return list(self._llm_calls)

    @property
    def tool_latency_ms(self) -> int:
        return self._tool_latency_ms

    async def run(
        self,
        system_prompt: str,
        user_prompt: str,
        tools: Any | None,
        require_verification: bool = False,
        progress=None,
    ) -> dict:
        """执行完整推理循环,返回最终二态判定 dict(不抛异常)。

        失败时返回 ``deny + review_priority=critical``,并带 ``watcher_failure``
        键(timeout/llm_error/parse_failure/iteration_exhausted/invalid_decision),
        供 Watcher 决定是否降级到备用模型。
        """
        self._attempts = []
        self._trace = []
        self._llm_calls = []
        self._tool_latency_ms = 0
        self._tool_tasks = {}
        t0 = time.perf_counter()
        messages: list[dict] = [{"role": "user", "content": user_prompt}]
        last_err = ""
        final_text = ""
        parse_corrections = 0

        for iteration in range(1, MAX_ITERATIONS + 1):
            tools_for_call = (
                None
                if last_err in {"agent_parse_failure", "agent_invalid_decision"}
                else tools
            )
            if progress is not None:
                emitted = progress({"phase": "watcher_reasoning", "iteration": iteration})
                if inspect.isawaitable(emitted):
                    await emitted

            llm_started = time.perf_counter()
            call_metric = {
                "iteration": iteration,
                "phase": "investigate" if tools_for_call is not None else "finalize",
            }
            try:
                text, tool_calls = await self._call_llm_once(
                    system_prompt, messages, tools_for_call,
                )
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                call_metric.update({
                    "status": "timeout",
                    "cause": "provider_timeout",
                    "error_class": "TimeoutError",
                    "latency_ms": int((time.perf_counter() - llm_started) * 1000),
                })
                self._llm_calls.append(call_metric)
                last_err = "llm_timeout"
                break
            except Exception as exc:
                call_metric.update({
                    "status": "error",
                    "cause": _provider_error_category(exc),
                    "error_class": type(exc).__name__[:80],
                    "latency_ms": int((time.perf_counter() - llm_started) * 1000),
                })
                self._llm_calls.append(call_metric)
                last_err = "llm_error"
                _log_safe("watcher agent LLM 调用失败", repr(exc))
                break
            else:
                call_metric.update({
                    "status": "ok",
                    "cause": "none",
                    "error_class": "",
                    "latency_ms": int((time.perf_counter() - llm_started) * 1000),
                    "tool_calls": len(tool_calls),
                    "has_text": bool(text),
                })
                self._llm_calls.append(call_metric)

            final_text = text or final_text
            self._trace.append({
                "iteration": iteration, "role": "think",
                "content": (text or "")[:500],
            })
            if not tool_calls:
                if progress is not None:
                    emitted = progress({"phase": "finalizing", "iteration": iteration})
                    if inspect.isawaitable(emitted):
                        await emitted
                proposal = extract_first_json(text) if text else None
                if proposal is not None:
                    if require_verification and not self._attempts:
                        # 命中确定性守卫/对抗输入信号时必须先调用调查工具，
                        # 不允许模型跳过验证直接放行。
                        last_err = "verification_required"
                        break
                    decision = str(proposal.get("decision", "")).strip().lower()
                    if decision not in {"allow", "deny"}:
                        last_err = "agent_invalid_decision"
                        if parse_corrections >= 1:
                            break
                        parse_corrections += 1
                        messages.append({"role": "user", "content": (
                            "你上一条 JSON 的 decision 不是 allow 或 deny。"
                            "请只输出一个合法 JSON 对象，不要调用工具。"
                        )})
                        continue
                    latency = int((time.perf_counter() - t0) * 1000)
                    return self._finalize(proposal, latency)
                last_err = "agent_parse_failure"
                if parse_corrections >= 1:
                    break
                parse_corrections += 1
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
            tool_started = time.perf_counter()
            results = await self._exec_tools(tools, tool_calls)
            self._tool_latency_ms += int((time.perf_counter() - tool_started) * 1000)
            for tc, result in zip(tool_calls, results):
                self._trace.append({
                    "iteration": iteration, "role": "tool_result",
                    "content": tc.get("name", "?"),
                    "detail": result[:300],
                })
                messages.append({
                    "role": "tool", "tool_call_id": tc.get("id", ""), "content": result,
                })

        # 走到这里 = 调用错误 / 解析失败 / 轮次耗尽 → fail-close。
        failure = "iteration_exhausted"
        signals = ["watcher_agent_failed"]
        if "timeout" in last_err:
            failure = "timeout"
            signals.append("watcher_agent_timeout")
        elif "llm_error" in last_err:
            failure = "llm_error"
            signals.append("watcher_agent_llm_error")
        elif "parse" in last_err or "invalid_decision" in last_err:
            failure = "parse_failure"
            signals.append(
                "watcher_agent_invalid_decision"
                if "invalid_decision" in last_err
                else "watcher_agent_parse_failure"
            )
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
    ) -> tuple[str, list[dict]]:
        """返回 (text, tool_calls);tool_calls 为 [{id,name,arguments:dict}] 方言无关列表。"""
        model = self._model or "default"
        safe_model = "".join(
            char if char.isalnum() or char in "-_." else "-" for char in model
        )
        return await _run_sync_abandonable(
            self._watcher._call_agent_llm,  # type: ignore[attr-defined]
            system_prompt,
            messages,
            tools,
            self._model,
            thread_name=f"watcher-llm-{safe_model}"[:80],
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
            try:
                cache_key = f"{name}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
            except (TypeError, ValueError):
                cache_key = f"{name}:{args!r}"
            existing = self._tool_tasks.get(cache_key)
            if existing is not None:
                return await existing
            task = asyncio.create_task(tools.dispatch(name, args))
            self._tool_tasks[cache_key] = task
            return await task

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
        return proposal


def _log_safe(msg: str, detail: str) -> None:
    _log.info(" %s detail=%r", msg, detail[:200])
