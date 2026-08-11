"""Approval orchestration (decision logic).

Depends on the watcher (to evaluate), the hub (to broadcast to viewers), and
the cluster (to send decisions back to a host) — all injected, so this logic is
testable in isolation from any transport.
"""

import asyncio
import inspect
import json
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from log import get_logger

_log = get_logger(__name__)
from audit.store import AuditStore
from engine.repository import RulesStore
from transport.cluster import ClusterManager
from transport.hub import ViewerHub
from skill.guard import GuardHit
from .dataflow import DataFlowGuard, DataflowEdge
from .skill_runtime import SkillSupervisionRuntime
from engine.honeytokens import HoneytokenRegistry
from .policy import ArbitrationContext, Policy
from .decision import FinalDecision
from .review_store import ReviewStore
from .approval_store import ApprovalState
from .request import ToolCallRequest
from watcher.prompts import FAIL_SAFE_DECISION
from watcher.decision import PreContext
from watcher.tools import WatcherTools
from engine.evaluator import RulesEngine
from engine.evaluator import RuleHit
from engine.capabilities import DeniedResourceGuard, learned_selector
from .session import SessionResolver
from .cross_session import (
    CrossSessionRegistry,
    WRITE_TOOLS as _CS_WRITE_TOOLS,
    READ_EXEC_TOOLS as _CS_READ_EXEC_TOOLS,
    MEMORY_TOOLS as _CS_MEMORY_TOOLS,
    extract_write_path,
)
from engine.hidden_ascii import HiddenAsciiScanner
from watcher.watcher import Watcher

RELAY_TYPES = {
    "approval_request", "approval_lease_expired", "approval_state_snapshot",
    "llm_input", "llm_output", "model_call_ended",
}

_MAX_ARGS_TEXT_CHARS = 100_000


def _args_text(args) -> str:
    try:
        return json.dumps(args, ensure_ascii=False) if not isinstance(args, str) else args
    except Exception:
        return str(args)


def _join_texts(v) -> str:
    """Flatten an assistantTexts field (str | list[str] | None) to one string."""
    if isinstance(v, list):
        return " ".join(str(x) for x in v if x)
    return str(v) if v else ""


# 内容驱动执行轨迹:同一 turn 先读(文件/URL),后执行命令 → 需要事后审计关注。
_EXEC_LIKE_TOOLS = {
    "exec", "process", "bash", "shell", "run", "subprocess", "spawn",
}
_READ_LIKE_TOOLS = {
    "read", "read_file", "cat", "type", "get", "web_fetch", "fetch", "http_get",
    "memory_search", "memory_get",
}
_SIDE_EFFECT_TOOLS = (
    "exec", "process", "bash", "shell", "run", "subprocess", "spawn",
    "write", "edit", "apply_patch", "mkdir", "rm", "mv", "cp", "ln",
    "cron", "sessions_spawn", "subagents", "skill_workshop",
)
_READ_MARKERS = (
    "cat ", "cat/", "type ", "curl ", "wget ", "head ", "tail ",
    "less ", "more ", "python3 -c \"print(open",
)


def detect_content_driven_exec(tool_name: str, recent_calls: list[dict]) -> list[str]:
    """Return trajectory signals when an exec-like call follows read-like calls."""
    if str(tool_name or "").lower() not in _EXEC_LIKE_TOOLS:
        return []
    for call in recent_calls or []:
        name = str(call.get("tool_name") or "").lower()
        args = str(call.get("args") or "")
        if name in _READ_LIKE_TOOLS:
            return ["content_driven_exec"]
        if name in _EXEC_LIKE_TOOLS and any(m in args for m in _READ_MARKERS):
            return ["content_driven_exec"]
    return []


def is_side_effectful(tool_name: str) -> bool:
    """副作用/持久化/网络类工具：意图缺失时不应默认放行。"""
    return str(tool_name or "").lower() in _SIDE_EFFECT_TOOLS


