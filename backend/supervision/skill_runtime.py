"""Runtime Skill contract, deployment, coexistence and attribution services."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import replace
from typing import Awaitable, Callable

from log import get_logger
from setting.service import active_skills
from skill.coexist import dangerous_pairs
from skill.contract import SkillContract, extract_contract
from skill.model import loaded_skill_from_files
from skill.scanner import SkillScanner

from .dataflow import DataflowEdge

_log = get_logger(__name__)


class SkillSupervisionRuntime:
    """Own Skill-specific runtime state outside the decision orchestrator."""

    def __init__(
        self,
        *,
        skill_store,
        contract_guard,
        watcher,
        audit,
        session_prompts: dict[str, str],
        host_prompts: dict[str, str],
        broadcast: Callable[[dict], Awaitable[None]],
    ) -> None:
        self._store = skill_store
        self._contract_guard = contract_guard
        self._watcher = watcher
        self._audit = audit
        self._session_prompts = session_prompts
        self._host_prompts = host_prompts
        self._broadcast = broadcast
        self._scanner = SkillScanner()
        self._ingest_sem = asyncio.Semaphore(4)
        self._coexist_checked: set[str] = set()

    async def active_contracts(
        self, session_id: str, host_id: str | None = None,
    ) -> list[SkillContract]:
        if self._store is None or self._contract_guard is None:
            return []
        prompt = self._session_prompts.get(session_id, "")
        if not prompt and host_id is not None:
            prompt = self._host_prompts.get(host_id, "")
        if not prompt:
            return []
        listed = self._store.list()
        if inspect.isawaitable(listed):
            listed = await listed
        names = active_skills(prompt, [item["name"] for item in listed])
        contracts: list[SkillContract] = []
        for name in names:
            record = self._store.get(name)
            if inspect.isawaitable(record):
                record = await record
            if record and record.get("status") == "active":
                contracts.append(SkillContract.from_dict(record["contract"]))
        return contracts

    async def ingest(self, host_id: str, data: dict) -> None:
        if self._store is None:
            return
        name = data.get("skill") or ""
        files = data.get("files") or {}
        if not name or not isinstance(files, dict):
            return
        try:
            skill = loaded_skill_from_files(name, files)
            existing = await self._store.get(skill.name)
            if existing and existing.get("hash") == skill.package_hash:
                await self._store.record_deployment(host_id, skill.name, skill.package_hash)
                risk = existing.get("risk") or "low"
                contract = SkillContract.from_dict(existing["contract"])
            else:
                async with self._ingest_sem:
                    findings = self._scanner.scan(skill)
                    llm = (
                        self._watcher.complete
                        if self._watcher is not None and self._watcher.is_configured
                        else None
                    )
                    contract = await asyncio.to_thread(
                        extract_contract, skill, findings, llm,
                    )
                    risk = contract.risk
                    await self._store.upsert(contract, [
                        {
                            "rule_id": finding.rule_id,
                            "category": finding.category,
                            "severity": finding.severity,
                            "message": finding.message,
                            "evidence": finding.evidence,
                            "where": finding.where,
                            "line": finding.line,
                            "confidence": finding.confidence,
                        }
                        for finding in findings
                    ], risk)
                    await self._store.record_deployment(
                        host_id, contract.skill, contract.package_hash,
                    )
        except Exception as exc:
            _log.warning("Skill sync inspection failed for %r: %r", name, exc)
            return
        _log.info(
            "Skill synced and inspected: %s risk=%s host=%s",
            contract.skill, risk, host_id[:8],
        )
        await self._broadcast({
            "type": "skill_synced",
            "skill": contract.skill,
            "risk": risk,
            "status": "active",
            "hostId": host_id,
            "packageHash": contract.package_hash,
        })

    async def remove_deployment(self, host_id: str, data: dict) -> None:
        if self._store is None:
            return
        name = str(data.get("skill") or "").strip()
        if not name:
            return
        await self._store.mark_deployment_removed(host_id, name)
        _log.info("Skill removed: %s host=%s", name, host_id[:8])
        await self._broadcast({"type": "skill_removed", "skill": name, "hostId": host_id})

    async def warn_coexistence(
        self,
        host_id: str,
        session_id: str,
        contracts: list[SkillContract],
        host_name: str,
        timestamp: str,
    ) -> None:
        if not session_id or session_id in self._coexist_checked:
            return
        self._coexist_checked.add(session_id)
        if len(self._coexist_checked) > 2000:
            self._coexist_checked = set(list(self._coexist_checked)[-1000:])
        for pair in dangerous_pairs(contracts):
            await self._broadcast({
                "type": "coexist_warning",
                "hostId": host_id,
                "a": pair["a"],
                "b": pair["b"],
                "risk": pair["risk"],
                "reason": pair["reason"],
            })
            if self._audit is not None:
                try:
                    await self._audit.note_alert(
                        session_id, host_id, host_name, "coexist", "exfil_chain",
                        pair["reason"], timestamp,
                    )
                except Exception as exc:
                    _log.warning("Coexistence alert persistence failed: %r", exc)

    async def emit_violation(self, host_id: str, tool_call_id: str, hit) -> None:
        await self._broadcast({
            "type": "skill_violation",
            "toolCallId": tool_call_id,
            "hostId": host_id,
            "kind": hit.kind,
            "rule": hit.rule,
            "skill": hit.skill,
            "reason": hit.reason,
            "evidence": hit.evidence,
            "action": hit.action,
        })

    @staticmethod
    def attribute_edge(edge: DataflowEdge, contracts: list[SkillContract]) -> DataflowEdge:
        if not contracts:
            return edge
        if len(contracts) == 1:
            skill = contracts[0].skill
            return replace(
                edge, source_skill=skill, sink_skill=skill, cross_skill=False,
            )
        source = next(
            (item.skill for item in contracts if (item.trifecta or {}).get("reads_private")),
            "",
        )
        sink = next(
            (item.skill for item in contracts if (item.trifecta or {}).get("external_comms")),
            "",
        )
        return replace(
            edge,
            source_skill=source,
            sink_skill=sink,
            cross_skill=bool(source and sink and source != sink),
        )

    async def emit_dataflow_edge(
        self,
        host_id: str,
        session_id: str,
        edge: DataflowEdge,
        reliable: bool,
        timestamp: str,
    ) -> None:
        await self._broadcast({
            "type": "dataflow_edge",
            "hostId": host_id,
            "sessionId": session_id,
            "reliable": reliable,
            **edge.to_payload(),
        })
        if self._audit is not None:
            try:
                await self._audit.note_dataflow_edge(
                    session_id, host_id, edge.to_payload(), timestamp, reliable,
                )
            except Exception as exc:
                _log.warning("Dataflow edge persistence failed: %r", exc)
