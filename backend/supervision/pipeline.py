"""Approval orchestration (decision logic).

Replaces the decision parts of `_handle_pointer_message` and the operator-decision
/ no-viewer-drain branches of `handle_viewer_ws`, plus the module-global
`_pending_asks` and `RELAY_TYPES`.

It depends on the watcher (to evaluate), the hub (to broadcast to viewers), and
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
from dataclasses import replace

from audit.store import AuditStore
from engine.repository import RulesStore
from transport.cluster import ClusterManager
from transport.hub import ViewerHub
from skill.guard import GuardHit
from .dataflow import DataFlowGuard, DataflowEdge
from engine.honeytokens import HoneytokenRegistry
from .policy import Policy
from .decision import Decision
from .pending_registry import PendingRegistry
from .review_store import ReviewStore
from watcher.prompts import FAIL_SAFE_DECISION
from watcher.decision import PreContext
from watcher.tools import WatcherTools
from engine.evaluator import RulesEngine
from engine.safe_regex import (
    RegexError, RegexMatchTimeout, compile_pattern, search_with_timeout,
)
from .session import SessionResolver
from engine.hidden_ascii import HiddenAsciiScanner
from watcher.watcher import Watcher
from skill.contract import SkillContract, extract_contract
from skill.coexist import dangerous_pairs
from skill.model import loaded_skill_from_files
from skill.scanner import SkillScanner
from setting.service import active_skills

RELAY_TYPES = {
    "approval_request", "approval_timeout", "approval_state_snapshot",
    "llm_input", "llm_output", "model_call_ended",
}

# Frontend / plugin use "refuse"; the audit log normalises to allow|deny.
_ACTION_NORM = {"allow": "allow", "deny": "deny", "refuse": "deny", "block": "deny"}

# Pointer owns the initial 20-second machine-analysis timer.  If the final
# action is ``ask``, Backend explicitly replaces it with a separate human
# review window; automatic decisions therefore stay fast without forcing an
# operator to read and decide in the few seconds left by Watcher.
_DEFAULT_APPROVAL_TIMEOUT_MS = 20_000
_WATCHER_PHASE_MAX_SECONDS = 15.0
_OPERATOR_TRANSITION_RESERVE_SECONDS = 2.0
_OPERATOR_WINDOW_SECONDS = 60.0
_OPERATOR_WINDOW_MAX_SECONDS = 300.0
_TRANSPORT_RESERVE_SECONDS = 1.0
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


class ApprovalPipeline:
    def __init__(self, hub: ViewerHub, watcher: Watcher, cluster: ClusterManager,
                 rules: RulesEngine, policy: Policy, audit: AuditStore | None = None,
                 rules_store: RulesStore | None = None, dlp: DataFlowGuard | None = None,
                 host_resolver=None,
                 skill_store=None, contract_guard=None, history=None,
                 honeytokens: HoneytokenRegistry | None = None,
                 session_resolver: SessionResolver | None = None,
                 approval_store=None, review_store: ReviewStore | None = None):
        self._hub = hub
        self._watcher = watcher
        self._cluster = cluster
        self._rules = rules
        self._policy = policy
        self._audit = audit
        self._rules_store = rules_store
        self._scanner = HiddenAsciiScanner()
        self._dlp = dlp or DataFlowGuard()
        # 生产使用 PG 注册表以支持重启恢复；RuntimeLease 仍强制单运行实例。
        self._pending_asks = PendingRegistry(use_db=approval_store is not None)
        self._drain_grace = 20.0
        self._drain_task: asyncio.Task | None = None
        # Server 注入当前实例的在线认证身份。Pipeline 只根据角色、分组分派和
        # 待审批上下文判断是否真的有人能处理，不再把任意 Viewer 当审批人。
        self._operator_presence_provider = None
        self._expiry_tasks: dict[str, asyncio.Task] = {}
        self._sla_tasks: dict[str, asyncio.Task] = {}
        # 事后审计队列(v2):review_priority != none 的调用写入,由审计员按 SLA 消费。
        self._review_store = review_store
        self._resolve = host_resolver or (lambda _hid: {
            "watcher": {}, "policy": {}, "dlp": {},
            "rules_disabled": set(), "rules_added": [],
        })
        # AgentJudge 运行时合约检查（可选）
        self._skill_store = skill_store
        self._contract_guard = contract_guard
        self._history = history
        # 会话归属地基(方案 §2):把 approval_request 的 runId 还原成真实 sessionId。
        self._resolver = session_resolver or SessionResolver()
        # 按真实 sessionId 缓存系统提示词，供 _active_contracts 检测活跃 skill。
        self._session_prompts: dict[str, str] = {}
        # 每个 host 最近一次系统提示词，作为会话提示词查不到时的兜底（单 agent/host）
        self._host_prompts: dict[str, str] = {}
        # 已做过"组合泄密"共存检测的会话，避免每次调用重复预警
        self._coexist_checked: set[str] = set()
        # 诱捕令牌注册表（可选），None 表示禁用，不影响现有行为
        self._honeytokens = honeytokens
        # skill 同步体检用的静态扫描器（无状态）
        self._skill_scanner = SkillScanner()
        # 初次连接可能一次同步数十个 Skill。限制独立的静态体检/LLM 精修并发，
        # 避免瞬间创建大量线程和模型请求，也不占用运行时审批的 Watcher 信号量。
        self._skill_ingest_sem = asyncio.Semaphore(4)
        self._approval_store = approval_store
        # 待审批通知钩子（邮件/飞书等；由 server 注入，失败只记录不阻塞）。
        self._notifier = None
        # 实时广播脱敏（DESIGN 14.3 第 5 项）：展示通道掩码，审计仍存原始事实。
        self._mask_broadcast = True
        # 审批运营参数（DESIGN §15 建议项）
        self._operator_window_seconds = _OPERATOR_WINDOW_SECONDS
        self._sla_seconds = 45.0
        self._allowlist: list[dict] = []
        self._dual_review_severities: set[str] = {"high", "critical"}
        self._session_allow_enabled = False
        self._session_allows: "OrderedDict[tuple, None]" = OrderedDict()
        # 事件级版本号(统一事件权威状态):每次状态迁移单调递增,广播消息携带它,
        # 前端据「旧 version 不覆盖新状态」做乱序/回放防护。无 DB 额外往返——
        # 只缓存 _state_transition 已返回行里的 version。
        self._versions: dict[tuple[str, str], int] = {}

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
        """广播负载用的事件版本号;未持久化(或迁移失败)时省略,按旧式消息处理。"""
        version = self._versions.get((host_id, tool_call_id))
        return {"version": version} if version else {}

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

    def set_notifier(self, fn) -> None:
        """注入异步通知函数：``await fn(item_context_dict)``。"""
        self._notifier = fn

    def set_operator_presence_provider(self, fn) -> None:
        """注入在线身份快照提供器，返回 ``[{username, role}, ...]``。

        身份按认证会话产生；传输层不参与分组授权，事件级授权仍由 Pipeline
        使用待审批记录中的 ``_approvers`` 判断。
        """
        self._operator_presence_provider = fn

    def set_masking(self, enabled: bool) -> None:
        self._mask_broadcast = bool(enabled)

    def set_operator_window(self, seconds: float) -> None:
        try:
            self._operator_window_seconds = min(
                _OPERATOR_WINDOW_MAX_SECONDS, max(15.0, float(seconds))
            )
        except (TypeError, ValueError):
            pass

    def set_sla_seconds(self, seconds: float) -> None:
        try:
            self._sla_seconds = min(
                self._operator_window_seconds - 5.0, max(10.0, float(seconds))
            )
        except (TypeError, ValueError):
            pass

    def set_allowlist(self, entries: list[dict]) -> None:
        from engine.learning import validate_pattern
        cleaned = []
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            tool = str(entry.get("tool") or "*")
            pattern = str(entry.get("pattern") or "")
            if not pattern:
                continue
            valid, _ = validate_pattern(pattern)
            if not valid:
                continue
            cleaned.append({
                "tool": tool,
                "pattern": pattern,
                "reason": str(entry.get("reason") or "")[:200],
            })
        self._allowlist = cleaned

    def set_dual_review(self, severities: list[str]) -> None:
        self._dual_review_severities = {
            str(level).lower() for level in (severities or [])
            if str(level).lower() in ("low", "medium", "high", "critical")
        }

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

    def _match_allowlist(self, tool_name: str, args_text: str) -> dict | None:
        """免审白名单：确定性门全部放行后，命中即自动放行（不豁免规则/合约/DLP）。"""
        for entry in self._allowlist:
            selector = entry.get("tool") or "*"
            if selector not in ("", "*", tool_name):
                continue
            try:
                if search_with_timeout(compile_pattern(entry["pattern"]), args_text):
                    return entry
            except (RegexError, RegexMatchTimeout):
                continue
        return None

    def _mask_event(self, data: dict) -> dict:
        """广播前递归脱敏，包括列表文本和协议新增字段。"""
        if not self._mask_broadcast:
            return data
        from setting.redact import redact_params
        return redact_params(data)

    def set_drain_grace(self, seconds) -> None:
        try:
            self._drain_grace = max(0.0, float(seconds))
        except (TypeError, ValueError):
            pass

    # ── AgentJudge 合约辅助 ──────────────────────────────────────────────────────

    async def _active_contracts(self, session_id: str, host_id: str | None = None) -> list:
        """解析当前会话活跃的 SkillContract 列表。无 skill_store/contract_guard 时返回空列表。

        approval_request 只带 runId、不带 sessionId，故按 runId 查系统提示词；
        查不到再退回该 host 最近一次系统提示词（单 agent/host 场景下可靠）。
        """
        if self._skill_store is None or self._contract_guard is None:
            return []
        prompt = self._session_prompts.get(session_id, "")
        if not prompt and host_id is not None:
            prompt = self._host_prompts.get(host_id, "")
        if not prompt:
            return []
        listed = self._skill_store.list()
        if inspect.isawaitable(listed):
            listed = await listed
        known = [s["name"] for s in listed]
        names = active_skills(prompt, known)
        out = []
        for n in names:
            rec = self._skill_store.get(n)
            if inspect.isawaitable(rec):
                rec = await rec
            if rec and rec.get("status") == "active":
                out.append(SkillContract.from_dict(rec["contract"]))
        return out

    async def _ingest_skill(self, host_id: str, data: dict) -> None:
        """接收 agent pointer 同步来的 skill 文件 → 静态体检 + 抽契约 + 入库 + 通知前端。"""
        if self._skill_store is None:
            return
        name = data.get("skill") or ""
        files = data.get("files") or {}
        if not name or not isinstance(files, dict):
            return
        try:
            skill = loaded_skill_from_files(name, files)
            # 重连时 Pointer 会重发清单；内容未变化则只刷新部署心跳，不重复扫描或调用 LLM。
            existing = await self._skill_store.get(skill.name)
            if existing and existing.get("hash") == skill.package_hash:
                await self._skill_store.record_deployment(
                    host_id, skill.name, skill.package_hash
                )
                risk = existing.get("risk") or "low"
                contract = SkillContract.from_dict(existing["contract"])
            else:
                async with self._skill_ingest_sem:
                    findings = self._skill_scanner.scan(skill)
                    # 言端 LLM 精修:watcher 已配 DeepSeek 时注入其 complete 适配器,否则退回纯正则地板。
                    # extract_contract 含 LLM 网络调用 → 整体挪进 to_thread,绝不阻塞事件循环。
                    llm = self._watcher.complete if (self._watcher is not None and self._watcher.is_configured) else None
                    # 契约整合器内部完成 §⑥ 风险定级（加权 + 硬规则下限），risk 取 contract.risk
                    contract = await asyncio.to_thread(extract_contract, skill, findings, llm)
                    risk = contract.risk
                    findings_dicts = [
                        {"rule_id": f.rule_id, "category": f.category, "severity": f.severity,
                         "message": f.message, "evidence": f.evidence, "where": f.where,
                         "line": f.line, "confidence": f.confidence}
                        for f in findings
                    ]
                    await self._skill_store.upsert(contract, findings_dicts, risk)
                    await self._skill_store.record_deployment(
                        host_id, contract.skill, contract.package_hash
                    )
        except Exception as e:
            _log.info(f" skill 同步体检失败 {name!r}: {e!r}")
            return
        _log.info(f" skill_sync 已体检: {contract.skill} risk={risk} (host {host_id[:8]})")
        await self._hub.broadcast({
            "type": "skill_synced", "skill": contract.skill,
            "risk": risk, "status": "active", "hostId": host_id,
            "packageHash": contract.package_hash,
        })

    async def _remove_skill_deployment(self, host_id: str, data: dict) -> None:
        """Mark a Skill removed from one host without deleting scan history."""
        if self._skill_store is None:
            return
        name = str(data.get("skill") or "").strip()
        if not name:
            return
        await self._skill_store.mark_deployment_removed(host_id, name)
        _log.info(f" skill_removed: {name} (host {host_id[:8]})")
        await self._hub.broadcast({
            "type": "skill_removed", "skill": name, "hostId": host_id,
        })

    async def _maybe_warn_coexist(self, host_id: str, session_id: str, contracts: list, host_name: str, ts: str) -> None:
        """组合泄密预警：活跃 skill 集合里若存在「一个读私有 + 另一个能外发」的危险配对，
        会话级预警一次(非逐调用拦截——组合本身不等于已发生攻击，真外泄那刻由 DLP 门拦)。"""
        if not session_id or session_id in self._coexist_checked:
            return
        self._coexist_checked.add(session_id)
        if len(self._coexist_checked) > 2000:                 # 防无界增长
            self._coexist_checked = set(list(self._coexist_checked)[-1000:])
        for p in dangerous_pairs(contracts):
            _log.info(f" 组合泄密预警: {p['a']} + {p['b']} (host {host_id[:8]})")
            await self._hub.broadcast({
                "type": "coexist_warning", "hostId": host_id,
                "a": p["a"], "b": p["b"], "risk": p["risk"], "reason": p["reason"],
            })
            if self._audit is not None:
                try:
                    await self._audit.note_alert(
                        session_id, host_id, host_name, "coexist", "exfil_chain", p["reason"], ts)
                except Exception as e:
                    _log.info(f" coexist note_alert failed: {e!r}")

    async def _emit_skill_violation(self, host_id, tool_call_id, ghit) -> None:
        """广播 skill_violation 事件，通知前端合约违规详情。"""
        await self._hub.broadcast({
            "type": "skill_violation",
            "toolCallId": tool_call_id,
            "hostId": host_id,
            "kind": ghit.kind,
            "rule": ghit.rule,
            "skill": ghit.skill,
            "reason": ghit.reason,
            "evidence": ghit.evidence,
            "action": ghit.action,
        })

    # ── 数据流边:归因 + 广播 + 存证 ────────────────────────────────────────────
    def _attribute_edge(self, edge: DataflowEdge, contracts: list) -> DataflowEdge:
        """用静态契约把 source/sink 归到具体 skill(精确才点名,否则留空=会话级疑点)。

        - 单一活跃 skill:source/sink 同归它,cross_skill=False(同 skill 读又发,非组合泄密)。
        - 多 skill:source 归到「读私有」的 skill、sink 归到「能外发」的 skill;
          两者不同才标 cross_skill(真·组合泄密 A→B)。
        """
        if not contracts:
            return edge
        if len(contracts) == 1:
            s = contracts[0].skill
            return replace(edge, source_skill=s, sink_skill=s, cross_skill=False)
        src = next((c.skill for c in contracts if (c.trifecta or {}).get("reads_private")), "")
        snk = next((c.skill for c in contracts if (c.trifecta or {}).get("external_comms")), "")
        return replace(edge, source_skill=src, sink_skill=snk,
                       cross_skill=bool(src and snk and src != snk))

    async def _emit_dataflow_edge(self, host_id: str, session_id: str, edge: DataflowEdge,
                                  reliable: bool, ts: str) -> None:
        """把一条数据流边广播给前端(画时间轴箭头)并写入审计存证(可回放)。"""
        payload = {"type": "dataflow_edge", "hostId": host_id, "sessionId": session_id,
                   "reliable": reliable, **edge.to_payload()}
        await self._hub.broadcast(payload)
        if self._audit is not None:
            try:
                await self._audit.note_dataflow_edge(
                                        session_id, host_id, edge.to_payload(), ts, reliable)
            except Exception as e:
                _log.info(f" dataflow_edge persist failed: {e!r}")

    # ── No-eligible-operator fail-closed, with a grace period ──
    def note_viewer_connected(self) -> None:
        """Legacy hook kept for transport-compatible tests.

        Production uses :meth:`operator_presence_changed`, because an auditor
        connection must not cancel fail-closed protection.
        """
        if self._drain_task and not self._drain_task.done():
            self._drain_task.cancel()
        self._drain_task = None

    async def schedule_drain_on_no_viewers(self) -> None:
        """Compatibility name for recalculating event-level approval capacity."""
        await self.operator_presence_changed()

    async def _online_operators(self) -> list[dict]:
        if self._operator_presence_provider is None:
            # Isolated pipeline tests historically expose only hub.count. Keep
            # that fallback without weakening production, where Server always
            # installs the authenticated identity provider.
            if self._hub.count > 0:
                return [{"username": "legacy-viewer", "role": "admin"}]
            return []
        try:
            operators = self._operator_presence_provider()
            if inspect.isawaitable(operators):
                operators = await operators
        except Exception as exc:
            _log.warning("operator presence unavailable; treating as unattended: %r", exc)
            return []
        unique: dict[str, dict] = {}
        for operator in operators or []:
            if not isinstance(operator, dict):
                continue
            username = str(operator.get("username") or "").strip()
            role = str(operator.get("role") or "").strip()
            user_id = str(operator.get("userId") or "")
            if username and role in ("admin", "approver"):
                unique[user_id or username] = {
                    "userId": user_id, "username": username, "role": role,
                }
        return list(unique.values())

    @staticmethod
    def _operator_can_handle(ask_info: dict, operator: dict) -> bool:
        role = str(operator.get("role") or "")
        username = str(operator.get("username") or "")
        user_id = str(operator.get("userId") or "")
        if role == "admin":
            return True
        if role != "approver" or not username:
            return False
        approver_ids = [str(value) for value in (ask_info.get("_approver_ids") or [])]
        if approver_ids:
            return bool(user_id) and user_id in approver_ids
        approvers = ask_info.get("_approvers") or []
        return not approvers or username in approvers

    async def _unattended_pending(self) -> list[tuple[str, dict]]:
        operators = await self._online_operators()
        return [
            (tool_call_id, ask_info)
            for tool_call_id, ask_info in await self._pending_asks.items()
            if not any(self._operator_can_handle(ask_info, op) for op in operators)
        ]

    async def operator_presence_changed(
        self, *, immediate: bool = False, reason: str = "",
        decided_by: str = "policy", departed_operator: dict | None = None,
    ) -> None:
        """Re-evaluate every pending event after a login/logout/disconnect.

        A single online approver may cover one host group but not another, so
        the decision is event-specific. Intentional session revocation drains
        newly unattended events immediately; network loss uses the grace.
        """
        unattended = await self._unattended_pending()
        if not unattended:
            if self._drain_task and not self._drain_task.done():
                self._drain_task.cancel()
            self._drain_task = None
            return
        if immediate and departed_operator:
            newly_unattended = [
                item for item in unattended
                if self._operator_can_handle(item[1], departed_operator)
            ]
            if newly_unattended:
                await self._deny_pending(
                    newly_unattended,
                    reason or "无合格审批人在线 — fail-closed 自动拒绝",
                    decided_by,
                )
                unattended = await self._unattended_pending()
                if not unattended:
                    if self._drain_task and not self._drain_task.done():
                        self._drain_task.cancel()
                    self._drain_task = None
                    return
        if self._drain_task and not self._drain_task.done():
            return
        self._drain_task = asyncio.create_task(self._delayed_drain())

    async def _add_pending_ask(self, tool_call_id: str, item: dict,
                               analysis: dict, rule: dict | None = None) -> bool:
        """Register an operator decision and start the no-viewer deadline.

        Previously the grace timer was only started when the last connected
        viewer disconnected.  A request created while the viewer count was
        already zero therefore remained pending until Pointer's much longer
        transport timeout.  Starting it at registration covers both paths.
        """
        host_id = str(item.get("host_id") or "")
        if self._approval_store is not None:
            saved = await self._state_transition(
                host_id, tool_call_id, "pending_operator",
                context=item,
                request_event=item.get("_request_payload") or {},
                analysis_event={
                    "type": "approval_analysis", "toolCallId": tool_call_id,
                    "hostId": host_id, "llm_analysis": analysis,
                    **({"rule": rule} if rule else {}),
                },
                rule=rule or {}, deadline_at=item.get("_deadline_at"),
                reason=str(analysis.get("reason") or ""),
            )
            if saved is None:
                return False
        await self._register_pending_memory(tool_call_id, item)
        if self._notifier is not None:
            asyncio.ensure_future(self._notify_pending(tool_call_id, item))
        return True

    async def _notify_pending(self, tool_call_id: str, item: dict) -> None:
        try:
            await self._notifier(item)
        except Exception as exc:
            _log.warning("approval notification failed call=%s: %r",
                         tool_call_id[:8], exc)

    async def _register_pending_memory(self, tool_call_id: str, item: dict) -> None:
        await self._pending_asks.add(tool_call_id, item)
        sla_seconds = max(1.0, self._sla_seconds)
        old_sla = self._sla_tasks.pop(tool_call_id, None)
        if old_sla and not old_sla.done():
            old_sla.cancel()
        self._sla_tasks[tool_call_id] = asyncio.create_task(
            self._escalate_pending(tool_call_id, sla_seconds)
        )
        deadline = item.get("_deadline_mono")
        if deadline is not None:
            old = self._expiry_tasks.pop(tool_call_id, None)
            if old and not old.done():
                old.cancel()
            self._expiry_tasks[tool_call_id] = asyncio.create_task(
                self._expire_pending(tool_call_id, max(0.0, float(deadline) - time.monotonic()))
            )
        await self.operator_presence_changed()

    async def _expire_pending(self, tool_call_id: str, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            item = await self._pending_asks.pop(tool_call_id)
            if item is not None:
                reason = "审批总时限已到 — fail-closed 自动拒绝"
                host_id = item.get("host_id", "")
                receipt = await self._deliver_decision(
                    host_id, tool_call_id, "deny", reason,
                )
                await self._audit_resolve_ask(
                    item, "deny", reason, "backend_timeout",
                )
                await self._hub.broadcast({
                    "type": "approval_resolved",
                    "toolCallId": tool_call_id,
                    "decision": "deny",
                    "hostId": host_id,
                    "reason": reason,
                    "auto": True,
                    "decidedBy": "backend_timeout",
                    "durationMs": self._elapsed_ms(item),
                    "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                    "deliveryApplied": bool(receipt.get("applied")),
                    "deliveryReason": str(receipt.get("reason") or ""),
                    **self._version_field(host_id, tool_call_id),
                })
        except asyncio.CancelledError:
            return
        finally:
            current = self._expiry_tasks.get(tool_call_id)
            if current is asyncio.current_task():
                self._expiry_tasks.pop(tool_call_id, None)

    async def _escalate_pending(self, tool_call_id: str, delay: float) -> None:
        """SLA 升级：窗口内无人认领时广播升级并再次通知（仍无人则按硬时限 fail-closed）。"""
        try:
            await asyncio.sleep(delay)
            item = await self._pending_asks.get(tool_call_id)
            if item is None or item.get("_escalated"):
                return
            item["_escalated"] = True
            host_id = str(item.get("host_id") or "")
            await self._hub.broadcast({
                "type": "approval_escalated",
                "toolCallId": tool_call_id,
                "hostId": host_id,
                "reason": "审批 SLA 到期，等待更高级处理",
                **self._version_field(host_id, tool_call_id),
            })
            if self._notifier is not None:
                asyncio.ensure_future(self._notify_pending(tool_call_id, item))
        except asyncio.CancelledError:
            return
        finally:
            current = self._sla_tasks.get(tool_call_id)
            if current is asyncio.current_task():
                self._sla_tasks.pop(tool_call_id, None)

    def _cancel_expiry(self, tool_call_id: str) -> None:
        task = self._expiry_tasks.pop(tool_call_id, None)
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
        sla = self._sla_tasks.pop(tool_call_id, None)
        if sla and sla is not asyncio.current_task() and not sla.done():
            sla.cancel()

    @staticmethod
    def _elapsed_ms(context: dict) -> int | None:
        started = context.get("_t0")
        if started is None:
            return None
        return max(0, int((time.perf_counter() - started) * 1000))

    async def _delayed_drain(self) -> None:
        try:
            await asyncio.sleep(self._drain_grace)
        except asyncio.CancelledError:
            return
        finally:
            if self._drain_task is asyncio.current_task():
                self._drain_task = None
        unattended = await self._unattended_pending()
        if unattended:
            _log.info(
                " no eligible operators for %.0fs — denying %d unattended ask(s)",
                self._drain_grace, len(unattended),
            )
            await self._deny_pending(
                unattended,
                "无合格审批人在线 — fail-closed 自动拒绝",
                "policy",
            )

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
            host_id, tool_call_id, "decision_sent", outcome=action,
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
                host_id, tool_call_id, "pointer_ack",
                outcome=str(receipt.get("terminalDecision") or action),
                reason=str(receipt.get("reason") or reason),
                decision_id=str(receipt.get("decisionId") or decision_id),
                delivery_status=delivery_status,
            )
            await self._state_transition(
                host_id, tool_call_id,
                "closed" if receipt.get("applied") or receipt.get("conflict") else "failed",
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

    async def _open_operator_window(
        self, host_id: str, tool_call_id: str,
        timeout_seconds: float | None = None,
    ) -> dict:
        """Ask Pointer to replace its analysis deadline with a human deadline.

        Older transport test doubles do not implement the staged protocol; in
        that case retain the legacy deadline so decision-policy unit tests stay
        independent of transport details. Production ClusterManager always
        returns an acknowledged receipt.
        """
        open_window = getattr(self._cluster, "open_operator_window", None)
        if open_window is None:
            return {"acknowledged": None, "applied": None, "reason": "legacy_transport"}
        try:
            window_seconds = (
                self._operator_window_seconds
                if timeout_seconds is None else timeout_seconds
            )
            return await open_window(
                host_id, tool_call_id, timeout_seconds=window_seconds
            )
        except Exception as exc:
            _log.warning("operator window failed host=%s call=%s: %r",
                         host_id[:8], tool_call_id[:8], exc)
            return {"acknowledged": False, "applied": False, "reason": repr(exc)}

    async def _escalate_to_operator(
        self, host_id: str, tool_call_id: str, ask_context: dict,
        analysis: dict, rule: dict | None = None,
    ) -> bool:
        """Open a confirmed human window, register it, and update viewers."""
        ask_context["_dual"] = (
            str(ask_context.get("severity") or "medium").lower()
            in self._dual_review_severities
        )
        window = await self._open_operator_window(host_id, tool_call_id)
        window_applied = window.get("applied")
        operator_deadline_at = str(window.get("deadlineAt") or "")
        operator_timeout_ms = int(
            window.get("timeoutMs") or (self._operator_window_seconds * 1000)
        )

        # Production transport must confirm the new deadline. Exposing buttons
        # without that ACK would create an approval Pointer can no longer honour.
        if window_applied is False:
            reason = "无法建立人工审批窗口 — fail-closed 自动拒绝"
            receipt = await self._deliver_decision(
                host_id, tool_call_id, "deny", reason
            )
            await self._audit_resolve_ask(
                ask_context, "deny", reason, "approval_window"
            )
            await self._hub.broadcast({
                "type": "approval_analysis", "toolCallId": tool_call_id,
                "hostId": host_id, "operatorWindowExtended": False,
                "llm_analysis": analysis, **({"rule": rule} if rule else {}),
                **self._version_field(host_id, tool_call_id),
            })
            await self._hub.broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "decision": "deny", "hostId": host_id, "reason": reason,
                "auto": True, "decidedBy": "approval_window",
                "durationMs": self._elapsed_ms(ask_context),
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                **self._version_field(host_id, tool_call_id),
            })
            return False

        if window_applied is True:
            # Backend expires one second before Pointer so the terminal deny
            # can be delivered and acknowledged inside the human window.
            ask_context["_deadline_mono"] = time.monotonic() + max(
                0.1, operator_timeout_ms / 1000.0 - _TRANSPORT_RESERVE_SECONDS
            )
            if not operator_deadline_at:
                operator_deadline_at = datetime.fromtimestamp(
                    time.time() + operator_timeout_ms / 1000.0,
                    tz=timezone.utc,
                ).isoformat()
            ask_context["_deadline_at"] = operator_deadline_at

        if not await self._add_pending_ask(tool_call_id, ask_context, analysis, rule):
            reason = "审批状态无法持久化 — fail-closed 自动拒绝"
            receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
            await self._audit_resolve_ask(ask_context, "deny", reason, "approval_store")
            await self._hub.broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "decision": "deny", "hostId": host_id, "reason": reason,
                "auto": True, "decidedBy": "approval_store",
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                **self._version_field(host_id, tool_call_id),
            })
            return False
        ask_context["_last_analysis"] = analysis
        await self._hub.broadcast({
            "type": "approval_analysis", "toolCallId": tool_call_id,
            "hostId": host_id,
            "operatorWindowExtended": window_applied is True,
            "operatorTimeoutSeconds": (
                operator_timeout_ms // 1000 if window_applied is True else None
            ),
            "operatorDeadlineAt": operator_deadline_at or None,
            "llm_analysis": analysis,
            "approvers": ask_context.get("_approvers") or [],
            "approverIds": ask_context.get("_approver_ids") or [],
            "dualReview": bool(ask_context.get("_dual")),
            **({"rule": rule} if rule else {}),
            **self._version_field(host_id, tool_call_id),
        })
        return True

    async def extend_operator_window(
        self, tool_call_id: str, extra_seconds: int = 30,
        operator: str = "", role: str = "", operator_id: str = "",
    ) -> bool:
        """给待审批事件延长人工窗口（有上限），并广播新截止时间。"""
        ask_info = await self._pending_asks.get(tool_call_id)
        if ask_info is None:
            return False
        approvers = ask_info.get("_approvers") or []
        approver_ids = [str(value) for value in (ask_info.get("_approver_ids") or [])]
        if role != "admin":
            # M12: v2 approverIds 优先;旧 approvers 名单仅兼容。
            if approver_ids:
                if str(operator_id or "") not in approver_ids:
                    return False
            elif approvers and operator not in approvers:
                return False
        host_id = str(ask_info.get("host_id") or "")
        remaining = max(0.0, float(ask_info.get("_deadline_mono") or 0) - time.monotonic())
        new_timeout = min(
            _OPERATOR_WINDOW_MAX_SECONDS,
            remaining + max(5, min(300, int(extra_seconds))),
        )
        window = await self._open_operator_window(
            host_id, tool_call_id, timeout_seconds=new_timeout
        )
        if window.get("applied") is not True:
            return False
        deadline_at = str(window.get("deadlineAt") or "")
        timeout_ms = int(window.get("timeoutMs") or new_timeout * 1000)
        ask_info["_deadline_at"] = deadline_at
        ask_info["_deadline_mono"] = time.monotonic() + max(
            0.1, timeout_ms / 1000.0 - _TRANSPORT_RESERVE_SECONDS
        )
        # 重置到期任务与 SLA 升级计时（保留已升级标记，避免重复通知）。
        old = self._expiry_tasks.pop(tool_call_id, None)
        if old and not old.done():
            old.cancel()
        self._expiry_tasks[tool_call_id] = asyncio.create_task(
            self._expire_pending(
                tool_call_id,
                max(0.0, float(ask_info["_deadline_mono"]) - time.monotonic()),
            )
        )
        if ask_info.get("_escalated"):
            ask_info["_escalated"] = False
            self._sla_tasks[tool_call_id] = asyncio.create_task(
                self._escalate_pending(tool_call_id, max(1.0, self._sla_seconds))
            )
        await self._state_transition(
            host_id, tool_call_id, "pending_operator", deadline_at=deadline_at
        )
        await self._hub.broadcast({
            "type": "approval_analysis",
            "toolCallId": tool_call_id,
            "hostId": host_id,
            "operatorWindowExtended": True,
            "operatorTimeoutSeconds": timeout_ms // 1000,
            "operatorDeadlineAt": deadline_at or None,
            "llm_analysis": ask_info.get("_last_analysis") or {
                "decision": "ask",
                "reason": str(ask_info.get("llmReason") or ""),
                "severity": str(ask_info.get("severity") or "medium"),
                "confidence": float(ask_info.get("confidence") or 0),
                "signals": ask_info.get("signals") or [],
            },
            **self._version_field(host_id, tool_call_id),
        })
        return True

    # ── Inbound message from a host's pointer plugin ──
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
        if mtype == "approval_timeout":
            await self.resolve_pointer_timeout(host_id, data.get("toolCallId") or "",
                                               data.get("reason") or "")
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
                            data.get("timestamp") or "", "start", data.get("intent") or "",
                            group_id=event_eff.get("group_id", ""),
                            provider=data.get("provider") or "", model=data.get("model") or "",
                            principal=data.get("agentId") or data.get("principal") or "",
                        )
                    except Exception as e:
                        _log.info(f" audit note_model_run failed: {e!r}")

        # model_call_ended:补 model_run 的「收尾」边界事件(方案 §6 trace:每条 llm_input/收尾)。
        # 之前只透传不入账,时间轴只能标 run 起点、画不出 run 闭合。用 resolver 把 runId 还原成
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
        await self._hub.broadcast(self._mask_event(data))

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
                outcome = "allow" if terminal.get("decision") == "allow" else "deny"
                reason = str(terminal.get("reason") or "Pointer 已在 Backend 断开期间完成裁决")
                await self._pending_asks.pop(tool_call_id)
                self._cancel_expiry(tool_call_id)
                await self._state_transition(
                    host_id, tool_call_id, "closed", outcome=outcome,
                    actor="pointer_reconcile", reason=reason,
                    decision_id=str(terminal.get("decisionId") or ""),
                    delivery_status="reconciled",
                )
                if context.get("session_id"):
                    await self._audit_resolve_ask(
                        context, outcome, reason, "pointer_reconcile"
                    )
                await self._hub.broadcast({
                    "type": "approval_resolved", "toolCallId": tool_call_id,
                    "hostId": host_id, "decision": outcome, "reason": reason,
                    "auto": True, "decidedBy": "pointer_reconcile",
                    "deliveryAcknowledged": True, "deliveryApplied": True,
                    **self._version_field(host_id, tool_call_id),
                })
                continue

            pending = pointer_pending.get(tool_call_id)
            if row.get("state") == "pending_operator" and pending:
                deadline_text = str(pending.get("deadlineAt") or row.get("deadline_at") or "")
                try:
                    remaining = datetime.fromisoformat(
                        deadline_text.replace("Z", "+00:00")
                    ).timestamp() - time.time()
                except (TypeError, ValueError):
                    remaining = 0.0
                context["_deadline_at"] = deadline_text
                context["_deadline_mono"] = time.monotonic() + max(0.0, remaining - _TRANSPORT_RESERVE_SECONDS)
                if await self._pending_asks.get(tool_call_id) is None:
                    await self._register_pending_memory(tool_call_id, context)
                request_event = row.get("request_event") or {}
                analysis_event = row.get("analysis_event") or {}
                if request_event:
                    await self._hub.broadcast({
                        **self._mask_event(request_event),
                        **self._version_field(host_id, tool_call_id),
                    })
                if analysis_event:
                    analysis_event = {
                        **self._mask_event(analysis_event),
                        "operatorDeadlineAt": deadline_text or None,
                        "operatorWindowExtended": True,
                        **self._version_field(host_id, tool_call_id),
                    }
                    await self._hub.broadcast(analysis_event)
                continue

            if row.get("state") in ("decision_sent", "pointer_ack") and pending:
                await self._deliver_decision(
                    host_id, tool_call_id, str(row.get("outcome") or "deny"),
                    str(row.get("reason") or "恢复未确认裁决"),
                    decision_id=str(row.get("decision_id") or ""),
                )
                continue

            reason = "Backend 重启后无法在 Pointer 找到有效审批 — fail-closed 自动拒绝"
            if pending:
                await self._deliver_decision(host_id, tool_call_id, "deny", reason)
            else:
                await self._state_transition(
                    host_id, tool_call_id, "failed", outcome="deny",
                    actor="pointer_reconcile", reason=reason,
                    delivery_status="missing_at_pointer",
                )
            await self._hub.broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "hostId": host_id, "decision": "deny", "reason": reason,
                "auto": True, "decidedBy": "pointer_reconcile",
                **self._version_field(host_id, tool_call_id),
            })

        # Pointer must never retain a call for which the authoritative backend
        # has no durable context. Close such an orphan fail-closed.
        for tool_call_id in pointer_pending.keys() - durable_ids:
            await self._deliver_decision(
                host_id, tool_call_id, "deny",
                "Pointer 存在未登记审批 — fail-closed 自动拒绝",
            )

    async def _handle_approval_request(self, host_id: str, data: dict) -> None:
        t0 = time.perf_counter()   # 门链耗时起点(供 §15「检测延迟(不含 LLM)」KPI)
        raw = self._resolve(host_id)
        eff = await raw if inspect.iscoroutine(raw) else raw
        tool_call_id = data.get("toolCallId", "")
        if not isinstance(tool_call_id, str) or not tool_call_id.strip():
            _log.warning("approval_request without toolCallId rejected for host %s", host_id[:8])
            return
        tool_call_id = tool_call_id.strip()
        try:
            approval_timeout_ms = int(data.get("approvalTimeoutMs") or _DEFAULT_APPROVAL_TIMEOUT_MS)
        except (TypeError, ValueError):
            approval_timeout_ms = _DEFAULT_APPROVAL_TIMEOUT_MS
        # The first protocol phase is at most 20 seconds even if an older or
        # modified Pointer still sends its former 120-second setting. A final
        # ``ask`` receives a separate operator window below.
        approval_timeout_ms = max(1_000, min(_DEFAULT_APPROVAL_TIMEOUT_MS, approval_timeout_ms))
        deadline_mono = time.monotonic() + max(
            0.1, approval_timeout_ms / 1000.0 - _TRANSPORT_RESERVE_SECONDS
        )
        # 地基:approval_request 通常只带 runId，用 SessionResolver 还原真实会话键，
        # 让跨步污点/合约/审计在整段对话(而非单个 run)上保持一致。
        run_id = data.get("runId") or ""
        resolution = self._resolver.resolve(
            run_id, host_id, data.get("sessionId") or data.get("session_id") or "")
        session_id = resolution.session_id or f"host:{host_id}:call:{tool_call_id}"
        session_source = resolution.source if resolution.session_id else "call_fallback"
        tool_name = data.get("toolName") or ""
        args = data.get("params") or {}
        intent = data.get("intent") or None
        host_name = data.get("hostName") or ""
        agent_id = data.get("agentId") or data.get("principal") or ""
        ts = data.get("timestamp") or datetime.now(timezone.utc).isoformat()
        args_text = _args_text(args)

        # Shared audit context for whichever path resolves this call. Runtime-only
        # keys prefixed with ``_`` are ignored by AuditStore; identity, config and
        # rule-version fields are covered by the v2 audit HMAC.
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
            "_t0": t0, "_deadline_mono": deadline_mono,
            "approval_timeout_ms": approval_timeout_ms,
            "_approvers": list(eff.get("approvers") or []),
            "_approver_ids": list(eff.get("approver_ids") or []),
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
            await self._hub.broadcast({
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
            await self._hub.broadcast({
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
            host_id, tool_call_id, "evaluating", context=actx,
        )
        await self._hub.broadcast({
            **self._mask_event(data),
            **self._version_field(host_id, tool_call_id),
        })

        # v2:Phase 0 确定性守卫发现统一收集进 PreContext,ask 命中不再转实时人工。
        precontext = PreContext()

        # 1.2) 诱捕令牌检查 — 最廉价的确定性绊线，零误报，铁证恶意
        #      在 HiddenAscii 之前运行；honeytokens=None 时完全透明
        if self._honeytokens is not None:
            ht = self._honeytokens.check(args_text + " " + (intent or ""))
            if ht is not None:
                reason = f"[诱捕令牌] 访问了诱捕诱饵(铁证恶意): {ht[:40]}"
                receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
                await self._hub.broadcast({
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
            receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "decision": "deny",
                "hostId": host_id,
                "reason": reason,
                "auto": True,
                "decidedBy": "scanner",
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                "durationMs": self._elapsed_ms(actx),
                **self._version_field(host_id, tool_call_id),
            })
            await self._audit_record({
                **actx, "rule_hit": None,
                "watcher_decision": None, "severity": "critical", "confidence": None,
                "watcher_reason": None, "final_action": "deny", "final_reason": reason,
                "decided_by": "scanner",
            })
            return

        # 2) RulesEngine — deterministic pre-filter. A hit denies outright,
        #    sparing an LLM call (DESIGN.md §5).
        shadow_hit = (
            self._rules.check_shadow(tool_name, args, eff.get("shadow_rules"))
            if hasattr(self._rules, "check_shadow") else None
        )
        if shadow_hit is not None and self._rules_store is not None:
            await self._rules_store.record_shadow_hit(shadow_hit.rule_id)
            await self._hub.broadcast({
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

        hit = self._rules.check(tool_name, args, eff.get("rules_disabled"), eff.get("rules_added"))
        if hit is not None:
            reason = f"[规则{'拦截' if hit.action == 'deny' else '复核'}] {hit.reason}"
            _log.info(f" RulesEngine {hit.action} rule={hit.rule_id} {tool_call_id[:8]}")
            if hit.action == "ask":
                # v2:复核级规则命中不再转人工,作为证据交给 watcher agent。
                precontext.rules_ask_hits.append({
                    "rule_id": hit.rule_id, "pattern": hit.pattern,
                    "source": hit.source, "version": hit.version,
                    "action": hit.action, "severity": hit.severity,
                    "reason": hit.reason,
                })
                await self._hub.broadcast({
                    "type": "rule_guard_hit", "toolCallId": tool_call_id,
                    "hostId": host_id, "rule": {
                        "id": hit.rule_id, "pattern": hit.pattern,
                        "action": "ask", "severity": hit.severity,
                    },
                    **self._version_field(host_id, tool_call_id),
                })
            else:
                receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
                await self._hub.broadcast({
                    "type": "approval_resolved",
                    "toolCallId": tool_call_id,
                    "decision": "deny",
                    "hostId": host_id,
                    "reason": reason,
                    "auto": True,
                    "decidedBy": "rules",
                    "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                    "deliveryApplied": bool(receipt.get("applied")),
                    "deliveryReason": str(receipt.get("reason") or ""),
                    "durationMs": self._elapsed_ms(actx),
                    "rule": {
                        "id": hit.rule_id, "pattern": hit.pattern,
                        "source": hit.source, "version": hit.version,
                    },
                    **self._version_field(host_id, tool_call_id),
                })
                await self._audit_record({
                    **actx, "rule_hit": hit.rule_id,
                    "watcher_decision": None, "severity": hit.severity, "confidence": None,
                    "watcher_reason": None, "final_action": "deny", "final_reason": reason,
                    "decided_by": "rules",
                })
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
                        receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
                        await self._hub.broadcast({
                            "type": "approval_resolved",
                            "toolCallId": tool_call_id,
                            "decision": "deny",
                            "hostId": host_id,
                            "reason": reason,
                            "auto": True,
                            "decidedBy": "contract",
                            "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                            "deliveryApplied": bool(receipt.get("applied")),
                            "deliveryReason": str(receipt.get("reason") or ""),
                            "durationMs": self._elapsed_ms(actx),
                            **self._version_field(host_id, tool_call_id),
                        })
                        await self._audit_record({
                            **actx, "rule_hit": ghit.rule,
                            "watcher_decision": None, "severity": "high", "confidence": None,
                            "watcher_reason": None, "final_action": "deny", "final_reason": reason,
                            "decided_by": "contract",
                        })
                        return
                    else:  # "ask" → v2:作为证据交给 watcher agent,不再转实时人工。
                        precontext.contract_ask_hits.append({
                            "rule": ghit.rule, "kind": ghit.kind,
                            "action": ghit.action, "reason": ghit.reason,
                        })
                        await self._hub.broadcast({
                            "type": "contract_guard_hit", "toolCallId": tool_call_id,
                            "hostId": host_id, "contract": {
                                "kind": ghit.kind, "rule": ghit.rule,
                                "action": "ask",
                            },
                            **self._version_field(host_id, tool_call_id),
                        })

        # 2.5) 数据流门(方案 §4,核心创新):敏感或被外部污染的数据流向外部出口,
        #      即便动作本身看起来正常也拦/转人工——控制流门看不到跨步外泄。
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
                receipt = await self._deliver_decision(host_id, tool_call_id, "deny", reason)
                await self._hub.broadcast({
                    "type": "approval_resolved", "toolCallId": tool_call_id, "decision": "deny",
                    "hostId": host_id, "reason": reason, "auto": True, "decidedBy": "dataflow",
                    "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                    "deliveryApplied": bool(receipt.get("applied")),
                    "deliveryReason": str(receipt.get("reason") or ""),
                    "durationMs": self._elapsed_ms(actx),
                    **self._version_field(host_id, tool_call_id),
                })
                await self._audit_record({
                    **actx, "rule_hit": dlp_hit.rule or None, "watcher_decision": None,
                    "severity": dlp_hit.severity, "confidence": None, "watcher_reason": None,
                    "watcher_reasoning": None, "final_action": "deny", "final_reason": reason,
                    "decided_by": "dataflow",
                })
                return
            # ask → v2:作为证据交给 watcher agent,不再转实时人工。
            _log.info(f" DLP ask {tool_call_id[:8]}: {dlp_hit.reason} → PreContext")
            precontext.dataflow_ask_hits.append({
                "rule": dlp_hit.rule or "", "kind": "dataflow",
                "action": dlp_hit.action, "severity": dlp_hit.severity,
                "reason": dlp_hit.reason,
            })

        # 2.8) 会话级免审 + 免审白名单（管理员配置）：确定性门全部放行后自动放行。
        #      不豁免规则/合约/DLP；放行记审计。
        session_key = (session_id, tool_name, args_text)
        session_allowed = (
            self._session_allow_enabled and session_key in self._session_allows
        )
        allow_entry = self._match_allowlist(tool_name, args_text)
        if allow_entry is not None:
            reason = f"免审白名单：{allow_entry.get('reason') or allow_entry['pattern'][:80]}"
            decided_by = "allowlist"
            audit_ok = await self._audit_record({
                **actx, "rule_hit": None,
                "watcher_decision": None, "severity": "low", "confidence": None,
                "watcher_reason": None, "watcher_reasoning": None,
                "final_action": "allow", "final_reason": reason,
                "decided_by": decided_by,
            })
            if not audit_ok:
                reason = "审计存储不可用 — fail-closed 自动拒绝"
                decided_by = "audit"
            receipt = await self._deliver_decision(
                host_id, tool_call_id, "allow" if audit_ok else "deny", reason
            )
            if audit_ok:
                self._dlp.observe(session_id, tool_name, args_text, tool_call_id,
                                  cfg=eff.get("dlp", {}))
            await self._hub.broadcast({
                "type": "approval_resolved", "toolCallId": tool_call_id,
                "hostId": host_id, "decision": "allow" if audit_ok else "deny", "reason": reason,
                "auto": True, "decidedBy": decided_by,
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                "durationMs": self._elapsed_ms(actx),
                **self._version_field(host_id, tool_call_id),
            })
            return
        if session_allowed:
            # v2:会话免审不再直接放行,只作为 PreContext 参考信号交给 watcher agent。
            precontext.session_allow = True
            await self._hub.broadcast({
                "type": "session_allow_hit", "toolCallId": tool_call_id,
                "hostId": host_id,
                "sessionId": session_id,
                **self._version_field(host_id, tool_call_id),
            })

        # 3) Run LLM evaluation (throttled by the watcher's semaphore)
        wcfg = eff.get("watcher", {})
        remaining = deadline_mono - time.monotonic()
        watcher_budget = remaining - _TRANSPORT_RESERVE_SECONDS
        if watcher_budget <= 0.1:
            llm_result = {
                "decision": FAIL_SAFE_DECISION,
                "reason": "审批剩余时间不足以调用 Watcher —— 安全回退阻断",
                "reasoning": "Pointer 的自动研判截止时间优先，已保留回传裁决的时间。",
                "severity": "medium",
                "confidence": 0.0,
                "signals": ["watcher_deadline_budget"],
                "review_priority": "critical",
                "watcher_failure": "deadline_budget",
            }
        else:
            configured_timeout = wcfg.get("timeout", 15)
            try:
                configured_timeout = max(0.1, float(configured_timeout))
            except (TypeError, ValueError):
                configured_timeout = 15.0
            watcher_tools = (
                WatcherTools(
                    rules=self._rules,
                    contract_guard=self._contract_guard,
                    dlp=self._dlp,
                    history=self._history,
                    active_contracts=self._active_contracts,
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
                timeout=min(configured_timeout, watcher_budget, _WATCHER_PHASE_MAX_SECONDS),
                precontext=precontext,
                tools=watcher_tools,
            )
        if isinstance(llm_result, dict):
            llm_result["guard_ask_hits"] = precontext.guard_hit_count()
            llm_result["session_allow"] = precontext.session_allow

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
        # queue candidate. RulesStore enforces eligibility + dedup (design §6.2).
        if llm_decision == "deny" and self._rules_store is not None:
            pattern = llm_result.get("suggested_pattern")
            if isinstance(pattern, str) and pattern.strip():
                await self._rules_store.enqueue_candidate(
                    pattern, tool_name,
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

        # 4) Policy arbitration — tighten (never loosen) the watcher verdict
        #    against operator thresholds (DESIGN.md §5).
        decision = self._policy.arbitrate(llm_result, eff.get("policy"))
        if decision.adjusted:
            _log.info(f" policy adjusted {llm_decision} → {decision.action} | {decision.reason[:80]}")

        # v2 不应再出现 ask;防御性 fail-closed(兼容残留测试桩/异常配置)。
        if decision.action not in ("allow", "deny"):
            decision = Decision(
                action="deny",
                reason="Watcher/Policy 产出非法判级 —— fail-closed 自动拒绝",
                source="policy",
                severity=str(analysis["severity"]),
                confidence=float(analysis["confidence"] or 0),
                review_priority="critical",
                adjusted=True,
            )

        if decision.action in ("allow", "deny"):
            audit_rec = {
                **actx, "rule_hit": None,
                "watcher_decision": llm_decision, "severity": analysis["severity"],
                "confidence": float(analysis["confidence"] or 0), "watcher_reason": llm_reason,
                "watcher_reasoning": llm_reasoning,
                "final_action": decision.action, "final_reason": decision.reason,
                "decided_by": decision.source,
                "review_priority": decision.review_priority,
                "agent_trace": llm_result.get("watcher_agent_trace") or [],
                "precontext": precontext.to_payload(),
            }
            audit_ok = await self._audit_record(audit_rec)
            if decision.action == "allow" and not audit_ok:
                decision = Decision(
                    action="deny",
                    reason="审计存储不可用 — fail-closed 自动拒绝",
                    source="audit",
                    severity="high",
                    confidence=1.0,
                )
            receipt = await self._deliver_decision(
                host_id, tool_call_id, decision.action, decision.reason
            )
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "decision": decision.action,
                "hostId": host_id,
                "reason": decision.reason,
                "auto": True,
                "decidedBy": decision.source,
                "adjusted": decision.adjusted,
                "watcherDecision": llm_decision,
                "reviewPriority": decision.review_priority,
                "guardHits": precontext.guard_hit_count(),
                "durationMs": self._elapsed_ms(actx),
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                **self._version_field(host_id, tool_call_id),
            })
            # v2:需要复核的调用写入事后审计队列(由审计员按 SLA 消费)。
            if decision.review_priority != "none" and self._review_store is not None:
                try:
                    await self._review_store.enqueue(
                        tool_call_id=tool_call_id,
                        host_id=host_id,
                        session_id=session_id,
                        priority=decision.review_priority,
                        decision=decision.action,
                        reason=decision.reason,
                        severity=str(analysis["severity"]),
                        confidence=float(analysis["confidence"] or 0),
                        agent_trace=llm_result.get("watcher_agent_trace") or [],
                        precontext=precontext.to_payload(),
                    )
                except Exception as exc:
                    _log.warning(" review queue enqueue failed call=%s: %r",
                                 tool_call_id[:8], exc)
            # 放行后才把本次 source 折进会话污点台账(被拦的不入账,不造幻象边)。
            if decision.action == "allow":
                self._dlp.observe(
                    session_id, tool_name, args_text, tool_call_id,
                    cfg=eff.get("dlp", {}),
                )
            return

    # ── 单事件策略试运行（DESIGN §15 第 5 项）────────────────────────────────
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
            # M5: v2 中 ask 不再是终态——确定性 ask 只进 PreContext 交 watcher,
            # 只有 allow/deny 才会冻结试运行终态。
            if final is None and action != "ask":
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
            try:
                timeout = min(float(wcfg.get("timeout") or 15.0),
                              _WATCHER_PHASE_MAX_SECONDS)
            except (TypeError, ValueError):
                timeout = _WATCHER_PHASE_MAX_SECONDS
            # v2:试运行与生产路径对齐——确定性 ask 命中收集进 PreContext,
            # 并注入调查工具,让 agent 试运行结果与真实链路可比。
            trial_precontext = PreContext()
            for layer in layers:
                stage = layer.get("stage")
                detail = layer.get("detail")
                if layer.get("verdict") != "ask":
                    continue
                if stage == "rules" and isinstance(detail, dict):
                    trial_precontext.rules_ask_hits.append({
                        "rule_id": detail.get("id"), "pattern": detail.get("pattern"),
                        "action": detail.get("action"), "severity": detail.get("severity"),
                        "reason": detail.get("reason"), "source": detail.get("source"),
                        "version": detail.get("version"),
                    })
                elif stage == "contract" and isinstance(detail, dict) and detail.get("hit"):
                    hit = detail["hit"]
                    trial_precontext.contract_ask_hits.append({
                        "rule": hit.get("rule"), "kind": hit.get("kind"),
                        "action": hit.get("action"), "reason": hit.get("reason"),
                    })
                elif stage == "dataflow" and isinstance(detail, dict):
                    trial_precontext.dataflow_ask_hits.append({
                        "rule": detail.get("rule"), "kind": "dataflow",
                        "action": detail.get("action"), "severity": detail.get("severity"),
                        "reason": detail.get("reason"),
                    })
            trial_tools = (
                WatcherTools(
                    rules=self._rules,
                    contract_guard=self._contract_guard,
                    dlp=self._dlp,
                    history=self._history,
                    active_contracts=self._active_contracts,
                ).bind(
                    session_id, host_id, tool_name, params, intent, eff, tool_call_id,
                )
            )
            llm_result = await self._watcher.evaluate(
                session_id, tool_name, params, intent,
                model=(wcfg.get("model") or None),
                enabled=bool(wcfg.get("enabled", True)),
                timeout=timeout,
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
            decision = self._policy.arbitrate(llm_result, eff.get("policy"))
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
                "timeout": watcher_cfg.get("timeout"),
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

    async def resolve_pointer_timeout(self, host_id: str, tool_call_id: str,
                                      reason: str = "") -> bool:
        """Mirror Pointer's terminal timeout into backend/UI state.

        Pointer is the enforcement boundary and may time out while browser
        viewers remain connected.  Once that happens the operation can no
        longer be approved, so remove it from the pending registry and record
        the same fail-closed result without sending a redundant decision back.
        """
        if not tool_call_id:
            return False
        ask_info = await self._pending_asks.pop(tool_call_id)
        self._cancel_expiry(tool_call_id)
        if ask_info is None:
            return False
        host_id = ask_info.get("host_id", "")
        final_reason = reason or "审批超时(无人裁决)— fail-closed 自动拒绝"
        await self._state_transition(
            host_id, tool_call_id, "closed", outcome="deny",
            actor="pointer_timeout", reason=final_reason,
            delivery_status="pointer_timeout",
        )
        await self._audit_resolve_ask(
            ask_info, "deny", final_reason, "pointer_timeout"
        )
        await self._hub.broadcast({
            "type": "approval_resolved",
            "toolCallId": tool_call_id,
            "decision": "deny",
            "hostId": host_id,
            "reason": final_reason,
            "auto": True,
            "decidedBy": "pointer_timeout",
            "durationMs": self._elapsed_ms(ask_info),
            **self._version_field(host_id, tool_call_id),
        })
        return True

    # ── Operator decision arriving from a browser viewer ──
    async def resolve_operator_decision(
        self, tool_call_id: str, decision: str, operator: str = "operator",
        reason: str = "", role: str = "", allow_session: bool = False,
        operator_id: str = "",
    ) -> bool:
        pending = await self._pending_asks.get(tool_call_id)
        if pending is None:
            await self._hub.broadcast({
                "type": "approval_conflict",
                "toolCallId": tool_call_id,
                "hostId": "",
                "resolvedBy": "",
                "reason": "该调用已经被处理",
            })
            return False

        # 分组审批权限：未分配给你所在分组的审批人不能处理（管理员除外）。
        approver_ids = [str(value) for value in (pending.get("_approver_ids") or [])]
        approvers = pending.get("_approvers") or []
        assigned = (
            str(operator_id) in approver_ids if approver_ids
            else (not approvers or operator in approvers)
        )
        if role != "admin" and not assigned:
            await self._hub.broadcast({
                "type": "approval_error",
                "toolCallId": tool_call_id,
                "message": "该事件未分配给你所在主机组",
            })
            return False

        # 双人复核：高危事件首次放行只记预审，等待第二人确认。
        dual = bool(pending.get("_dual"))
        if dual and decision == "allow" and pending.get("_first_reviewer") is None:
            review_note = str(reason or "").strip()[:500]
            if self._audit is not None:
                try:
                    await self._audit.note_approval_review(
                        str(pending.get("host_id") or ""), tool_call_id,
                        str(operator_id or operator), "first", review_note,
                    )
                except Exception as exc:
                    _log.info(" first approval review audit failed: %r", exc)
                    await self._hub.broadcast({
                        "type": "approval_error",
                        "toolCallId": tool_call_id,
                        "message": "预审无法写入审计，未接受本次复核",
                    })
                    return False
            pending["_first_reviewer"] = operator
            pending["_first_reviewer_id"] = str(operator_id or operator)
            pending["_first_review_note"] = review_note
            await self._pending_asks.add(tool_call_id, pending)
            await self._hub.broadcast({
                "type": "approval_reviewed",
                "toolCallId": tool_call_id,
                "hostId": str(pending.get("host_id") or ""),
                "reviewer": operator,
                "message": f"高危事件已由 {operator} 预审，需要第二人确认",
                **self._version_field(str(pending.get("host_id") or ""), tool_call_id),
            })
            return True
        if dual and decision == "allow" and pending.get("_first_reviewer_id") == str(operator_id or operator):
            await self._hub.broadcast({
                "type": "approval_error",
                "toolCallId": tool_call_id,
                "message": "同一人不能完成二次复核",
            })
            return False

        ask_info, winner = await self._pending_asks.claim(tool_call_id, operator)
        self._cancel_expiry(tool_call_id)
        if ask_info is None:
            await self._hub.broadcast({
                "type": "approval_conflict",
                "toolCallId": tool_call_id,
                "hostId": "",
                "resolvedBy": winner,
                "reason": "该调用已经被处理",
            })
            return False

        # The browser never chooses the transport target.  Bind the decision to
        # the host captured with the original approval request.
        host_id = ask_info.get("host_id", "")
        norm = _ACTION_NORM.get(decision, "deny")
        decision = "allow" if norm == "allow" else "refuse"
        note = str(reason or "").strip()
        if note:
            ask_info["operator_note"] = note[:500]
        audit_reason = f"[{operator}] {decision}"
        if note:
            audit_reason += f" · {note[:300]}"
        first_reviewer = str(ask_info.get("_first_reviewer") or "")
        if first_reviewer and norm == "allow":
            first_note = str(ask_info.get("_first_review_note") or "")
            first_reviewer_id = str(ask_info.get("_first_reviewer_id") or first_reviewer)
            first_identity = (
                f"{first_reviewer}#{first_reviewer_id}"
                if first_reviewer_id != first_reviewer else first_reviewer
            )
            final_reviewer_id = str(operator_id or operator)
            final_identity = (
                f"{operator}#{final_reviewer_id}"
                if final_reviewer_id != operator else operator
            )
            audit_reason = f"[双人复核 {first_identity} → {final_identity}] {decision}"
            review_notes = []
            if first_note:
                review_notes.append(f"预审：{first_note[:200]}")
            if note:
                review_notes.append(f"终审：{note[:200]}")
            if review_notes:
                audit_reason += " · " + "；".join(review_notes)
            if self._audit is not None:
                try:
                    await self._audit.note_approval_review(
                        host_id, tool_call_id, str(operator_id or operator), "final", note,
                    )
                except Exception as exc:
                    _log.info(" final approval review audit failed: %r", exc)
                    audit_reason = "双人复核终审无法写入审计"
                    norm = "deny"
                    decision = "refuse"
                    operator = "audit"
        audit_ok = await self._audit_resolve_ask(
            ask_info, norm, audit_reason, operator
        )
        if norm == "allow" and not audit_ok:
            norm = "deny"
            decision = "refuse"
            operator = "audit"

        delivery_reason = ""
        if operator == "audit":
            delivery_reason = "审计存储不可用 — fail-closed 自动拒绝"
        elif ask_info and ask_info.get("llmReason"):
            delivery_reason = ask_info["llmReason"]
        receipt = await self._deliver_decision(
            host_id, tool_call_id, norm, delivery_reason, actor=operator
        )
        await self._hub.broadcast({
            "type": "approval_resolved",
            "toolCallId": tool_call_id,
            "decision": decision,
            "hostId": host_id,
            "decidedBy": operator,
            "reason": f"[{operator}] {decision}",
            "durationMs": self._elapsed_ms(ask_info),
            "deliveryAcknowledged": bool(receipt.get("acknowledged")),
            "deliveryApplied": bool(receipt.get("applied")),
            "deliveryReason": str(receipt.get("reason") or ""),
            **self._version_field(host_id, tool_call_id),
        })

        # 操作员放行 → 该调用真正发生,折进会话污点台账(与自动放行路径一致)。
        if norm == "allow":
            self._dlp.observe(ask_info.get("session_id", ""), ask_info.get("tool_name", ""),
                              ask_info.get("args", ""), tool_call_id,
                              cfg=ask_info.get("_dlp_config", {}))
            if allow_session and self._session_allow_enabled:
                self._remember_session_allow(
                    ask_info.get("session_id", ""),
                    ask_info.get("tool_name", ""),
                    ask_info.get("args", ""),
                )
        return True

    async def _deny_pending(
        self, pending: list[tuple[str, dict]], reason: str, decided_by: str,
    ) -> None:
        """Atomically deny the selected still-unclaimed events."""
        for tool_call_id, _snapshot in pending:
            ask_info, _winner = await self._pending_asks.claim(
                tool_call_id, decided_by
            )
            if ask_info is None:
                continue
            self._cancel_expiry(tool_call_id)
            host_id = str(ask_info.get("host_id") or "")
            _log.info(
                " no eligible operator, auto-denying pending ask %s",
                tool_call_id[:8],
            )
            receipt = await self._deliver_decision(
                host_id, tool_call_id, "deny", reason, actor=decided_by,
            )
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "decision": "refuse",
                "hostId": host_id,
                "decidedBy": decided_by,
                "reason": reason,
                "deliveryAcknowledged": bool(receipt.get("acknowledged")),
                "deliveryApplied": bool(receipt.get("applied")),
                "deliveryReason": str(receipt.get("reason") or ""),
                "durationMs": self._elapsed_ms(ask_info),
                **self._version_field(host_id, tool_call_id),
            })
            await self._audit_resolve_ask(ask_info, "deny", reason, decided_by)

    # ── Compatibility: explicitly deny every still-pending event ──
    async def drain_on_no_viewers(
        self, reason: str = "操作员全部断开 — 无人审核，fail-closed 自动拒绝",
        decided_by: str = "policy",
    ) -> None:
        await self._deny_pending(await self._pending_asks.items(), reason, decided_by)

    async def _audit_resolve_ask(
        self, ask_info: dict, final_action: str, final_reason: str, decided_by: str
    ) -> bool:
        """Record the eventual outcome of a call that was escalated to ask."""
        return await self._audit_record({
            "session_id": ask_info.get("session_id", ""), "host_id": ask_info.get("host_id", ""),
            "host_name": ask_info.get("host_name", ""), "agent_id": ask_info.get("agent_id", ""),
            "ts": ask_info.get("ts", ""), "tool_name": ask_info.get("tool_name", ""),
            "args": ask_info.get("args", ""), "rule_hit": None,
            "watcher_decision": ask_info.get("watcherDecision"), "severity": ask_info.get("severity"),
            "confidence": ask_info.get("confidence"), "watcher_reason": ask_info.get("watcherReason"),
            "watcher_reasoning": ask_info.get("watcherReasoning"),
            "final_action": final_action, "final_reason": final_reason, "decided_by": decided_by,
            "tool_call_id": ask_info.get("tool_call_id", ""),
            "session_source": ask_info.get("session_source"),
            "group_id": ask_info.get("group_id", ""),
            "config_version": ask_info.get("config_version", ""),
            "rule_versions": ask_info.get("rule_versions", []),
            "_t0": ask_info.get("_t0"),
        })

    async def has_pending(self) -> bool:
        return await self._pending_asks.has()
