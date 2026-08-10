"""Skill inventory, scan, diff, deployment and revision boundary."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .contracts import SkillScanRequest


from .skills_models import (
    DeploymentListView, RevisionApproveView, RevisionView,
    SkillDiff, SkillListView, SkillRecord, SkillScan,
    SkillVersionListView,
)


class SkillsBoundary:
    def __init__(self, state) -> None:
        self._state = state

    async def scan(self, body: SkillScanRequest):
        root = Path(body.root)
        if not root.is_dir():
            raise HTTPException(status_code=400, detail="root must be an existing directory")
        configured_roots = [
            Path(value).expanduser().resolve()
            for value in os.environ.get("AGENTJUDGE_SKILL_SCAN_ROOTS", "").split(os.pathsep)
            if value.strip()
        ]
        resolved_root = root.resolve()
        if not configured_roots or not any(
            resolved_root == allowed or resolved_root.is_relative_to(allowed)
            for allowed in configured_roots
        ):
            raise HTTPException(
                status_code=403,
                detail=(
                    "root is outside AGENTJUDGE_SKILL_SCAN_ROOTS; "
                    "use Pointer sync or configure an allowed root"
                ),
            )

        from skill.contract import extract_contract
        from skill.model import load_skill
        from skill.scanner import SkillScanner

        skill = await asyncio.to_thread(load_skill, root)
        findings_objects = await asyncio.to_thread(SkillScanner().scan, skill)
        watcher = self._state.watcher
        llm = watcher.complete if watcher is not None and watcher.is_configured else None
        contract = await asyncio.to_thread(
            extract_contract, skill, findings_objects, llm,
        )
        findings = [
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
            for finding in findings_objects
        ]
        await self._state.skill_store.upsert(contract, findings, contract.risk)
        stored = await self._state.skill_store.get_by_hash(contract.package_hash)
        return JSONResponse(stored or {
            "contract": contract.to_dict(),
            "findings": findings,
            "risk": contract.risk,
        })

    async def list(self, host_id: str = ""):
        return JSONResponse({
            "skills": await self._state.skill_store.list(host_id=host_id),
        })

    async def scan_detail(self, scan_id: str):
        scan = await self._state.skill_store.get_scan(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="Skill scan not found")
        return JSONResponse(scan)

    async def scan_diff(self, scan_id: str, other_id: str):
        from skill.diff import diff_scans

        base = await self._state.skill_store.get_scan(scan_id)
        if base is None:
            raise HTTPException(status_code=404, detail=f"Skill scan {scan_id} not found")
        target = await self._state.skill_store.get_scan(other_id)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Skill scan {other_id} not found")
        if base["name"] != target["name"]:
            raise HTTPException(status_code=400, detail="Cannot diff scans of different skills")
        return JSONResponse(diff_scans(base, target))

    async def deployments(self, skill_name: str = "", package_hash: str = ""):
        rows = await self._state.skill_store.deployments(skill_name, package_hash)
        return JSONResponse({"deployments": rows})

    async def revisions(self, host_id: str | None = None):
        from skill.reback import compute_revisions

        edge_rows = await self._state.audit.dataflow_edges_rows(host_id)
        skill_records = await self._records()
        return JSONResponse({"revisions": compute_revisions(edge_rows, skill_records)})

    async def approve_revision(self, skill: str):
        from skill.reback import apply_revision, compute_revisions

        skill_name = unquote(skill)
        revisions = compute_revisions(
            await self._state.audit.dataflow_edges_rows(),
            await self._records(),
        )
        target = next(
            (item for item in revisions
             if item["skill"] == skill_name and item["candidate"]),
            None,
        )
        if target is None:
            raise HTTPException(status_code=404, detail="No revision candidate for this skill")
        to_band = target["candidate"]["to"]
        if not await apply_revision(self._state.skill_store, skill_name, to_band):
            raise HTTPException(status_code=404, detail="Skill not found")
        return JSONResponse({"ok": True, "skill": skill_name, "risk": to_band})

    async def reject_revision(self, skill: str):
        if await self._state.skill_store.get(unquote(skill)) is None:
            raise HTTPException(status_code=404, detail="Skill not found")

    async def versions(self, name: str):
        versions = await self._state.skill_store.scans_by_name(unquote(name))
        return JSONResponse({"versions": versions})

    async def get(self, name: str):
        record = await self._state.skill_store.get(unquote(name))
        if record is None:
            raise HTTPException(status_code=404, detail="Skill not found")
        return JSONResponse(record)

    async def _records(self) -> list[dict]:
        records: list[dict] = []
        for summary in await self._state.skill_store.list():
            record = await self._state.skill_store.get(summary["name"])
            if record:
                records.append(record)
        return records

    def register(self, app: FastAPI, require_auth, require_admin) -> None:
        router = APIRouter(dependencies=[Depends(require_auth)])
        admin = [Depends(require_admin)]
        router.add_api_route("/api/skills/scan", self.scan, methods=["POST"], tags=["Skills"],
                             dependencies=admin, response_model=SkillRecord)
        router.add_api_route("/api/skills", self.list, methods=["GET"], tags=["Skills"],
                             response_model=SkillListView)
        router.add_api_route("/api/skills/scans/{scan_id}", self.scan_detail, methods=["GET"],
                             tags=["Skills"], response_model=SkillScan)
        router.add_api_route("/api/skills/scans/{scan_id}/diff/{other_id}", self.scan_diff,
                             methods=["GET"], tags=["Skills"], response_model=SkillDiff)
        router.add_api_route("/api/skills/deployments", self.deployments, methods=["GET"],
                             tags=["Skills"], response_model=DeploymentListView)
        router.add_api_route("/api/skills/revisions", self.revisions, methods=["GET"],
                             tags=["Skills"], response_model=RevisionView)
        router.add_api_route("/api/skills/revisions/{skill}/approve", self.approve_revision,
                             methods=["POST"], tags=["Skills"], dependencies=admin,
                             response_model=RevisionApproveView)
        router.add_api_route("/api/skills/revisions/{skill}/reject", self.reject_revision,
                             methods=["POST"], tags=["Skills"], status_code=204, dependencies=admin)
        router.add_api_route("/api/skills/{name}/versions", self.versions, methods=["GET"],
                             tags=["Skills"], response_model=SkillVersionListView)
        router.add_api_route("/api/skills/{name}", self.get, methods=["GET"], tags=["Skills"],
                             response_model=SkillRecord)
        app.include_router(router)