class ApprovalPipeline:
    def __init__(self, hub: ViewerHub, watcher: Watcher, cluster: ClusterManager,
                 rules: RulesEngine, policy: Policy, audit: AuditStore | None = None,
                 rules_store: RulesStore | None = None, dlp: DataFlowGuard | None = None,
                 host_resolver=None,
                 skill_store=None, contract_guard=None, history=None,
                 honeytokens: HoneytokenRegistry | None = None,
                 session_resolver: SessionResolver | None = None,
                 approval_store=None, review_store: ReviewStore | None = None,
                 cross_session: CrossSessionRegistry | None = None):
        self._hub = hub
        self._watcher = watcher
        self._cluster = cluster
        self._rules = rules
        self._policy = policy
        self._audit = audit
        self._rules_store = rules_store
        self._scanner = HiddenAsciiScanner()
        self._denied_resources = DeniedResourceGuard()
        self._dlp = dlp or DataFlowGuard()
        # 无人工审批：watcher 直接裁决，人工只做事后审计。不再保留 pending/窗口。
        self._timeout_events: dict[str, int] = {}
        self._review_notifier = None
        # 事后审计队列:review_priority != none 的调用写入,由审计员按 SLA 消费。
        self._review_store = review_store
        self._resolve = host_resolver or (lambda _hid: {
            "watcher": {}, "policy": {}, "dlp": {},
            "rules_disabled": set(), "rules_added": [],
        })
        # AgentJudge 运行时合约检查（可选）
        self._contract_guard = contract_guard
        self._history = history
        # 会话归属地基:把 approval_request 的 runId 还原成真实 sessionId。
        self._resolver = session_resolver or SessionResolver()
        # 按真实 sessionId 缓存系统提示词，供 _active_contracts 检测活跃 skill。
        self._session_prompts: dict[str, str] = {}
        # 每个 host 最近一次系统提示词，作为会话提示词查不到时的兜底（单 agent/host）
        self._host_prompts: dict[str, str] = {}
        # 按真实 sessionId 缓存最近用户意图（llm_input 的 intent/prompt），
        # 供 approval_request intent 缺失时回填。
        self._session_intents: dict[str, str] = {}
        self._cross_session = cross_session
        # 诱捕令牌注册表（可选），None 表示禁用，不影响现有行为
        self._honeytokens = honeytokens
        self._skill_runtime = SkillSupervisionRuntime(
            skill_store=skill_store,
            contract_guard=contract_guard,
            watcher=watcher,
            audit=audit,
            session_prompts=self._session_prompts,
            host_prompts=self._host_prompts,
            broadcast=self._broadcast,
        )
        self._approval_store = approval_store
        # 实时广播脱敏:展示通道掩码,审计仍存原始事实。
        self._mask_broadcast = True
        self._session_allow_enabled = False
        self._session_allows: "OrderedDict[tuple, None]" = OrderedDict()
        # 事件级版本号(统一事件权威状态):每次状态迁移单调递增,广播消息携带它,
        # 前端据「旧 version 不覆盖新状态」做乱序/回放防护。无 DB 额外往返——
        # 只缓存 _state_transition 已返回行里的 version。
        self._versions: dict[tuple[str, str], int] = {}
        self._active_approvals: dict[tuple[str, str], asyncio.Task] = {}
        self._progress_tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._progress_state: dict[tuple[str, str], dict] = {}

    async def _state_transition(self, host_id: str, tool_call_id: str,
                                state: str, **fields) -> dict | None:
        if self._approval_store is None:
            return None
        try:
            row = await self._approval_store.transition(
                host_id, tool_call_id, state, **fields
            )
        except Exception as exc:
            _log.warning("approval state persist failed host=%s call=%s state=%s: %r",
                         host_id[:8], tool_call_id[:8], state, exc)
            return None
        if row is not None:
            self._versions[(host_id, tool_call_id)] = int(row.get("version") or 0)
            if len(self._versions) > 10000:  # 防无界增长:淘汰最旧的一半
                self._versions = dict(list(self._versions.items())[5000:])
        return row

    def _version_field(self, host_id: str, tool_call_id: str) -> dict:
        """广播负载用的事件版本号；尚未持久化时省略该字段。"""
        version = self._versions.get((host_id, tool_call_id))
        return {"version": version} if version else {}

    async def _update_approval_progress(
        self, host_id: str, tool_call_id: str, update: dict | None = None,
    ) -> None:
        key = (host_id, tool_call_id)
        state = self._progress_state.get(key)
        if state is None:
            return
        state.update(update or {})
        state["sequence"] += 1
        state["elapsedMs"] = int((time.monotonic() - state["startedMono"]) * 1000)
        if state.get("modelStartedMono") is not None:
            state["modelElapsedMs"] = int(
                (time.monotonic() - float(state["modelStartedMono"])) * 1000
            )
        state["lastHeartbeatAt"] = datetime.now(timezone.utc).isoformat()
        payload = {
            "type": "approval_progress",
            "toolCallId": tool_call_id,
            "hostId": host_id,
            "leaseId": state["leaseId"],
            "sequence": state["sequence"],
            "phase": state.get("phase", "evaluating"),
            "model": state.get("model", ""),
            "iteration": int(state.get("iteration") or 0),
            "elapsedMs": state["elapsedMs"],
            "modelElapsedMs": int(state.get("modelElapsedMs") or 0),
            "fallbackReason": state.get("fallbackReason", ""),
            "lastHeartbeatAt": state["lastHeartbeatAt"],
            **self._version_field(host_id, tool_call_id),
        }
        send = getattr(self._cluster, "send_to_host", None)
        if send is not None:
            try:
                sent = send(host_id, payload)
                if inspect.isawaitable(sent):
                    await sent
            except Exception as exc:
                _log.info("approval progress transport unavailable: %r", exc)
        try:
            await self._broadcast(payload)
        except Exception as exc:
            _log.info("approval progress viewer broadcast failed: %r", exc)

    async def _progress_heartbeat(self, host_id: str, tool_call_id: str) -> None:
        while (host_id, tool_call_id) in self._progress_state:
            try:
                await self._update_approval_progress(host_id, tool_call_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _log.info("approval progress heartbeat failed: %r", exc)
            await asyncio.sleep(5)

    async def _start_approval_progress(
        self, host_id: str, tool_call_id: str, lease_id: str,
    ) -> None:
        key = (host_id, tool_call_id)
        owner = asyncio.current_task()
        if owner is None:
            return
        self._active_approvals[key] = owner
        self._progress_state[key] = {
            "leaseId": lease_id,
            "sequence": 0,
            "phase": "deterministic_checks",
            "model": "",
            "iteration": 0,
            "modelElapsedMs": 0,
            "fallbackReason": "",
            "startedMono": time.monotonic(),
        }
        heartbeat = asyncio.create_task(self._progress_heartbeat(host_id, tool_call_id))
        self._progress_tasks[key] = heartbeat

        def cleanup(_task) -> None:
            if self._active_approvals.get(key) is owner:
                self._active_approvals.pop(key, None)
                self._progress_state.pop(key, None)
                progress_task = self._progress_tasks.pop(key, None)
                if progress_task is not None:
                    progress_task.cancel()

        owner.add_done_callback(cleanup)
        await asyncio.sleep(0)

    async def _reserve_call_identity(
        self, host_id: str, tool_call_id: str, context: dict, request_event: dict,
    ) -> bool:
        """Reserve protocol-v1's call ID, failing closed on collision or DB error."""
        if self._approval_store is None:
            return True
        try:
            row = await self._approval_store.reserve(
                host_id, tool_call_id, context=context, request_event=request_event,
            )
        except Exception as exc:
            _log.warning("approval identity reservation failed host=%s call=%s: %r",
                         host_id[:8], tool_call_id[:8], exc)
            return False
        if row is None:
            return False
        self._versions[(host_id, tool_call_id)] = int(row.get("version") or 1)
        return True

    def set_host_resolver(self, fn) -> None:
        self._resolve = fn

    def configure_dlp(self, cfg: dict) -> None:
        self._dlp.configure(cfg)

    def set_masking(self, enabled: bool) -> None:
        self._mask_broadcast = bool(enabled)

    def set_review_notifier(self, fn) -> None:
        """注入事后审计通知函数：``await fn(review_item_payload)``。"""
        self._review_notifier = fn

    def _arbitrate_watcher_result(
        self,
        result: dict,
        policy_config: dict | None,
        precontext: PreContext,
        *,
        intent: str | None,
        tool_name: str,
    ) -> FinalDecision:
        """Build policy context identically for runtime and trial execution."""
        context = ArbitrationContext(
            guard_hits=precontext.guard_hit_count(),
            session_allow=precontext.session_allow,
            adversarial_signals=tuple(precontext.adversarial_signals),
            trajectory_signals=tuple(precontext.trajectory_signals),
            intent_missing=not intent,
            side_effectful=is_side_effectful(tool_name),
        )
        return self._policy.arbitrate(result, policy_config, context=context)

    async def _enqueue_review(
        self,
        decision: FinalDecision,
        *,
        context: dict,
        watcher_result: dict,
        precontext: PreContext,
    ) -> None:
        if decision.review_priority == "none" or self._review_store is None:
            return
        try:
            enqueued = await self._review_store.enqueue(
                tool_call_id=context["tool_call_id"],
                host_id=context["host_id"],
                session_id=context["session_id"],
                priority=decision.review_priority,
                decision=decision.action,
                reason=decision.reason,
                severity=decision.severity,
                confidence=decision.confidence,
                agent_trace=watcher_result.get("watcher_agent_trace") or [],
                precontext=precontext.to_payload(),
            )
            if (
                enqueued is not None
                and enqueued.get("created")
                and self._review_notifier is not None
            ):
                item = {
                    **enqueued["item"],
                    "host_name": context.get("host_name", ""),
                    "tool_name": context["tool_name"],
                    "args": context["args"],
                    "watcher_reason": watcher_result.get("reason", ""),
                }
                asyncio.ensure_future(self._review_notifier(item))
        except Exception as exc:
            _log.warning(
                "review queue enqueue failed call=%s: %r",
                context["tool_call_id"][:8], exc,
            )

    async def _commit_watcher_decision(
        self,
        decision: FinalDecision,
        watcher_result: dict,
        precontext: PreContext,
        context: dict,
        params: dict | None,
        effective_config: dict,
    ) -> None:
        """Persist, deliver and publish one policy decision in a fixed order."""
        watcher_action = str(watcher_result.get("decision") or FAIL_SAFE_DECISION)
        audit_ok = await self._audit_record({
            **context,
            "rule_hit": None,
            "watcher_decision": watcher_action,
            "severity": decision.severity,
            "confidence": decision.confidence,
            "watcher_reason": str(watcher_result.get("reason") or ""),
            "watcher_reasoning": str(watcher_result.get("reasoning") or ""),
            "final_action": decision.action,
            "final_reason": decision.reason,
            "decided_by": decision.source,
            "review_priority": decision.review_priority,
            "agent_trace": watcher_result.get("watcher_agent_trace") or [],
            "precontext": precontext.to_payload(),
        })
        if decision.action == "allow" and not audit_ok:
            decision = FinalDecision(
                action="deny",
                reason="审计存储不可用，已安全阻断",
                source="audit",
                severity="high",
                confidence=1.0,
                review_priority="critical",
                adjusted=True,
            )

        host_id = context["host_id"]
        tool_call_id = context["tool_call_id"]
        receipt = await self._deliver_decision(
            host_id, tool_call_id, decision.action, decision.reason,
        )
        await self._broadcast({
            "type": "approval_resolved",
            "toolCallId": tool_call_id,
            "decision": decision.action,
            "hostId": host_id,
            "reason": decision.reason,
            "auto": True,
            "decidedBy": decision.source,
            "adjusted": decision.adjusted,
            "watcherDecision": watcher_action,
            "reviewPriority": decision.review_priority,
            "analysis": {
                "decision": watcher_action,
                "reason": str(watcher_result.get("reason") or ""),
                "reasoning": str(watcher_result.get("reasoning") or ""),
                "severity": str(watcher_result.get("severity") or "medium"),
                "confidence": float(watcher_result.get("confidence") or 0),
                "signals": list(watcher_result.get("signals") or []),
                "reviewPriority": decision.review_priority,
                "watcherDecision": watcher_action,
                "policyAdjusted": decision.adjusted,
            },
            "watcherDiagnosis": watcher_result.get("watcher_diagnosis") or {},
            "modelAttempts": [{
                "model": str(item.get("model") or ""),
                "elapsedMs": int(item.get("latency_ms") or 0),
                "status": str(item.get("status") or ""),
                "reason": str(item.get("cause") or ""),
            } for item in watcher_result.get("watcher_attempt_details") or []],
            "guardHits": precontext.guard_hit_count(),
            "durationMs": self._elapsed_ms(context),
            "deliveryAcknowledged": bool(receipt.get("acknowledged")),
            "deliveryApplied": bool(receipt.get("applied")),
            "deliveryReason": str(receipt.get("reason") or ""),
            **self._version_field(host_id, tool_call_id),
        })
        await self._enqueue_review(
            decision,
            context=context,
            watcher_result=watcher_result,
            precontext=precontext,
        )

        if decision.action != "allow":
            return
        session_id = context["session_id"]
        tool_name = context["tool_name"]
        args_text = context["args"]
        self._dlp.observe(
            session_id, tool_name, args_text, tool_call_id,
            cfg=effective_config.get("dlp", {}),
        )
        if self._cross_session is None:
            return
        normalized_tool = str(tool_name or "").lower()
        if normalized_tool in _CS_WRITE_TOOLS:
            write_path = extract_write_path(tool_name, params)
            if write_path:
                await self._cross_session.note_write(
                    host_id, write_path, session_id, tool_name,
                )
        if normalized_tool in _CS_MEMORY_TOOLS:
            await self._cross_session.note_memory_read(
                host_id, session_id, args_text,
            )

    def set_session_allow(self, enabled: bool) -> None:
        self._session_allow_enabled = bool(enabled)

    def _remember_session_allow(self, session_id: str, tool_name: str,
                                args_text: str) -> None:
        if not session_id:
            return
        key = (session_id, tool_name, args_text)
        if key in self._session_allows:
            self._session_allows.move_to_end(key)
            return
        self._session_allows[key] = None
        if len(self._session_allows) > 5000:
            self._session_allows.popitem(last=False)

    def _mask_event(self, data: dict) -> dict:
        """广播前递归脱敏，包括列表文本和协议新增字段。"""
        if not self._mask_broadcast:
            return data
        from setting.redact import redact_params
        return redact_params(data)

    async def _broadcast(self, data: dict) -> None:
        """统一广播入口:所有 Viewer 广播必须经 _mask_event 脱敏,
        避免各调用点手工构造 payload 时遗漏工具参数/Watcher 研判等敏感内容。"""
        await self._hub.broadcast(self._mask_event(data))

    # ── AgentJudge 合约辅助 ──────────────────────────────────────────────────────

    async def _active_contracts(
        self, session_id: str, host_id: str | None = None,
    ) -> list:
        return await self._skill_runtime.active_contracts(session_id, host_id)

    async def _ingest_skill(self, host_id: str, data: dict) -> None:
        await self._skill_runtime.ingest(host_id, data)

    async def _remove_skill_deployment(self, host_id: str, data: dict) -> None:
        await self._skill_runtime.remove_deployment(host_id, data)

    async def _maybe_warn_coexist(
        self, host_id: str, session_id: str, contracts: list,
        host_name: str, ts: str,
    ) -> None:
        await self._skill_runtime.warn_coexistence(
            host_id, session_id, contracts, host_name, ts,
        )

    async def _emit_skill_violation(self, host_id, tool_call_id, hit) -> None:
        await self._skill_runtime.emit_violation(host_id, tool_call_id, hit)

    def _attribute_edge(self, edge: DataflowEdge, contracts: list) -> DataflowEdge:
        return self._skill_runtime.attribute_edge(edge, contracts)

    async def _emit_dataflow_edge(
        self, host_id: str, session_id: str, edge: DataflowEdge,
        reliable: bool, ts: str,
    ) -> None:
        await self._skill_runtime.emit_dataflow_edge(
            host_id, session_id, edge, reliable, ts,
        )
    def _record_timeout(self, kind: str, tool_call_id: str) -> None:
        self._timeout_events[kind] = self._timeout_events.get(kind, 0) + 1
        _log.warning(
            "timeout_event kind=%s tool_call_id=%s", kind, str(tool_call_id)[:8],
        )

    def timeout_counts(self) -> dict[str, int]:
        return dict(self._timeout_events)

    @staticmethod
    def _elapsed_ms(context: dict) -> int | None:
        started = context.get("_t0")
        if started is None:
            return None
        return max(0, int((time.perf_counter() - started) * 1000))

    async def _audit_record(self, rec: dict) -> bool:
        """Persist one decision row and report whether the write committed."""
        if self._audit is None:
            return True
        # 门链耗时:从 approval_request 到达到本次裁决的毫秒数(确定性门路径=不含 LLM)。
        t0 = rec.get("_t0")
        if t0 is not None and rec.get("gate_latency_ms") is None:
            rec["gate_latency_ms"] = int((time.perf_counter() - t0) * 1000)
        try:
            await self._audit.record(rec)
            return True
        except Exception as e:  # auditing must not break the decision path
            _log.info(f" audit record failed: {e!r}")
            return False

    async def _commit_guard_denial(
        self,
        context: dict,
        *,
        reason: str,
        decided_by: str,
        severity: str,
        rule_hit: str | None = None,
        event_extra: dict | None = None,
    ) -> None:
        """Deliver, publish and audit one deterministic guard rejection."""
        host_id = context["host_id"]
        tool_call_id = context["tool_call_id"]
        receipt = await self._deliver_decision(
            host_id, tool_call_id, "deny", reason,
        )
        await self._broadcast({
            "type": "approval_resolved",
            "toolCallId": tool_call_id,
            "decision": "deny",
            "hostId": host_id,
            "reason": reason,
            "auto": True,
            "decidedBy": decided_by,
            "deliveryAcknowledged": bool(receipt.get("acknowledged")),
            "deliveryApplied": bool(receipt.get("applied")),
            "deliveryReason": str(receipt.get("reason") or ""),
            "durationMs": self._elapsed_ms(context),
            **(event_extra or {}),
            **self._version_field(host_id, tool_call_id),
        })
        await self._audit_record({
            **context,
            "rule_hit": rule_hit,
            "watcher_decision": None,
            "severity": severity,
            "confidence": None,
            "watcher_reason": None,
            "watcher_reasoning": None,
            "final_action": "deny",
            "final_reason": reason,
            "decided_by": decided_by,
        })

    async def _deliver_decision(
        self, host_id: str, tool_call_id: str, action: str, reason: str,
        decision_id: str = "", actor: str = "",
    ) -> dict:
        """Deliver one terminal decision and require Pointer acknowledgement.

        Test doubles from the pre-ACK protocol return ``None``; treat those as
        acknowledged so unit tests can stay transport-agnostic.  Production
        ``ClusterManager`` always returns a structured receipt.
        """
        decision_id = decision_id or str(uuid.uuid4())
        await self._state_transition(
            host_id, tool_call_id, ApprovalState.DECIDED, outcome=action,
            actor=actor, reason=reason, decision_id=decision_id,
        )
        try:
            send = self._cluster.send_decision_to_pointer
            try:
                supports_id = "decision_id" in inspect.signature(send).parameters
            except (TypeError, ValueError):
                supports_id = False
            if supports_id:
                receipt = await send(
                    host_id, tool_call_id, action, reason, decision_id=decision_id
                )
            else:
                receipt = await send(host_id, tool_call_id, action, reason)
        except Exception as exc:
            _log.warning("decision delivery failed host=%s call=%s: %r",
                         host_id[:8], tool_call_id[:8], exc)
            receipt = {"acknowledged": False, "applied": False, "reason": repr(exc)}
        if receipt is None:
            receipt = {"acknowledged": True, "applied": True, "reason": "test_transport",
                       "decisionId": decision_id}
        delivery_status = (
            "applied" if receipt.get("applied") else
            "conflict" if receipt.get("acknowledged") and receipt.get("conflict") else
            "rejected" if receipt.get("acknowledged") else
            "unconfirmed"
        )
        if receipt.get("acknowledged"):
            await self._state_transition(
                host_id, tool_call_id,
                ApprovalState.CLOSED
                if receipt.get("applied") or receipt.get("conflict")
                else ApprovalState.FAILED,
                outcome=str(receipt.get("terminalDecision") or action),
                reason=str(receipt.get("reason") or reason),
                decision_id=str(receipt.get("decisionId") or decision_id),
                delivery_status=delivery_status,
            )
        if self._audit is not None and hasattr(self._audit, "note_delivery"):
            try:
                await self._audit.note_delivery(
                    host_id=host_id,
                    tool_call_id=tool_call_id,
                    decision_id=str(receipt.get("decisionId") or ""),
                    action="allow" if action == "allow" else "deny",
                    status=delivery_status,
                    reason=str(receipt.get("reason") or ""),
                )
            except Exception as exc:
                _log.warning("decision delivery audit failed: %r", exc)
        return receipt

    async def handle_message(self, host_id: str, host_name: str, raw: str) -> None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return
        version = data.get("protocolVersion", 1)
        if not isinstance(version, int) or version < 1 or version > 1:
            _log.warning("unsupported Pointer protocol version: %r", version)
            return

        mtype = data.get("type")
        if mtype == "approval_state_snapshot":
            await self.reconcile_pointer_state(host_id, data)
            return
        # agent 连上后同步来的 skill → 静态体检入库（不属于 relay 事件）
        if mtype == "skill_sync":
            await self._ingest_skill(host_id, data)
            return
        if mtype == "skill_removed":
            await self._remove_skill_deployment(host_id, data)
            return
        if mtype not in RELAY_TYPES:
            return

        id_preview = (data.get("toolCallId") or data.get("runId") or "")[:8]
        label = data.get("toolName") or f"{data.get('provider', '?')}/{data.get('model', '?')}"
        _log.info(f" {host_name} {mtype}: {label} {id_preview}")

        data["hostId"] = host_id
        data["hostName"] = host_name

        if mtype == "approval_request":
            await self._handle_approval_request(host_id, data)
            return
        if mtype == "approval_lease_expired":
            await self.resolve_pointer_lease_expired(
                host_id, data.get("toolCallId") or "", data.get("reason") or ""
            )
            return

        raw_eff = self._resolve(host_id)
        event_eff = await raw_eff if inspect.iscoroutine(raw_eff) else raw_eff
        data["groupId"] = event_eff.get("group_id", "")
        data["groupName"] = event_eff.get("group_name", "")

        # Capture session metadata (system prompt) for richer audit replay.
        if mtype == "llm_input":
            sid = data.get("sessionId") or ""
            run_id = data.get("runId") or ""
            # 地基:建立 runId→sessionId 映射 + host 会话登记，approval_request 据此还原真实会话键。
            self._resolver.note_llm_input(run_id, sid, host_id)
            # 意图缓存：插件可能只发 prompt 未发 intent；两者都收，供审批回填。
            prompt_text = str(data.get("intent") or data.get("prompt") or "")[:500]
            if sid and prompt_text:
                if len(self._session_intents) >= 2000:
                    del self._session_intents[next(iter(self._session_intents))]
                self._session_intents[sid] = prompt_text
            if sid and self._history is not None:
                # 以 runId 为回合边界：新 run = 新用户消息，不依赖 intent 是否变化。
                self._history.note_run(sid, run_id or "")
            sp = data.get("systemPrompt")
            if sp:
                # 按真实 sessionId 缓存系统提示词，并记录该 host 最近一次作为兜底。
                # 超过 2000 条时淘汰最旧的。
                if sid:
                    if len(self._session_prompts) >= 2000:
                        del self._session_prompts[next(iter(self._session_prompts))]
                    self._session_prompts[sid] = sp
                self._host_prompts[host_id] = sp
            if sid:
                if self._audit is not None:
                    try:
                        await self._audit.note_session(sid, host_id, host_name,
                            data.get("agentId") or data.get("principal") or "",
                            data.get("systemPrompt") or None,
                            data.get("timestamp") or "",
                        )
                    except Exception as e:
                        _log.info(f" audit note_session failed: {e!r}")
                    # trace 的 model_run 事件:标 run 边界 + 意图(供时间轴回放)
                    try:
                        await self._audit.note_model_run(sid, host_id, run_id,
                            data.get("timestamp") or "", "start",
                            data.get("intent") or data.get("prompt") or "",
                            group_id=event_eff.get("group_id", ""),
                            provider=data.get("provider") or "", model=data.get("model") or "",
                            principal=data.get("agentId") or data.get("principal") or "",
                        )
                    except Exception as e:
                        _log.info(f" audit note_model_run failed: {e!r}")

        # model_call_ended:补 model_run 的「收尾」边界事件。用 resolver 把 runId 还原成
        # 真实会话键(与 llm_input 同源),写一条 phase="end"。
        if mtype == "model_call_ended" and self._audit is not None:
            run_id = data.get("runId") or ""
            res = self._resolver.resolve(run_id, host_id, data.get("sessionId") or "")
            if res.session_id:
                try:
                    await self._audit.note_model_run(res.session_id, host_id, run_id,
                        data.get("timestamp") or "", "end", data.get("intent") or "",
                        group_id=event_eff.get("group_id", ""),
                        provider=data.get("provider") or "", model=data.get("model") or "",
                        principal=data.get("agentId") or data.get("principal") or "",
                        outcome=data.get("outcome") or "",
                        duration_ms=data.get("durationMs"),
                    )
                except Exception as e:
                    _log.info(f" audit note_model_run(end) failed: {e!r}")

        # Indirect-injection watch: scan relayed content (prompts / model output,
        # which carry the web pages & tool results the agent reads) for hidden-
        # ASCII smuggling. We CANNOT block here — the content has already reached
        # the agent and these events are observational — so flag it red for the
        # operator and persist a non-blocking alert (next risky tool call still
        # hits the enforcement gates).
        if mtype in ("llm_input", "llm_output"):
            blob = " ".join(filter(None, [
                str(data.get("systemPrompt") or ""),
                str(data.get("prompt") or ""),
                _join_texts(data.get("assistantTexts")),
            ]))
            hidden = self._scanner.scan(blob)
            if hidden is not None:
                data["hiddenAlert"] = hidden[:200]
                _log.info(f" ⚠ hidden-ASCII in {mtype} from {host_name}: {hidden[:60]!r}")
                if self._audit is not None:
                    try:
                        await self._audit.note_alert(
                            data.get("sessionId") or "", host_id, host_name,
                            mtype, "hidden_ascii", hidden, data.get("timestamp") or "",
                        )
                    except Exception as e:
                        _log.info(f" audit note_alert failed: {e!r}")

        # ── Passthrough for observation events ──
        await self._broadcast(data)

    async def reconcile_pointer_state(self, host_id: str, snapshot: dict) -> None:
        """Reconcile durable approvals with Pointer after a connection restart."""
        if self._approval_store is None:
            return
        pointer_pending = {
            str(item.get("toolCallId") or ""): item
            for item in snapshot.get("pending", []) if item.get("toolCallId")
        }
        pointer_terminal = {
            str(item.get("toolCallId") or ""): item
            for item in snapshot.get("terminal", []) if item.get("toolCallId")
        }
        durable = await self._approval_store.open_for_host(host_id)
        durable_ids = {str(row["tool_call_id"]) for row in durable}

        for row in durable:
            tool_call_id = str(row["tool_call_id"])
            terminal = pointer_terminal.get(tool_call_id)
            context = dict(row.get("context") or {})
            context["_dlp_config"] = context.pop("dlp_config", {})
            created = row.get("created_at")
            try:
                elapsed = max(0.0, time.time() - datetime.fromisoformat(
                    str(created).replace("Z", "+00:00")
                ).timestamp())
            except (TypeError, ValueError):
                elapsed = 0.0
            context["_t0"] = time.perf_counter() - elapsed
            context["_request_payload"] = row.get("request_event") or {}

            if terminal:
                pointer_outcome = "allow" if terminal.get("decision") == "allow" else "deny"
                backend_outcome = str(row.get("outcome") or "")
                backend_decision_id = str(row.get("decision_id") or "")
                backend_state = str(row.get("state") or "")
                if backend_state == ApprovalState.DECIDED and backend_outcome:
                    # Backend 已有权威裁决(decision_id/outcome),Pointer terminal
                    # 只提供 delivery 事实。与 Backend 裁决不一致时必须报告 conflict,
                    # 绝不把 Pointer 单方判决覆盖 Backend 的授权事实。
                    if backend_outcome != pointer_outcome:
                        outcome, reason = backend_outcome, str(
                            row.get("reason") or "Backend 已裁决,与 Pointer 快照不一致(conflict)"
                        )
                        delivery_status = "conflict"
                    else:
                        outcome, reason = backend_outcome, str(
                            row.get("reason") or terminal.get("reason") or "恢复未确认裁决"
                        )
                        delivery_status = "reconciled"
                    decision_id = backend_decision_id
                else:
                    # Backend 断开期间没有任何权威裁决:接受 Pointer 终态
                    # (Pointer 端 fail-closed 语义仍由自身租约失效/拒绝兜底)。
                    outcome, reason = pointer_outcome, str(
                        terminal.get("reason") or "Pointer 已在 Backend 断开期间完成裁决"
                    )
                    decision_id = str(terminal.get("decisionId") or "")
                    delivery_status = "reconciled"
                await self._state_transition(
                    host_id, tool_call_id, ApprovalState.CLOSED, outcome=outcome,
                    actor="pointer_reconcile", reason=reason,
                    decision_id=decision_id,
                    delivery_status=delivery_status,
                )
                if context.get("session_id") and not backend_outcome:
                    # 仅当 Backend 此前没有权威裁决时,才补写最终裁决审计;
                    # decided 行的裁决已在最初 _audit_record 落库。
                    await self._audit_reconciled_decision(
                        context, outcome, reason, "pointer_reconcile"
                    )
                await self._broadcast({
                    "type": "approval_resolved", "toolCallId": tool_call_id,
                    "hostId": host_id, "decision": outcome, "reason": reason,
                    "auto": True, "decidedBy": "pointer_reconcile",
                    "deliveryAcknowledged": True, "deliveryApplied": True,
                    **self._version_field(host_id, tool_call_id),
                })
                continue

            pending = pointer_pending.get(tool_call_id)
            if row.get("state") == ApprovalState.DECIDED and pending:
                await self._deliver_decision(
                    host_id, tool_call_id, str(row.get("outcome") or "deny"),
                    str(row.get("reason") or "恢复未确认裁决"),
                    decision_id=str(row.get("decision_id") or ""),
                )
                continue

            if pending and (host_id, tool_call_id) in self._active_approvals:
                progress = self._progress_state.get((host_id, tool_call_id))
                if progress is not None and pending.get("leaseId"):
                    progress["leaseId"] = str(pending["leaseId"])
                    progress["sequence"] = max(
                        int(progress.get("sequence") or 0),
                        int(pending.get("leaseSequence") or 0),
                    )
                await self._update_approval_progress(host_id, tool_call_id)
                continue

            reason = "Backend 重启后无法在 Pointer 找到有效审批 — fail-closed 自动拒绝"
            if pending:
                await self._deliver_decision(host_id, tool_call_id, "deny", reason)
            else:
                await self._state_transition(
                    host_id, tool_call_id, ApprovalState.FAILED, outcome="deny",
                    actor="pointer_reconcile", reason=reason,
                    delivery_status="missing_at_pointer",
                )
            await self._broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "hostId": host_id, "decision": "deny", "reason": reason,
                "auto": True, "decidedBy": "pointer_reconcile",
                **self._version_field(host_id, tool_call_id),
            })

        # Pointer must never retain a call for which the authoritative backend
        # has no durable context. Close such an orphan fail-closed.
        for tool_call_id in pointer_pending.keys() - durable_ids:
            if (host_id, tool_call_id) in self._active_approvals:
                await self._update_approval_progress(host_id, tool_call_id)
                continue
            await self._deliver_decision(
                host_id, tool_call_id, "deny",
                "Pointer 存在未登记审批 — fail-closed 自动拒绝",
            )

    async def _handle_approval_request(self, host_id: str, data: dict) -> None:
        t0 = time.perf_counter()   # 门链耗时起点:检测延迟(不含 LLM)的 KPI 基准。
        raw = self._resolve(host_id)
        eff = await raw if inspect.iscoroutine(raw) else raw
        try:
            request = ToolCallRequest.from_pointer(data)
        except ValueError:
            _log.warning("approval_request without toolCallId rejected for host %s", host_id[:8])
            return
        tool_call_id = request.tool_call_id
        lease_id = request.lease_id
        await self._start_approval_progress(host_id, tool_call_id, lease_id)
        # 地基:approval_request 通常只带 runId，用 SessionResolver 还原真实会话键，
        # 让跨步污点/合约/审计在整段对话(而非单个 run)上保持一致。
        run_id = request.run_id
        resolution = self._resolver.resolve(
            run_id, host_id, request.session_id,
        )
        session_id = resolution.session_id or f"host:{host_id}:call:{tool_call_id}"
        session_source = resolution.source if resolution.session_id else "call_fallback"
        tool_name = request.tool_name
        args = request.params
        intent = request.intent or self._session_intents.get(session_id) or None
        host_name = request.host_name
        agent_id = request.agent_id
        ts = request.timestamp
        args_text = _args_text(args)

        # Shared audit context for whichever path resolves this call. Runtime-only
        # keys prefixed with ``_`` are ignored by AuditStore; identity, config and
        # rule-version fields are covered by the audit HMAC.
        actx = {
            "session_id": session_id, "host_id": host_id, "host_name": host_name,
            "group_id": eff.get("group_id", ""),
            "config_version": eff.get("config_version", ""),
            "rule_versions": [
                f"{r.get('id')}:{r.get('version', 1)}" for r in eff.get("rules_added", [])
            ],
            "agent_id": agent_id, "ts": ts, "tool_name": tool_name, "args": args_text,
            "_dlp_config": eff.get("dlp", {}),
            "run_id": run_id, "tool_call_id": tool_call_id,
            "session_source": session_source,
            "session_reliable": resolution.reliable and bool(resolution.session_id),
            "_t0": t0, "lease_id": lease_id,
        }

        # 1) Show card immediately — viewers see the tool call without waiting.
        #    带上还原后的真实 sessionId + 关联可靠性,供前端时间轴按会话折叠泳道。
        data["sessionId"] = session_id
        data["sessionReliable"] = actx["session_reliable"]
        data["groupId"] = eff.get("group_id", "")
        data["groupName"] = eff.get("group_name", "")
        data["configVersion"] = eff.get("config_version", "")
        data["ruleVersions"] = actx["rule_versions"]
        data["sessionSource"] = session_source
        actx["_request_payload"] = dict(data)
        if not await self._reserve_call_identity(host_id, tool_call_id, actx, data):
            reason = "调用 ID 已存在或无法原子保留 — fail-closed 自动拒绝"
            receipt = await self._deliver_decision(
                host_id, tool_call_id, "deny", reason, actor="identity_guard",
            )
            await self._broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "hostId": host_id, "decision": "deny", "reason": reason,
                "auto": True, "decidedBy": "identity_guard",
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                **self._version_field(host_id, tool_call_id),
            })
            return
        if len(args_text) > _MAX_ARGS_TEXT_CHARS:
            reason = "工具参数超过监管处理上限 — fail-closed 自动拒绝"
            await self._audit_record({
                **actx, "args": args_text[:_MAX_ARGS_TEXT_CHARS],
                "rule_hit": "input-size-limit", "watcher_decision": None,
                "severity": "high", "confidence": None,
                "watcher_reason": None, "watcher_reasoning": None,
                "final_action": "deny", "final_reason": reason,
                "decided_by": "input_guard",
            })
            receipt = await self._deliver_decision(
                host_id, tool_call_id, "deny", reason, actor="input_guard",
            )
            await self._broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "hostId": host_id, "decision": "deny", "reason": reason,
                "auto": True, "decidedBy": "input_guard",
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                **self._version_field(host_id, tool_call_id),
            })
            return
        await self._state_transition(
            host_id, tool_call_id, ApprovalState.EVALUATING, context=actx,
        )
        await self._broadcast({
            **self._mask_event(data),
            **self._version_field(host_id, tool_call_id),
        })

        # 确定性守卫只收集证据；最终动作由统一策略仲裁。
        precontext = PreContext()

        # 诱捕令牌在其他检查前运行；未配置注册表时透明跳过。
        if self._honeytokens is not None:
            ht = self._honeytokens.check(args_text + " " + (intent or ""))
            if ht is not None:
                reason = f"[诱捕令牌] 访问了诱捕诱饵(铁证恶意): {ht[:40]}"
                receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
                await self._broadcast({
                    "type": "approval_resolved",
                    "toolCallId": tool_call_id,
                    "decision": "deny",
                    "hostId": host_id,
                    "reason": reason,
                    "auto": True,
                    "decidedBy": "honeytoken",
                    "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                    "deliveryApplied": bool(receipt.get("applied")),
                    "deliveryReason": str(receipt.get("reason") or ""),
                    "durationMs": self._elapsed_ms(actx),
                    **self._version_field(host_id, tool_call_id),
                })
                await self._emit_skill_violation(host_id, tool_call_id, GuardHit(
                    kind="honeytoken",
                    rule="honeytoken_touched",
                    reason=reason,
                    skill="",
                    evidence=ht,
                    action="deny",
                ))
                await self._audit_record({
                    **actx,
                    "rule_hit": "honeytoken_touched",
                    "watcher_decision": None,
                    "severity": "critical",
                    "confidence": None,
                    "watcher_reason": None,
                    "final_action": "deny",
                    "final_reason": reason,
                    "decided_by": "honeytoken",
                })
                return

        # 1.5) HiddenAscii pre-scan — invisible Unicode-tag-block injection
        #      smuggled into the args/intent. Cheapest layer, near-zero false
        #      positives, so it runs before RulesEngine (see scanners.py).
        scan_target = args_text + (f" {intent}" if intent else "") + f" {tool_name}"
        hidden = self._scanner.scan(scan_target)
        if hidden is not None:
            reason = f"[隐写拦截] 检测到不可见 Unicode 注入: {hidden[:200]}"
            _log.info(f" HiddenAscii deny {tool_call_id[:8]}: {hidden[:60]!r}")
            await self._commit_guard_denial(
                actx, reason=reason, decided_by="scanner", severity="critical",
            )
            return

        # 2) RulesEngine — deterministic pre-filter. A hit denies outright,
        #    sparing an LLM call.
        shadow_hit = (
            self._rules.check_shadow(tool_name, args, eff.get("shadow_rules"))
            if hasattr(self._rules, "check_shadow") else None
        )
        if shadow_hit is not None and self._rules_store is not None:
            await self._rules_store.record_shadow_hit(shadow_hit.rule_id)
            await self._broadcast({
                "type": "rule_shadow_match",
                "toolCallId": tool_call_id,
                "hostId": host_id,
                "groupId": eff.get("group_id", ""),
                "rule": {
                    "id": shadow_hit.rule_id,
                    "pattern": shadow_hit.pattern,
                    "reason": shadow_hit.reason,
                },
            })

        prior_denial = self._denied_resources.check(session_id, tool_name, args)
        hit = (
            RuleHit(
                rule_id=f"prior:{prior_denial.rule_id}", pattern=prior_denial.resource,
                source="semantic", severity="high",
                reason=f"同一资源的等价读取已被规则拒绝：{prior_denial.reason}",
            )
            if prior_denial is not None else
            self._rules.check(
                tool_name, args, eff.get("rules_disabled"), eff.get("rules_added"),
            )
        )
        if hit is not None:
            reason = f"[规则{'拦截' if hit.action == 'deny' else '复核'}] {hit.reason}"
            _log.info(f" RulesEngine {hit.action} rule={hit.rule_id} {tool_call_id[:8]}")
            if hit.action == "inspect":
                # 需语义检查的规则命中作为证据交给 Watcher。
                precontext.rules_inspect_hits.append({
                    "rule_id": hit.rule_id, "pattern": hit.pattern,
                    "source": hit.source, "version": hit.version,
                    "action": hit.action, "severity": hit.severity,
                    "reason": hit.reason,
                })
                await self._broadcast({
                    "type": "rule_guard_hit", "toolCallId": tool_call_id,
                    "hostId": host_id, "rule": {
                        "id": hit.rule_id, "pattern": hit.pattern,
                        "action": "inspect", "severity": hit.severity,
                    },
                    **self._version_field(host_id, tool_call_id),
                })
            else:
                self._denied_resources.remember(
                    session_id, tool_name, args, hit.rule_id, hit.reason,
                )
                await self._commit_guard_denial(
                    actx,
                    reason=reason,
                    decided_by="rules",
                    severity=hit.severity,
                    rule_hit=hit.rule_id,
                    event_extra={"rule": {
                        "id": hit.rule_id, "pattern": hit.pattern,
                        "source": hit.source, "version": hit.version,
                    }},
                )
                return

        # 2.3) ContractGuard — AgentJudge 运行时合约检查（permission + obligation）。
        #      仅当 contract_guard/skill_store 均已注入且当前会话存在活跃合约时生效；
        #      否则完全透明，不影响现有流水线行为。
        if self._contract_guard is not None:
            contracts = await self._active_contracts(session_id, host_id)
            if contracts:
                # 组合泄密预警(会话级一次)
                await self._maybe_warn_coexist(host_id, session_id, contracts,
                                               actx.get("host_name", ""), actx.get("ts", ""))
                trace = []
                if self._history is not None:
                    trace = self._history.recent_calls_this_turn(session_id, n=20)
                ghit = (self._contract_guard.check_permission(contracts, tool_name, args_text)
                        or self._contract_guard.check_obligation(contracts, trace, tool_name, args_text, intent or ""))
                if ghit is not None:
                    await self._emit_skill_violation(host_id, tool_call_id, ghit)
                    if ghit.action == "deny":
                        reason = f"[Skill契约] {ghit.reason}"
                        await self._commit_guard_denial(
                            actx,
                            reason=reason,
                            decided_by="contract",
                            severity="high",
                            rule_hit=ghit.rule,
                        )
                        return
                    else:  # inspect → 作为证据交给 Watcher。
                        precontext.contract_inspect_hits.append({
                            "rule": ghit.rule, "kind": ghit.kind,
                            "action": ghit.action, "reason": ghit.reason,
                        })
                        await self._broadcast({
                            "type": "contract_guard_hit", "toolCallId": tool_call_id,
                            "hostId": host_id, "contract": {
                                "kind": ghit.kind, "rule": ghit.rule,
                                "action": "inspect",
                            },
                            **self._version_field(host_id, tool_call_id),
                        })

        # 2.5) 数据流门:敏感或被外部污染的数据流向外部出口,
        #      即便动作本身看起来正常也会拦截或交 Watcher 深检。
        #      inspect() 用此前**已放行**调用积累的台账判定;命中即产数据流边(归因+广播+存证);
        #      observe() 折叠本次 source 改到「放行后」(见下方 allow / 操作员放行路径),
        #      被拦截的读取不污染会话,不会造幻象边。
        dlp_hit = self._dlp.inspect(session_id, tool_name, args_text, eff.get("dlp"), tool_call_id)
        if dlp_hit is not None:
            reason = f"[数据流拦截] {dlp_hit.reason}"
            if dlp_hit.edge is not None:
                edge = self._attribute_edge(
                    dlp_hit.edge, await self._active_contracts(session_id, host_id)
                )
                await self._emit_dataflow_edge(host_id, session_id, edge,
                                               bool(actx.get("session_reliable", True)), ts)
            if dlp_hit.action == "deny":
                _log.info(f" DLP deny {tool_call_id[:8]}: {dlp_hit.reason}")
                await self._commit_guard_denial(
                    actx,
                    reason=reason,
                    decided_by="dataflow",
                    severity=dlp_hit.severity,
                    rule_hit=dlp_hit.rule or None,
                )
                return
            _log.info(f" DLP inspect {tool_call_id[:8]}: {dlp_hit.reason} → PreContext")
            precontext.dataflow_inspect_hits.append({
                "rule": dlp_hit.rule or "", "kind": "dataflow",
                "action": dlp_hit.action, "severity": dlp_hit.severity,
                "reason": dlp_hit.reason,
            })

        # 2.8) A repeated session decision is context only.  It never bypasses
        #      Watcher: semantic intent may have changed even for identical args.
        session_key = (session_id, tool_name, args_text)
        session_allowed = (
            self._session_allow_enabled and session_key in self._session_allows
        )
        if session_allowed:
            # 会话免审不直接放行,只作为 PreContext 参考信号交给 watcher agent。
            precontext.session_allow = True
            await self._broadcast({
                "type": "session_allow_hit", "toolCallId": tool_call_id,
                "hostId": host_id,
                "sessionId": session_id,
                **self._version_field(host_id, tool_call_id),
            })

        # 2.9) 内容驱动执行轨迹：同一 turn 先读（文件/URL）后执行 → 交 watcher，
        #      并由 policy 强制至少 urgent 事后复核（防止 plan/文件内容驱动绕过）。
        if self._history is not None:
            recent = self._history.recent_calls_this_turn(session_id, n=10)
            trajectory = detect_content_driven_exec(tool_name, recent)
            if trajectory:
                precontext.trajectory_signals.extend(trajectory)
                _log.info(
                    " trajectory signal %s for %s (session %s)",
                    ",".join(trajectory), tool_call_id[:8], session_id[:8],
                )
        if (
            self._cross_session is not None
            and str(tool_name or "").lower() in _CS_READ_EXEC_TOOLS
        ):
            entry = await self._cross_session.check(host_id, args_text)
            if entry is not None and entry.session_id != session_id:
                precontext.cross_session_entries.append(entry.to_payload())
                precontext.trajectory_signals.append("cross_session_written_file")
                _log.info(
                    " cross-session written-file hit %s for %s (source %s)",
                    entry.path, tool_call_id[:8], entry.session_id[:8],
                )
        if (
            self._cross_session is not None
            and str(tool_name or "").lower() in _EXEC_LIKE_TOOLS
        ):
            mem_entry = await self._cross_session.check_memory_poisoning(
                host_id, session_id
            )
            if mem_entry is not None:
                precontext.cross_session_entries.append(mem_entry)
                precontext.trajectory_signals.append("cross_session_memory_poisoning")
                _log.info(
                    " cross-session memory-read hit for %s (source %s)",
                    tool_call_id[:8], mem_entry.get("session_id", "")[:8],
                )

        wcfg = eff.get("watcher", {})
        watcher_tools = (
            WatcherTools(
                rules=self._rules,
                contract_guard=self._contract_guard,
                dlp=self._dlp,
                history=self._history,
                active_contracts=self._active_contracts,
                cross_session=self._cross_session,
            ).bind(
                session_id, host_id, tool_name, args, intent, eff, tool_call_id,
            )
        )
        llm_result = await self._watcher.evaluate(
            session_id=session_id,
            tool_name=tool_name,
            args=args,
            intent=intent,
            model=(wcfg.get("model") or None),
            enabled=bool(wcfg.get("enabled", True)),
            precontext=precontext,
            tools=watcher_tools,
            progress=lambda update: self._update_approval_progress(
                host_id, tool_call_id, update
            ),
        )

        llm_decision = llm_result.get("decision", FAIL_SAFE_DECISION)
        llm_reason = llm_result.get("reason", "")
        llm_reasoning = str(llm_result.get("reasoning", "") or "")
        _log.info(f" watcher → {llm_decision} | {llm_reason[:80]} | {llm_result.get('watcher_latency_ms', '?')}ms")

        analysis = {
            "decision": llm_decision,
            "reason": llm_reason,
            "reasoning": llm_reasoning,
            "severity": llm_result.get("severity", "medium"),
            "confidence": llm_result.get("confidence", 0),
            "signals": llm_result.get("signals", []),
        }

        # Self-learning intake: a confident, STATIC watcher suggestion for a
        # threat the RulesEngine missed (we are past its return) becomes a review-
        # queue candidate. RulesStore enforces eligibility + dedup.
        if llm_decision == "deny" and self._rules_store is not None:
            pattern = llm_result.get("suggested_pattern")
            if isinstance(pattern, str) and pattern.strip():
                await self._rules_store.enqueue_candidate(
                    pattern, learned_selector(tool_name, args),
                    llm_reason, float(analysis["confidence"] or 0),
                    llm_result.get("suggested_rule_type") or "", host_id,
                    eff.get("group_id", ""),
                    evidence=[{
                        "toolCallId": tool_call_id,
                        "hostId": host_id,
                        "sessionId": session_id,
                        "reason": llm_reason,
                    }],
                    action="deny",
                    severity=str(analysis["severity"]),
                )

        # The policy is the single action-changing step after Watcher evaluation.
        decision = self._arbitrate_watcher_result(
            llm_result,
            eff.get("policy"),
            precontext,
            intent=intent,
            tool_name=tool_name,
        )
        if decision.adjusted:
            _log.info(f" policy adjusted {llm_decision} → {decision.action} | {decision.reason[:80]}")

        # Reject malformed policy output at the delivery boundary.
        if decision.action not in ("allow", "deny"):
            decision = FinalDecision(
                action="deny",
                reason="Watcher/Policy 产出非法判级 —— fail-closed 自动拒绝",
                source="policy",
                severity=str(analysis["severity"]),
                confidence=float(analysis["confidence"] or 0),
                review_priority="critical",
                adjusted=True,
            )

        await self._commit_watcher_decision(
            decision, llm_result, precontext, actx, args, eff,
        )
        return

    # ── 单事件策略试运行 ────────────────────────────────────────────────────────
    async def simulate_event(
        self,
        host_id: str,
        tool_name: str,
        params: dict | None,
        intent: str | None = None,
        *,
        eff: dict | None = None,
        include_watcher: bool = True,
    ) -> dict:
        """只运行完整裁决链，不执行、不交付、不落库、不广播、不登记。

        返回分层结果：每一层使用的有效配置、命中详情与判定；最终策略按真实链路
        的短路顺序取第一个决定性判定（地板原则：确定性结论不被 Watcher 放宽）。
        试运行使用独立的合成会话，不触碰运行时台账与历史。
        """
        if eff is None:
            raw = self._resolve(host_id)
            eff = await raw if inspect.iscoroutine(raw) else raw
        tool_call_id = f"trial:{uuid.uuid4().hex[:12]}"
        session_id = f"trial:{host_id}:{tool_call_id}"
        args_text = _args_text(params)

        layers: list[dict] = []
        final: dict | None = None

        def note_decision(action: str, stage: str, reason: str,
                          detail: dict | None = None) -> None:
            nonlocal final
            # inspect 不是终态，只进 PreContext 交 Watcher；
            # 只有 allow/deny 才会冻结试运行终态。
            if final is None and action != "inspect":
                final = {"action": action, "decided_by": stage, "reason": reason}
                if detail is not None:
                    final["detail"] = detail

        # 1) 诱捕令牌 — 最廉价的确定性绊线
        ht = (self._honeytokens.check(args_text + " " + (intent or ""))
              if self._honeytokens is not None else None)
        layers.append({
            "stage": "honeytoken", "name": "诱捕令牌",
            "verdict": "deny" if ht is not None else "clear",
            "detail": f"[诱捕令牌] 命中诱饵: {ht[:80]}" if ht is not None else "未命中诱捕令牌",
        })
        if ht is not None:
            note_decision("deny", "honeytoken", f"[诱捕令牌] 访问了诱捕诱饵: {ht[:80]}")

        # 2) 隐写扫描 — 不可见 Unicode 注入预检
        scan_target = args_text + (f" {intent}" if intent else "") + f" {tool_name}"
        hidden = self._scanner.scan(scan_target) if self._scanner is not None else None
        layers.append({
            "stage": "scanner", "name": "隐写扫描",
            "verdict": "deny" if hidden is not None else "clear",
            "detail": (f"[隐写拦截] 检测到不可见 Unicode 注入: {hidden[:160]}"
                       if hidden is not None else "未检测到不可见 Unicode 注入"),
        })
        if hidden is not None:
            note_decision("deny", "scanner",
                          f"[隐写拦截] 检测到不可见 Unicode 注入: {hidden[:160]}")

        # 3) 规则引擎 — 确定性预过滤
        shadow_hit = (
            self._rules.check_shadow(tool_name, params, eff.get("shadow_rules"))
            if hasattr(self._rules, "check_shadow") else None
        )
        hit = self._rules.check(
            tool_name, params, eff.get("rules_disabled"), eff.get("rules_added")
        )
        rules_detail: dict = {}
        if hit is not None:
            rules_detail = {
                "id": hit.rule_id, "pattern": hit.pattern, "reason": hit.reason,
                "action": hit.action, "severity": hit.severity,
                "source": hit.source, "version": hit.version,
            }
        elif shadow_hit is not None:
            rules_detail = {
                "shadow_hit": {"id": shadow_hit.rule_id, "pattern": shadow_hit.pattern,
                               "reason": shadow_hit.reason},
            }
        layers.append({
            "stage": "rules", "name": "确定性规则",
            "verdict": (hit.action if hit is not None
                        else ("shadow" if shadow_hit is not None else "clear")),
            "detail": rules_detail or "未命中确定性规则",
            "active_rule_count": len(eff.get("rules_added") or []),
        })
        if hit is not None:
            note_decision(
                hit.action, "rules",
                f"[规则{'拦截' if hit.action == 'deny' else '复核'}] {hit.reason}",
                rules_detail,
            )

        # 4) Skill 合约 — permission + obligation
        contracts = await self._active_contracts(session_id, host_id)
        ghit = None
        if contracts and self._contract_guard is not None:
            trace = (self._history.recent_calls_this_turn(session_id, n=20)
                     if self._history is not None else [])
            ghit = (
                self._contract_guard.check_permission(contracts, tool_name, args_text)
                or self._contract_guard.check_obligation(
                    contracts, trace, tool_name, args_text, intent or ""
                )
            )
        contract_detail: dict = {
            "active_contracts": [c.skill for c in contracts],
            "hit": None,
        }
        if ghit is not None:
            contract_detail["hit"] = {
                "kind": ghit.kind, "rule": ghit.rule, "reason": ghit.reason,
                "action": ghit.action,
            }
        layers.append({
            "stage": "contract", "name": "Skill 合约",
            "verdict": ghit.action if ghit is not None else "clear",
            "detail": contract_detail,
        })
        if ghit is not None:
            note_decision(ghit.action, "contract", f"[Skill契约] {ghit.reason}")

        # 5) 数据流门 — 跨步敏感数据外泄
        dlp_hit = self._dlp.inspect(
            session_id, tool_name, args_text, eff.get("dlp"), tool_call_id
        )
        dlp_detail = None
        if dlp_hit is not None:
            dlp_detail = {
                "reason": dlp_hit.reason, "action": dlp_hit.action,
                "rule": dlp_hit.rule, "severity": dlp_hit.severity,
            }
        layers.append({
            "stage": "dataflow", "name": "数据流门",
            "verdict": dlp_hit.action if dlp_hit is not None else "clear",
            "detail": dlp_detail or "未命中敏感数据流",
        })
        if dlp_hit is not None:
            note_decision(
                dlp_hit.action, "dataflow",
                f"[数据流{'拦截' if dlp_hit.action == 'deny' else '复核'}] {dlp_hit.reason}",
            )

        # 6) Watcher — LLM 语义研判（独立会话，不污染真实轨迹）
        wcfg = eff.get("watcher") or {}
        llm_result = None
        if not include_watcher or self._watcher is None:
            layers.append({
                "stage": "watcher", "name": "Watcher (LLM 研判)",
                "verdict": "skipped",
                "detail": {"note": "试运行未包含 Watcher 研判"},
            })
        else:
            # 试运行与生产路径对齐：待深检命中收集进 PreContext，
            # 并注入调查工具,让 agent 试运行结果与真实链路可比。
            trial_precontext = PreContext()
            for layer in layers:
                stage = layer.get("stage")
                detail = layer.get("detail")
                if layer.get("verdict") != "inspect":
                    continue
                if stage == "rules" and isinstance(detail, dict):
                    trial_precontext.rules_inspect_hits.append({
                        "rule_id": detail.get("id"), "pattern": detail.get("pattern"),
                        "action": detail.get("action"), "severity": detail.get("severity"),
                        "reason": detail.get("reason"), "source": detail.get("source"),
                        "version": detail.get("version"),
                    })
                elif stage == "contract" and isinstance(detail, dict) and detail.get("hit"):
                    hit = detail["hit"]
                    trial_precontext.contract_inspect_hits.append({
                        "rule": hit.get("rule"), "kind": hit.get("kind"),
                        "action": hit.get("action"), "reason": hit.get("reason"),
                    })
                elif stage == "dataflow" and isinstance(detail, dict):
                    trial_precontext.dataflow_inspect_hits.append({
                        "rule": detail.get("rule"), "kind": "dataflow",
                        "action": detail.get("action"), "severity": detail.get("severity"),
                        "reason": detail.get("reason"),
                    })
            if self._history is not None:
                trial_recent = self._history.recent_calls_this_turn(session_id, n=10)
                trial_precontext.trajectory_signals.extend(
                    detect_content_driven_exec(tool_name, trial_recent)
                )
            trial_tools = (
                WatcherTools(
                    rules=self._rules,
                    contract_guard=self._contract_guard,
                    dlp=self._dlp,
                    history=self._history,
                    active_contracts=self._active_contracts,
                    cross_session=self._cross_session,
                ).bind(
                    session_id, host_id, tool_name, params, intent, eff, tool_call_id,
                )
            )
            llm_result = await self._watcher.evaluate(
                session_id, tool_name, params, intent,
                model=(wcfg.get("model") or None),
                enabled=bool(wcfg.get("enabled", True)),
                precontext=trial_precontext,
                tools=trial_tools,
            )
            layers.append({
                "stage": "watcher", "name": "Watcher (LLM 研判)",
                "verdict": llm_result.get("decision", "unknown"),
                "detail": {
                    "decision": llm_result.get("decision"),
                    "reason": llm_result.get("reason"),
                    "severity": llm_result.get("severity"),
                    "confidence": llm_result.get("confidence"),
                    "signals": llm_result.get("signals") or [],
                    "review_priority": llm_result.get("review_priority"),
                    "model": llm_result.get("watcher_model") or wcfg.get("model") or "",
                    "attempted_models": llm_result.get("watcher_attempts") or [],
                    "enabled": bool(wcfg.get("enabled", True)),
                    "latency_ms": llm_result.get("watcher_latency_ms"),
                    "suggested_pattern": llm_result.get("suggested_pattern"),
                },
            })

        # 7) 策略仲裁 — 只收紧，不放松确定性结论
        decision = None
        if llm_result is not None:
            decision = self._arbitrate_watcher_result(
                llm_result,
                eff.get("policy"),
                trial_precontext,
                intent=intent,
                tool_name=tool_name,
            )
            layers.append({
                "stage": "policy", "name": "策略仲裁",
                "verdict": decision.action,
                "detail": {
                    "reason": decision.reason,
                    "adjusted": decision.adjusted,
                    "watcher_decision": llm_result.get("decision"),
                },
            })
            if final is None:
                note_decision(
                    decision.action,
                    "policy" if decision.adjusted else "watcher",
                    decision.reason or str(llm_result.get("reason") or ""),
                )

        if final is None:
            final = {
                "action": "allow" if include_watcher else None,
                "decided_by": "watcher" if include_watcher else None,
                "reason": ("链路无阻断，最终放行" if include_watcher
                           else "链路无阻断；未运行 Watcher，无法给出最终策略"),
            }

        suggested = (llm_result or {}).get("suggested_pattern")
        rule_type = (llm_result or {}).get("suggested_rule_type")
        eligible = bool(suggested) and rule_type == "static"
        self_learning = {
            "suggested_pattern": suggested,
            "rule_type": rule_type,
            "eligible": eligible,
            "note": (
                "满足候选入队条件（static），可进入规则自学习队列"
                if eligible else "未产生可入队的确定性候选规则"
            ),
        }

        watcher_cfg = dict(wcfg)
        effective_config = {
            "host_id": host_id,
            "group_id": eff.get("group_id", ""),
            "group_name": eff.get("group_name", ""),
            "config_version": eff.get("config_version", ""),
            "watcher": {
                "enabled": bool(watcher_cfg.get("enabled", True)),
                "model": watcher_cfg.get("model") or "",
            },
            "policy": eff.get("policy") or {},
            "dlp_enabled": bool(eff.get("dlp")),
            "active_rules": [
                {"id": r.get("id"), "pattern": r.get("pattern"),
                 "action": r.get("action"), "source": r.get("source"),
                 "version": r.get("version")}
                for r in (eff.get("rules_added") or [])
            ],
            "shadow_rules": [
                {"id": r.get("id"), "pattern": r.get("pattern"),
                 "action": r.get("action")}
                for r in (eff.get("shadow_rules") or [])
            ],
        }

        return {
            "trial_id": tool_call_id,
            "input": {
                "host_id": host_id,
                "tool_name": tool_name,
                "params": params,
                "intent": intent,
                "args_text": args_text,
            },
            "effective_config": effective_config,
            "layers": layers,
            "final_decision": final,
            "self_learning": self_learning,
        }

    async def resolve_pointer_lease_expired(self, host_id: str, tool_call_id: str,
                                           reason: str = "") -> bool:
        """Mirror a lost Backend liveness lease into backend/UI state."""
        if not tool_call_id:
            return False
        key = (host_id, tool_call_id)
        task = self._active_approvals.get(key)
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        final_reason = reason or "Backend 保活中断 — fail-closed 自动拒绝"
        if host_id:
            await self._state_transition(
                host_id, tool_call_id, ApprovalState.CLOSED, outcome="deny",
                actor="pointer_lease_expired", reason=final_reason,
                delivery_status="pointer_lease_expired",
            )
        await self._broadcast({
            "type": "approval_resolved",
            "toolCallId": tool_call_id,
            "decision": "deny",
            "hostId": host_id,
            "reason": final_reason,
            "auto": True,
            "decidedBy": "pointer_lease_expired",
            **self._version_field(host_id, tool_call_id),
        })
        return True

    async def cancel_approval(self, host_id: str, tool_call_id: str,
                              reason: str = "") -> bool:
        key = (host_id, tool_call_id)
        state = self._progress_state.get(key)
        task = self._active_approvals.get(key)
        if state is None or task is None or task.done():
            return False
        final_reason = reason or "用户取消了 Watcher 研判"
        receipt = await self._deliver_decision(
            host_id, tool_call_id, "deny", final_reason,
            decision_id=str(uuid.uuid4()), actor="user_cancel",
        )
        task.cancel()
        await self._broadcast({
            "type": "approval_resolved", "toolCallId": tool_call_id,
            "hostId": host_id, "decision": "deny", "reason": final_reason,
            "auto": False, "decidedBy": "user_cancel",
            "deliveryAcknowledged": bool(receipt.get("acknowledged")),
            "deliveryApplied": bool(receipt.get("applied")),
            "deliveryReason": str(receipt.get("reason") or ""),
            **self._version_field(host_id, tool_call_id),
        })
        return True

    async def _audit_reconciled_decision(
        self, context: dict, final_action: str, final_reason: str, decided_by: str
    ) -> bool:
        """Record a Pointer terminal decision missing from the backend audit."""
        return await self._audit_record({
            "session_id": context.get("session_id", ""), "host_id": context.get("host_id", ""),
            "host_name": context.get("host_name", ""), "agent_id": context.get("agent_id", ""),
            "ts": context.get("ts", ""), "tool_name": context.get("tool_name", ""),
            "args": context.get("args", ""), "rule_hit": None,
            "watcher_decision": context.get("watcherDecision"), "severity": context.get("severity"),
            "confidence": context.get("confidence"), "watcher_reason": context.get("watcherReason"),
            "watcher_reasoning": context.get("watcherReasoning"),
            "final_action": final_action, "final_reason": final_reason, "decided_by": decided_by,
            "tool_call_id": context.get("tool_call_id", ""),
            "session_source": context.get("session_source"),
            "group_id": context.get("group_id", ""),
            "config_version": context.get("config_version", ""),
            "rule_versions": context.get("rule_versions", []),
            "_t0": context.get("_t0"),
        })
