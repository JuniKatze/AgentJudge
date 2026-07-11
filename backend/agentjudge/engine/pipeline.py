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
from ..log import get_logger

_log = get_logger(__name__)
from dataclasses import replace

from ..audit.store import AuditStore
from ..rules.store import RulesStore
from ..transport.cluster import ClusterManager
from ..transport.hub import ViewerHub
from .contract_guard import GuardHit
from .dlp import DataFlowGuard, DataflowEdge
from .honeytokens import HoneytokenRegistry
from .policy import Policy
from .prompts import FAIL_SAFE_DECISION
from .rules import RulesEngine
from .session_resolver import SessionResolver
from ..common.hidden_ascii import HiddenAsciiScanner
from .watcher import Watcher
from ..skill.contract import SkillContract, extract_contract
from .coexist import dangerous_pairs
from ..skill.model import loaded_skill_from_files
from ..skill.scanner import SkillScanner
from ..store.store_pg import active_skills

RELAY_TYPES = {"approval_request", "llm_input", "llm_output", "model_call_ended"}

# Frontend / plugin use "refuse"; the audit log normalises to allow|deny.
_ACTION_NORM = {"allow": "allow", "deny": "deny", "refuse": "deny", "block": "deny"}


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
                 session_resolver: SessionResolver | None = None):
        self._hub = hub
        self._watcher = watcher
        self._cluster = cluster
        self._rules = rules
        self._policy = policy
        self._audit = audit
        self._rules_store = rules_store
        self._scanner = HiddenAsciiScanner()
        self._dlp = dlp or DataFlowGuard()
        self._pending_asks: dict[str, dict] = {}
        self._drain_grace = 20.0
        self._drain_task: asyncio.Task | None = None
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

    def set_host_resolver(self, fn) -> None:
        self._resolve = fn

    def configure_dlp(self, cfg: dict) -> None:
        self._dlp.configure(cfg)

    def set_drain_grace(self, seconds) -> None:
        try:
            self._drain_grace = max(0.0, float(seconds))
        except (TypeError, ValueError):
            pass

    # ── AgentJudge 合约辅助 ──────────────────────────────────────────────────────

    def _active_contracts(self, session_id: str, host_id: str | None = None) -> list:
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
        known = [s["name"] for s in self._skill_store.list()]
        names = active_skills(prompt, known)
        out = []
        for n in names:
            rec = self._skill_store.get(n)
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
        except Exception as e:
            _log.info(f" skill 同步体检失败 {name!r}: {e!r}")
            return
        _log.info(f" skill_sync 已体检: {contract.skill} risk={risk} (host {host_id[:8]})")
        await self._hub.broadcast({
            "type": "skill_synced", "skill": contract.skill,
            "risk": risk, "status": "active", "hostId": host_id,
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

    # ── No-viewer fail-closed, with a grace period ──
    def note_viewer_connected(self) -> None:
        """A viewer (re)connected — cancel any pending fail-closed drain."""
        if self._drain_task and not self._drain_task.done():
            self._drain_task.cancel()
        self._drain_task = None

    def schedule_drain_on_no_viewers(self) -> None:
        """Last viewer left: drain pending asks AFTER a grace period (so briefly
        closing a tab doesn't auto-deny everything), unless a viewer returns."""
        if not self._pending_asks:
            return
        if self._drain_task and not self._drain_task.done():
            return
        self._drain_task = asyncio.ensure_future(self._delayed_drain())

    async def _delayed_drain(self) -> None:
        try:
            await asyncio.sleep(self._drain_grace)
        except asyncio.CancelledError:
            return
        if self._hub.count == 0 and self._pending_asks:
            _log.info(f" no viewers for {self._drain_grace:.0f}s — draining pending asks (fail-closed)")
            await self.drain_on_no_viewers()

    async def _audit_record(self, rec: dict) -> None:
        """Persist one decision row off the event loop; never fatal to a decision."""
        if self._audit is None:
            return
        # 门链耗时:从 approval_request 到达到本次裁决的毫秒数(确定性门路径=不含 LLM)。
        t0 = rec.get("_t0")
        if t0 is not None and rec.get("gate_latency_ms") is None:
            rec["gate_latency_ms"] = int((time.perf_counter() - t0) * 1000)
        try:
            await self._audit.record(rec)
        except Exception as e:  # auditing must not break the decision path
            _log.info(f" audit record failed: {e!r}")

    # ── Inbound message from a host's pointer plugin ──
    async def handle_message(self, host_id: str, host_name: str, raw: str) -> None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return

        mtype = data.get("type")
        # agent 连上后同步来的 skill → 静态体检入库（不属于 relay 事件）
        if mtype == "skill_sync":
            await self._ingest_skill(host_id, data)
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
                            data.get("agentId") or "", data.get("systemPrompt") or None,
                            data.get("timestamp") or "",
                        )
                    except Exception as e:
                        _log.info(f" audit note_session failed: {e!r}")
                    # trace 的 model_run 事件:标 run 边界 + 意图(供时间轴回放)
                    try:
                        await self._audit.note_model_run(sid, host_id, run_id,
                            data.get("timestamp") or "", "start", data.get("intent") or "",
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
        await self._hub.broadcast(data)

    async def _handle_approval_request(self, host_id: str, data: dict) -> None:
        t0 = time.perf_counter()   # 门链耗时起点(供 §15「检测延迟(不含 LLM)」KPI)
        raw = self._resolve(host_id)
        eff = await raw if inspect.iscoroutine(raw) else raw
        tool_call_id = data.get("toolCallId", "")
        # 地基:approval_request 通常只带 runId，用 SessionResolver 还原真实会话键，
        # 让跨步污点/合约/审计在整段对话(而非单个 run)上保持一致。
        run_id = data.get("runId") or ""
        resolution = self._resolver.resolve(
            run_id, host_id, data.get("sessionId") or data.get("session_id") or "")
        session_id = resolution.session_id
        tool_name = data.get("toolName") or ""
        args = data.get("params") or {}
        intent = data.get("intent") or None
        host_name = data.get("hostName") or ""
        agent_id = data.get("agentId") or ""
        ts = data.get("timestamp") or ""
        args_text = _args_text(args)

        # Shared audit context for whichever path resolves this call. Extra keys
        # (run_id / session_source / session_reliable / tool_call_id) are ignored by
        # AuditStore.record (it只取 _TOOL_COLS) but carried for trace/可视化用途。
        actx = {
            "session_id": session_id, "host_id": host_id, "host_name": host_name,
            "agent_id": agent_id, "ts": ts, "tool_name": tool_name, "args": args_text,
            "run_id": run_id, "tool_call_id": tool_call_id,
            "session_source": resolution.source, "session_reliable": resolution.reliable,
            "_t0": t0,
        }

        # 1) Show card immediately — viewers see the tool call without waiting.
        #    带上还原后的真实 sessionId + 关联可靠性,供前端时间轴按会话折叠泳道。
        data["sessionId"] = session_id
        data["sessionReliable"] = resolution.reliable
        await self._hub.broadcast(data)

        # 1.2) 诱捕令牌检查 — 最廉价的确定性绊线，零误报，铁证恶意
        #      在 HiddenAscii 之前运行；honeytokens=None 时完全透明
        if self._honeytokens is not None:
            ht = self._honeytokens.check(args_text + " " + (intent or ""))
            if ht is not None:
                reason = f"[诱捕令牌] 访问了诱捕诱饵(铁证恶意): {ht[:40]}"
                await self._cluster.send_decision_to_pointer(host_id, tool_call_id, "deny", reason)
                await self._hub.broadcast({
                    "type": "approval_resolved",
                    "toolCallId": tool_call_id,
                    "decision": "deny",
                    "hostId": host_id,
                    "reason": reason,
                    "auto": True,
                    "decidedBy": "honeytoken",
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
            await self._cluster.send_decision_to_pointer(host_id, tool_call_id, "deny", reason)
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "decision": "deny",
                "hostId": host_id,
                "reason": reason,
                "auto": True,
                "decidedBy": "scanner",
            })
            await self._audit_record({
                **actx, "rule_hit": None,
                "watcher_decision": None, "severity": "critical", "confidence": None,
                "watcher_reason": None, "final_action": "deny", "final_reason": reason,
                "decided_by": "scanner",
            })
            return

        # 2) RulesEngine — deterministic pre-filter. A hit denies outright,
        #    sparing an LLM call (AGENTJUDGE_DESIGN.md §4).
        hit = self._rules.check(tool_name, args, eff.get("rules_disabled"), eff.get("rules_added"))
        if hit is not None:
            reason = f"[规则拦截] {hit.reason}"
            _log.info(f" RulesEngine deny rule={hit.rule_id} {tool_call_id[:8]}")
            await self._cluster.send_decision_to_pointer(host_id, tool_call_id, "deny", reason)
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "decision": "deny",
                "hostId": host_id,
                "reason": reason,
                "auto": True,
                "decidedBy": "rules",
                "rule": {"id": hit.rule_id, "pattern": hit.pattern, "source": hit.source},
            })
            await self._audit_record({
                **actx, "rule_hit": hit.rule_id,
                "watcher_decision": None, "severity": "critical", "confidence": None,
                "watcher_reason": None, "final_action": "deny", "final_reason": reason,
                "decided_by": "rules",
            })
            return

        # 2.3) ContractGuard — AgentJudge 运行时合约检查（permission + obligation）。
        #      仅当 contract_guard/skill_store 均已注入且当前会话存在活跃合约时生效；
        #      否则完全透明，不影响现有流水线行为。
        if self._contract_guard is not None:
            contracts = self._active_contracts(session_id, host_id)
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
                        await self._cluster.send_decision_to_pointer(host_id, tool_call_id, "deny", reason)
                        await self._hub.broadcast({
                            "type": "approval_resolved",
                            "toolCallId": tool_call_id,
                            "decision": "deny",
                            "hostId": host_id,
                            "reason": reason,
                            "auto": True,
                            "decidedBy": "contract",
                        })
                        await self._audit_record({
                            **actx, "rule_hit": ghit.rule,
                            "watcher_decision": None, "severity": "high", "confidence": None,
                            "watcher_reason": None, "final_action": "deny", "final_reason": reason,
                            "decided_by": "contract",
                        })
                        return
                    else:  # "ask" → 上报给操作员
                        self._pending_asks[tool_call_id] = {
                            **actx, "llmReason": ghit.reason, "llmDecision": "ask",
                            "watcherDecision": "contract", "severity": "medium", "confidence": 0.0,
                            "watcherReason": ghit.reason, "watcherReasoning": "", "signals": [ghit.kind],
                            "askLevel": "low",  # Contract guard hits are always low priority
                        }
                        await self._hub.broadcast({
                            "type": "approval_analysis",
                            "toolCallId": tool_call_id,
                            "hostId": host_id,
                            "llm_analysis": {
                                "decision": "ask", "reason": ghit.reason, "severity": "medium",
                                "confidence": 0.0, "signals": [ghit.kind], "watcherDecision": "contract",
                            },
                        })
                        return

        # 2.5) 数据流门(方案 §4,核心创新):敏感或被外部污染的数据流向外部出口,
        #      即便动作本身看起来正常也拦/转人工——控制流门看不到跨步外泄。
        #      inspect() 用此前**已放行**调用积累的台账判定;命中即产数据流边(归因+广播+存证);
        #      observe() 折叠本次 source 改到「放行后」(见下方 allow / 操作员放行路径),
        #      被拦截的读取不污染会话,不会造幻象边。
        dlp_hit = self._dlp.inspect(session_id, tool_name, args_text, eff.get("dlp"), tool_call_id)
        if dlp_hit is not None:
            reason = f"[数据流拦截] {dlp_hit.reason}"
            if dlp_hit.edge is not None:
                edge = self._attribute_edge(dlp_hit.edge, self._active_contracts(session_id, host_id))
                await self._emit_dataflow_edge(host_id, session_id, edge,
                                               bool(actx.get("session_reliable", True)), ts)
            if dlp_hit.action == "deny":
                _log.info(f" DLP deny {tool_call_id[:8]}: {dlp_hit.reason}")
                await self._cluster.send_decision_to_pointer(host_id, tool_call_id, "deny", reason)
                await self._hub.broadcast({
                    "type": "approval_resolved", "toolCallId": tool_call_id, "decision": "deny",
                    "hostId": host_id, "reason": reason, "auto": True, "decidedBy": "dataflow",
                })
                await self._audit_record({
                    **actx, "rule_hit": dlp_hit.rule or None, "watcher_decision": None,
                    "severity": dlp_hit.severity, "confidence": None, "watcher_reason": None,
                    "watcher_reasoning": None, "final_action": "deny", "final_reason": reason,
                    "decided_by": "dataflow",
                })
                return
            # ask → escalate to the operator, sparing the (paid) watcher call.
            _log.info(f" DLP ask {tool_call_id[:8]}: {dlp_hit.reason}")
            self._pending_asks[tool_call_id] = {
                **actx, "llmReason": reason, "llmDecision": "ask", "watcherDecision": "dataflow",
                "severity": dlp_hit.severity, "confidence": 0.0, "watcherReason": reason,
                "watcherReasoning": "", "signals": ["dlp_exfil_risk"],
                "askLevel": "high" if dlp_hit.severity in ("critical", "high") else "low",
            }
            await self._hub.broadcast({
                "type": "approval_analysis", "toolCallId": tool_call_id, "hostId": host_id,
                "llm_analysis": {
                    "decision": "ask", "reason": reason, "severity": dlp_hit.severity,
                    "confidence": 0.0, "signals": ["dlp_exfil_risk"], "watcherDecision": "dataflow",
                },
            })
            return

        # 3) Run LLM evaluation (throttled by the watcher's semaphore)
        wcfg = eff.get("watcher", {})
        llm_result = await self._watcher.evaluate(
            session_id=session_id,
            tool_name=tool_name,
            args=args,
            intent=intent,
            model=(wcfg.get("model") or None),
            enabled=bool(wcfg.get("enabled", True)),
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
        # queue candidate. RulesStore enforces eligibility + dedup (design §6.2).
        if llm_decision in ("deny", "ask") and self._rules_store is not None:
            pattern = llm_result.get("suggested_pattern")
            if isinstance(pattern, str) and pattern.strip():
                await self._rules_store.enqueue_candidate(
                    pattern, tool_name,
                    llm_reason, float(analysis["confidence"] or 0),
                    llm_result.get("suggested_rule_type") or "", host_id,
                )

        # 4) Policy arbitration — tighten (never loosen) the watcher verdict
        #    against operator thresholds (AGENTJUDGE_DESIGN.md §6.1).
        decision = self._policy.arbitrate(llm_result, eff.get("policy"))
        if decision.adjusted:
            _log.info(f" policy adjusted {llm_decision} → {decision.action} | {decision.reason[:80]}")

        if decision.action in ("allow", "deny"):
            await self._cluster.send_decision_to_pointer(host_id, tool_call_id, decision.action, decision.reason)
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
            })
            await self._audit_record({
                **actx, "rule_hit": None,
                "watcher_decision": llm_decision, "severity": analysis["severity"],
                "confidence": float(analysis["confidence"] or 0), "watcher_reason": llm_reason,
                "watcher_reasoning": llm_reasoning,
                "final_action": decision.action, "final_reason": decision.reason,
                "decided_by": decision.source,
            })
            # 放行后才把本次 source 折进会话污点台账(被拦的不入账,不造幻象边)。
            if decision.action == "allow":
                self._dlp.observe(session_id, tool_name, args_text, tool_call_id)
            return

        else:
            # ask: upgrade card with LLM analysis so approval buttons appear.
            # Carry full context so the operator/drain path can audit the outcome.
            self._pending_asks[tool_call_id] = {
                **actx,
                "llmReason": decision.reason,
                "llmDecision": decision.action,
                "watcherDecision": llm_decision,
                "severity": analysis["severity"],
                "confidence": float(analysis["confidence"] or 0),
                "watcherReason": llm_reason,
                "watcherReasoning": llm_reasoning,
                "signals": analysis["signals"],
                "askLevel": decision.ask_level,
            }
            await self._hub.broadcast({
                "type": "approval_analysis",
                "toolCallId": tool_call_id,
                "hostId": host_id,
                "llm_analysis": {**analysis, "reason": decision.reason,
                                 "policyAdjusted": decision.adjusted,
                                 "watcherDecision": llm_decision,
                                 "askLevel": decision.ask_level},
            })
            return

    # ── Operator decision arriving from a browser viewer ──
    async def resolve_operator_decision(self, host_id: str, tool_call_id: str, decision: str) -> None:
        ask_info = self._pending_asks.pop(tool_call_id, None)

        payload = {
            "type": "approval_decision",
            "toolCallId": tool_call_id,
            "decision": decision,
        }
        if ask_info and ask_info.get("llmReason"):
            payload["reason"] = ask_info["llmReason"]
        await self._cluster.send_to_host(host_id, payload)

        await self._hub.broadcast({
            "type": "approval_resolved",
            "toolCallId": tool_call_id,
            "decision": decision,
            "hostId": host_id,
            "decidedBy": "operator",
        })

        if ask_info is not None:
            norm = _ACTION_NORM.get(decision, "deny")
            await self._audit_resolve_ask(ask_info, norm, f"[操作员] {decision}", "operator")
            # 操作员放行 → 该调用真正发生,折进会话污点台账(与自动放行路径一致)。
            if norm == "allow":
                self._dlp.observe(ask_info.get("session_id", ""), ask_info.get("tool_name", ""),
                                  ask_info.get("args", ""), tool_call_id)

    # ── All viewers gone: auto-deny anything still pending ──
    async def drain_on_no_viewers(self) -> None:
        if not self._pending_asks:
            return
        for tool_call_id, ask_info in list(self._pending_asks.items()):
            host_id = ask_info["host_id"]
            reason = ask_info.get("llmReason", "Operator disconnected — auto-denied")
            _log.info(f" no viewers left, auto-denying pending ask {tool_call_id[:8]}")
            await self._cluster.send_to_host(host_id, {
                "type": "approval_decision",
                "toolCallId": tool_call_id,
                "decision": "refuse",
                "reason": reason,
            })
            await self._hub.broadcast({
                "type": "approval_resolved",
                "toolCallId": tool_call_id,
                "decision": "refuse",
                "hostId": host_id,
                "decidedBy": "policy",
            })
            await self._audit_resolve_ask(ask_info, "deny",
                                          "操作员全部断开 — 自动拒绝(fail-closed)", "policy")
        self._pending_asks.clear()

    async def _audit_resolve_ask(self, ask_info: dict, final_action: str, final_reason: str, decided_by: str) -> None:
        """Record the eventual outcome of a call that was escalated to ask."""
        await self._audit_record({
            "session_id": ask_info.get("session_id", ""), "host_id": ask_info.get("host_id", ""),
            "host_name": ask_info.get("host_name", ""), "agent_id": ask_info.get("agent_id", ""),
            "ts": ask_info.get("ts", ""), "tool_name": ask_info.get("tool_name", ""),
            "args": ask_info.get("args", ""), "rule_hit": None,
            "watcher_decision": ask_info.get("watcherDecision"), "severity": ask_info.get("severity"),
            "confidence": ask_info.get("confidence"), "watcher_reason": ask_info.get("watcherReason"),
            "watcher_reasoning": ask_info.get("watcherReasoning"),
            "final_action": final_action, "final_reason": final_reason, "decided_by": decided_by,
        })

    @property
    def has_pending(self) -> bool:
        return bool(self._pending_asks)
