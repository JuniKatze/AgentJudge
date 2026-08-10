"""Dry-run and runtime self-check HTTP boundary."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from .contracts import TrialRequest


from .runtime_models import SelfCheckView, TrialResultView


class RuntimeBoundary:
    def __init__(self, state) -> None:
        self._state = state

    async def trial_run(self, body: TrialRequest):
        effective = None
        host_label = body.host_id or body.group_id or "global"
        if not body.host_id and body.group_id:
            registry = self._state.registry
            group_config = registry.group_config(body.group_id)
            group = registry.get_group(body.group_id) or {}
            effective = self._state.config_store.effective_for(group_config)
            effective.update({
                "group_id": body.group_id,
                "group_name": group.get("name", ""),
                "config_version": (
                    f"{self._state.config_store.version}:{group.get('version', 1)}"
                ),
                "rules_disabled": set(),
                "rules_added": self._state.rules_store.effective_rules(body.group_id),
                "shadow_rules": self._state.rules_store.shadow_rules(body.group_id),
            })

        result = await self._state.pipeline.simulate_event(
            host_label,
            body.tool_name,
            body.params or {},
            body.intent,
            eff=effective,
            include_watcher=body.include_watcher,
        )
        return JSONResponse(result)

    async def self_check(self):
        from systemcheck import run_self_check

        return JSONResponse(await run_self_check(self._state))

    def register(self, app: FastAPI, require_auth, require_admin) -> None:
        router = APIRouter(dependencies=[Depends(require_auth)])
        router.add_api_route(
            "/api/trial-run", self.trial_run, methods=["POST"], tags=["Trial"],
            dependencies=[Depends(require_admin)], response_model=TrialResultView,
        )
        router.add_api_route(
            "/api/system/self-check", self.self_check,
            methods=["GET"], tags=["System"], response_model=SelfCheckView,
        )
        app.include_router(router)
