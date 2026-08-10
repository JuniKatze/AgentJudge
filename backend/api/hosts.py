"""Typed host and host-group HTTP boundary."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from transport.cluster import normalize_pointer_url


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HostCreate(ContractModel):
    name: str = Field(min_length=1, max_length=128)
    address: str = Field(min_length=1, max_length=2048)
    token: str = Field(default="", max_length=8192)
    group_id: str = Field(default="", max_length=128)


class HostUpdate(ContractModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    address: str | None = Field(default=None, min_length=1, max_length=2048)
    token: str | None = Field(default=None, max_length=8192)
    enabled: bool | None = None
    group_id: str | None = Field(default=None, max_length=128)


class HostView(ContractModel):
    id: str
    name: str
    address: str
    enabled: bool
    group_id: str = ""
    status: str | None = None


class GroupConfig(ContractModel):
    watcher: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    dlp: dict[str, Any] | None = None
    ops: dict[str, Any] | None = None


class GroupCreate(ContractModel):
    name: str = Field(min_length=1, max_length=128)


class GroupUpdate(ContractModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    config: GroupConfig | None = None


class GroupView(ContractModel):
    id: str
    name: str
    config: dict[str, Any]
    version: int


class HostConfigView(ContractModel):
    host: HostView
    group: GroupView | None
    effective: dict[str, Any]
    defaults: dict[str, Any]
    config_version: str


class HostRulesView(ContractModel):
    group_id: str
    effective: list[dict[str, Any]]
    builtin_count: int
    active_count: int


def host_token_credential(host_id: str) -> str:
    return f"agent_token:{host_id}"


def mask_host(host: dict) -> dict:
    return {key: value for key, value in host.items() if key != "token"}


def create_hosts_router(
    state,
    *,
    require_auth,
    require_admin,
    validate_watcher_limits: Callable[[dict], None],
    logger,
) -> APIRouter:
    router = APIRouter(
        prefix="/api",
        dependencies=[Depends(require_auth)],
    )

    @router.get("/hosts", tags=["Hosts"], response_model=list[HostView])
    async def get_hosts():
        return [
            {
                **mask_host(host),
                "status": state.cluster.host_status.get(host["id"], "disconnected"),
            }
            for host in state.registry.all()
        ]

    @router.post(
        "/hosts", tags=["Hosts"], status_code=201,
        dependencies=[Depends(require_admin)], response_model=HostView,
    )
    async def create_host(body: HostCreate, request: Request):
        try:
            normalize_pointer_url(body.address)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if state.registry.name_exists(body.name):
            raise HTTPException(status_code=409, detail="主机名称已存在")
        if body.group_id and state.registry.get_group(body.group_id) is None:
            raise HTTPException(status_code=400, detail="主机组不存在")
        host = await state.registry.add(
            body.name, body.address, body.token, body.group_id,
        )
        if body.token:
            try:
                await state.credential_store.set(
                    host_token_credential(host["id"]), body.token,
                    actor=request.state.admin["username"],
                )
            except Exception:
                await state.registry.delete(host["id"])
                raise
            state.registry.set_runtime_token(host["id"], body.token)
        if getattr(state, "leadership", None) is not None and state.leadership.active:
            state.cluster.start(host)
        logger.info("registered host: %s (%s) id=%s", body.name, body.address, host["id"][:8])
        return mask_host(host)

    @router.post(
        "/hosts/{host_id}/connect", tags=["Hosts"],
        dependencies=[Depends(require_admin)], response_model=HostView,
    )
    async def connect_host(host_id: str):
        host = state.registry.get(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        state.cluster.start(host)
        logger.info("connect requested: %s id=%s", host["name"], host_id[:8])
        return {**mask_host(host), "status": "connecting"}

    @router.post(
        "/hosts/{host_id}/disconnect", tags=["Hosts"],
        dependencies=[Depends(require_admin)], response_model=HostView,
    )
    async def disconnect_host(host_id: str):
        host = state.registry.get(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        state.cluster.stop(host_id)
        await state.cluster.broadcast_host_status(host_id)
        logger.info("disconnect requested: %s id=%s", host["name"], host_id[:8])
        return {**mask_host(host), "status": "disconnected"}

    @router.delete(
        "/hosts/{host_id}", tags=["Hosts"], status_code=204,
        dependencies=[Depends(require_admin)], response_class=Response,
    )
    async def delete_host(host_id: str):
        target = state.registry.get(host_id)
        if not target:
            raise HTTPException(status_code=404, detail="主机不存在")
        await state.registry.delete(host_id)
        await state.credential_store.revoke(
            host_token_credential(host_id), actor="host-delete",
        )
        state.cluster.stop(host_id)
        logger.info("removed host: %s id=%s", target["name"], host_id[:8])
        return Response(status_code=204)

    @router.get(
        "/hosts/{host_id}/config", tags=["Hosts"], response_model=HostConfigView,
    )
    async def get_host_effective_config(host_id: str):
        host = state.registry.get(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        group = state.registry.get_group(host.get("group_id") or "")
        effective = state.config_store.effective_for((group or {}).get("config") or {})
        watcher = dict(effective.get("watcher", {}))
        key = str(watcher.get("apiKey", ""))
        watcher["apiKey"] = f"********{key[-4:]}" if key else ""
        effective["watcher"] = watcher
        notify = effective.setdefault("notify", {})
        email = notify.setdefault("email", {})
        if email.get("password"):
            email["password"] = "********"
        feishu = notify.setdefault("feishu", {})
        if feishu.get("webhook"):
            feishu["webhook"] = "********"
        return {
            "host": mask_host(host),
            "group": group,
            "effective": effective,
            "defaults": await state.config_store.masked(),
            "config_version": f"{state.config_store.version}:{(group or {}).get('version', 1)}",
        }

    @router.get(
        "/hosts/{host_id}/rules", tags=["Hosts"], response_model=HostRulesView,
    )
    async def get_host_rules(host_id: str):
        host = state.registry.get(host_id)
        if not host:
            raise HTTPException(status_code=404, detail="主机不存在")
        group_id = host.get("group_id") or ""
        active = state.rules_store.effective_rules(group_id)
        return {
            "group_id": group_id,
            "effective": active,
            "builtin_count": state.rules_engine.count,
            "active_count": len(active),
        }

    @router.put(
        "/hosts/{host_id}", tags=["Hosts"],
        dependencies=[Depends(require_admin)], response_model=HostView,
    )
    async def update_host(host_id: str, body: HostUpdate, request: Request):
        patch = body.model_dump(exclude_none=True)
        if "address" in patch:
            try:
                normalize_pointer_url(patch["address"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if state.registry.get(host_id) is None:
            raise HTTPException(status_code=404, detail="主机不存在")
        if "group_id" in patch:
            target_group = str(patch["group_id"] or "default")
            if state.registry.get_group(target_group) is None:
                raise HTTPException(status_code=400, detail="主机组不存在")
        if "token" in patch:
            incoming_token = str(patch["token"] or "")
            if incoming_token:
                await state.credential_store.set(
                    host_token_credential(host_id), incoming_token,
                    actor=request.state.admin["username"],
                )
            else:
                await state.credential_store.revoke(
                    host_token_credential(host_id),
                    actor=request.state.admin["username"],
                )
            state.registry.set_runtime_token(host_id, incoming_token)
        try:
            host = await state.registry.update(host_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if host is None:
            raise HTTPException(status_code=404, detail="主机不存在")
        if getattr(state, "leadership", None) is not None and state.leadership.active:
            if host.get("enabled", True):
                state.cluster.start(host)
            else:
                state.cluster.stop(host_id)
        return mask_host(host)

    @router.get("/groups", tags=["Groups"], response_model=list[GroupView])
    async def list_groups():
        return state.registry.groups()

    @router.post(
        "/groups", tags=["Groups"], status_code=201,
        dependencies=[Depends(require_admin)], response_model=GroupView,
    )
    async def create_group(body: GroupCreate):
        try:
            return await state.registry.add_group(body.name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/groups/{group_id}", tags=["Groups"], response_model=GroupView)
    async def get_group(group_id: str):
        group = state.registry.get_group(group_id)
        if group is None:
            raise HTTPException(status_code=404, detail="主机组不存在")
        return group

    @router.put(
        "/groups/{group_id}", tags=["Groups"],
        dependencies=[Depends(require_admin)], response_model=GroupView,
    )
    async def update_group(group_id: str, body: GroupUpdate):
        patch = body.model_dump(exclude_none=True)
        if "config" in patch:
            patch["config"] = body.config.model_dump(exclude_none=True) if body.config else {}
        try:
            group = await state.registry.update_group(group_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if group is None:
            raise HTTPException(status_code=404, detail="主机组不存在")
        return group

    @router.delete(
        "/groups/{group_id}", tags=["Groups"], status_code=204,
        dependencies=[Depends(require_admin)], response_class=Response,
    )
    async def delete_group(group_id: str):
        try:
            group = await state.registry.remove_group(group_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if group is None:
            raise HTTPException(status_code=404, detail="主机组不存在")
        return Response(status_code=204)

    @router.put(
        "/groups/{group_id}/config", tags=["Groups"], status_code=204,
        dependencies=[Depends(require_admin)], response_class=Response,
    )
    async def put_group_config(group_id: str, body: GroupConfig):
        payload = body.model_dump(exclude_none=True)
        if isinstance(payload.get("watcher"), dict):
            validate_watcher_limits(payload["watcher"])
        group = await state.registry.update_group(group_id, {"config": payload})
        if group is None:
            raise HTTPException(status_code=404, detail="主机组不存在")
        return Response(status_code=204)

    return router
