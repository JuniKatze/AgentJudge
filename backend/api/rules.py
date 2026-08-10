"""Governed deterministic-rule lifecycle boundary."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from engine.learning import promotion_advice
from engine.replay import REPLAY_TIME_BUDGET_S, replay_pattern
from time_budget import REPLAY_WINDOW_DAYS
from .contracts import (
    FalsePositive, ManualRule, RuleApproval, RuleException, RuleReview,
    RuleRollback, RuleShadow,
)


from .rules_models import (
    RuleApprovalResultView, RuleCandidateRow, RuleExceptionListView,
    RuleExceptionRow, RuleRow, RulesBundleView, RuleVersionListView,
)


class RulesBoundary:
    def __init__(self, state, logger) -> None:
        self._state = state
        self._log = logger

    async def get_rules(self, group_id: str = ""):
        rules = await self._state.rules_store.list_rules(group_id)
        rules["builtin"] = self._state.rules_engine.builtin_rules
        return rules

    @staticmethod
    def _actor(request: Request) -> str:
        return str(request.state.admin["username"])

    async def create_rule(self, body: ManualRule, request: Request):
        if self._state.registry.get_group(body.group_id) is None:
            raise HTTPException(status_code=400, detail="请选择有效的验证主机组")
        try:
            return await self._state.rules_store.create_manual_candidate(
                pattern=body.pattern, source_tool=body.source_tool,
                reason=body.reason, group_id=body.group_id,
                created_by=request.state.admin["username"],
                action=body.action, severity=body.severity,
            )
        except ValueError as exc:
            status = 409 if "已经存在" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc

    async def shadow_candidate(
        self, candidate_id: str, body: RuleShadow, request: Request,
    ):
        result = await self._state.rules_store.start_shadow(
            candidate_id, body.scope_id, self._actor(request),
        )
        if result is None:
            raise HTTPException(
                status_code=409,
                detail="Candidate is missing or not in candidate state",
            )
        return result

    async def _replay(self, pattern: str, tool_selector: str) -> dict:
        try:
            since = datetime.now(timezone.utc) - timedelta(days=REPLAY_WINDOW_DAYS)
            events = await asyncio.wait_for(
                self._state.audit.recent_tool_events(since, limit=2000),
                timeout=REPLAY_TIME_BUDGET_S * 2,
            )
            return await asyncio.wait_for(
                asyncio.to_thread(replay_pattern, pattern, tool_selector, events),
                timeout=REPLAY_TIME_BUDGET_S * 2,
            )
        except asyncio.TimeoutError:
            return {"status": "timeout", "note": "回放取样超时", "sampled": 0,
                    "matched": 0, "ratio": 0.0, "by_tool": {}}
        except Exception as exc:  # advisory evidence cannot corrupt rule state
            self._log.warning("rule replay failed: %s", exc)
            return {"status": "error", "note": f"回放失败：{exc}", "sampled": 0,
                    "matched": 0, "ratio": 0.0, "by_tool": {}}

    async def approve_candidate(
        self, candidate_id: str, body: RuleApproval, request: Request,
    ):
        result = await self._state.rules_store.approve(
            candidate_id, body.scope, body.scope_id,
            self._actor(request), body.mandatory,
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Candidate not found")
        if result.get("blocked"):
            raise HTTPException(status_code=409, detail=result)
        replay = await self._replay(
            result.get("pattern", ""), result.get("tool_selector", "*"),
        )
        result["replay"] = replay
        result["advice"] = promotion_advice(
            result.get("confidence"), result.get("shadow_hits"),
            result.get("false_positives"), replay=replay,
        )
        return result

    async def activate_candidate(
        self, candidate_id: str, body: RuleApproval, request: Request,
    ):
        return await self.approve_candidate(candidate_id, body, request)

    async def reject_candidate(
        self, candidate_id: str, body: RuleReview, request: Request,
    ):
        if not await self._state.rules_store.reject(candidate_id, self._actor(request)):
            raise HTTPException(status_code=404, detail="Candidate not found")

    async def mark_false_positive(
        self, rule_id: str, body: FalsePositive, request: Request,
    ):
        result = await self._state.rules_store.record_false_positive(
            rule_id, source=self._actor(request), note=body.note,
            tool_call_id=body.tool_call_id,
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Shadow rule not found")
        return result

    async def retire_rule(
        self, rule_id: str, body: RuleReview, request: Request,
    ):
        if not await self._state.rules_store.retire(rule_id, self._actor(request)):
            raise HTTPException(status_code=404, detail="Active rule not found")

    async def list_rule_exceptions(self, rule_id: str = ""):
        rows = await self._state.rules_store.list_exceptions(
            int(rule_id) if rule_id.strip().isdigit() else None,
        )
        return {"exceptions": rows}

    async def create_rule_exception(
        self, rule_id: str, body: RuleException, request: Request,
    ):
        try:
            row = await self._state.rules_store.create_exception(
                rule_id, scope_type=body.scope_type, scope_id=body.scope_id,
                reason=body.reason, expires_at=body.expires_at,
                actor=request.state.admin["username"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if row is None:
            raise HTTPException(status_code=404, detail="Active rule not found")
        return row

    async def revoke_rule_exception(self, exception_id: str, request: Request):
        ok = await self._state.rules_store.revoke_exception(
            exception_id, request.state.admin["username"],
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Exception not found")

    async def list_rule_versions(self, rule_id: str):
        return {"versions": await self._state.rules_store.rule_versions(rule_id)}

    async def rollback_rule(
        self, rule_id: str, body: RuleRollback, request: Request,
    ):
        row = await self._state.rules_store.rollback_rule(
            rule_id, body.to_version, request.state.admin["username"],
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Rule or version not found")
        return row

    def register(self, app: FastAPI, require_auth, require_admin) -> None:
        router = APIRouter(dependencies=[Depends(require_auth)])
        admin = [Depends(require_admin)]
        router.add_api_route("/api/rules", self.get_rules, methods=["GET"],
                             tags=["Rules"], response_model=RulesBundleView)
        router.add_api_route("/api/rules", self.create_rule, methods=["POST"], tags=["Rules"],
                             status_code=201, dependencies=admin, response_model=RuleCandidateRow)
        router.add_api_route("/api/rules/candidates/{candidate_id}/shadow", self.shadow_candidate,
                             methods=["POST"], tags=["Rules"], dependencies=admin,
                             response_model=RuleCandidateRow)
        router.add_api_route("/api/rules/pending/{candidate_id}/approve", self.approve_candidate,
                             methods=["POST"], tags=["Rules"], dependencies=admin,
                             response_model=RuleApprovalResultView)
        router.add_api_route("/api/rules/candidates/{candidate_id}/activate", self.activate_candidate,
                             methods=["POST"], tags=["Rules"], dependencies=admin,
                             response_model=RuleApprovalResultView)
        router.add_api_route("/api/rules/pending/{candidate_id}/reject", self.reject_candidate,
                             methods=["POST"], tags=["Rules"], status_code=204, dependencies=admin)
        router.add_api_route("/api/rules/{rule_id}/false-positive", self.mark_false_positive,
                             methods=["POST"], tags=["Rules"], dependencies=admin,
                             response_model=RuleCandidateRow)
        router.add_api_route("/api/rules/{rule_id}/retire", self.retire_rule,
                             methods=["POST"], tags=["Rules"], status_code=204, dependencies=admin)
        router.add_api_route("/api/rules/exceptions", self.list_rule_exceptions, methods=["GET"],
                             tags=["Rules"], response_model=RuleExceptionListView)
        router.add_api_route("/api/rules/{rule_id}/exceptions", self.create_rule_exception,
                             methods=["POST"], tags=["Rules"], dependencies=admin,
                             response_model=RuleExceptionRow)
        router.add_api_route("/api/rules/exceptions/{exception_id}/revoke", self.revoke_rule_exception,
                             methods=["POST"], tags=["Rules"], status_code=204, dependencies=admin)
        router.add_api_route("/api/rules/{rule_id}/versions", self.list_rule_versions, methods=["GET"],
                             tags=["Rules"], response_model=RuleVersionListView)
        router.add_api_route("/api/rules/{rule_id}/rollback", self.rollback_rule,
                             methods=["POST"], tags=["Rules"], dependencies=admin,
                             response_model=RuleRow)
        app.include_router(router)
