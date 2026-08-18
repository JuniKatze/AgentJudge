"""Typed system-settings HTTP boundary.

This module owns validation and HTTP projection.  Persistence and runtime
activation stay in ``setting.application`` so API code cannot invent a second
configuration model.
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from setting.application import SettingsUpdateError, update_system_settings
from setting.credentials import is_masked
from setting.model_providers import (
    credential_name as provider_credential_name,
)
from setting.model_providers import resolve_watcher_runtime
from time_budget import WATCHER_LIMITS, WATCHER_PROBE_TIMEOUT_S


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProviderSummary(ContractModel):
    id: str
    name: str
    configured: bool


class WatcherPatch(ContractModel):
    enabled: bool | None = None
    baseUrl: str | None = Field(default=None, max_length=2048)
    apiKey: str | None = Field(default=None, max_length=8192)
    apiFormat: Literal["openai", "anthropic"] | None = None
    model: str | None = Field(default=None, max_length=256)
    concurrency: int | None = None
    fallback_models: list[str] | None = Field(default=None, max_length=5)
    provider_id: str | None = Field(default=None, max_length=128)
    credential: str | None = Field(default=None, max_length=256)


class WatcherView(ContractModel):
    enabled: bool
    baseUrl: str
    apiKey: str
    apiFormat: Literal["openai", "anthropic"]
    model: str
    concurrency: int
    fallback_models: list[str] = Field(default_factory=list)
    provider_id: str = ""
    credential: str = "watcher_api_key"
    provider: ProviderSummary | None = None


class PolicyPatch(ContractModel):
    maxAutoAllowSeverity: Literal["low", "medium", "high", "critical"] | None = None
    minAllowConfidence: float | None = Field(default=None, ge=0, le=1)


class PolicyView(ContractModel):
    maxAutoAllowSeverity: Literal["low", "medium", "high", "critical"]
    minAllowConfidence: float


class DlpPatch(ContractModel):
    enabled: bool | None = None
    trustedHosts: list[str] | None = Field(default=None, max_length=500)


class DlpView(ContractModel):
    enabled: bool
    trustedHosts: list[str]


class OpsPatch(ContractModel):
    sessionAllow: bool | None = None


class OpsView(ContractModel):
    sessionAllow: bool = False


class EmailPatch(ContractModel):
    enabled: bool | None = None
    smtpHost: str | None = Field(default=None, max_length=512)
    smtpPort: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=512)
    password: str | None = Field(default=None, max_length=8192)
    useTls: bool | None = None
    from_: str | None = Field(default=None, alias="from", max_length=512)
    to: list[str] | None = Field(default=None, max_length=20)


class EmailView(ContractModel):
    enabled: bool
    smtpHost: str
    smtpPort: int
    username: str
    password: str
    useTls: bool
    from_: str = Field(alias="from")
    to: list[str]


class FeishuPatch(ContractModel):
    enabled: bool | None = None
    webhook: str | None = Field(default=None, max_length=4096)


class FeishuView(ContractModel):
    enabled: bool
    webhook: str


class ReviewAlertsPatch(ContractModel):
    enabled: bool | None = None
    immediatePriorities: list[Literal["critical", "urgent", "routine"]] | None = Field(
        default=None, max_length=3,
    )
    digestIntervalSeconds: int | None = Field(default=None, ge=30, le=86400)
    maxDigestItems: int | None = Field(default=None, ge=1, le=100)


class ReviewAlertsView(ContractModel):
    enabled: bool
    immediatePriorities: list[Literal["critical", "urgent", "routine"]]
    digestIntervalSeconds: int
    maxDigestItems: int


class NotifyPatch(ContractModel):
    enabled: bool | None = None
    publicBaseUrl: str | None = Field(default=None, max_length=2048)
    email: EmailPatch | None = None
    feishu: FeishuPatch | None = None
    reviewAlerts: ReviewAlertsPatch | None = None


class NotifyView(ContractModel):
    enabled: bool
    publicBaseUrl: str
    email: EmailView
    feishu: FeishuView
    reviewAlerts: ReviewAlertsView


class MaskingPatch(ContractModel):
    enabled: bool | None = None
    broadcast: bool | None = None
    logs: bool | None = None
    export: bool | None = None


class MaskingView(ContractModel):
    enabled: bool
    broadcast: bool
    logs: bool
    export: bool


class SettingsUpdate(ContractModel):
    version: int | None = Field(default=None, ge=1)
    watcher: WatcherPatch | None = None
    policy: PolicyPatch | None = None
    dlp: DlpPatch | None = None
    ops: OpsPatch | None = None
    notify: NotifyPatch | None = None
    masking: MaskingPatch | None = None


class CredentialView(ContractModel):
    configured: bool
    status: Literal["active", "revoked", "missing"]
    lastFour: str
    version: int
    updatedAt: str
    name: str | None = None


class CredentialList(ContractModel):
    credentials: list[CredentialView]


class LimitView(ContractModel):
    min: int
    max: int
    default: int


class SettingsView(ContractModel):
    watcher: WatcherView
    watcherLimits: dict[str, LimitView]
    policy: PolicyView
    dlp: DlpView
    ops: OpsView
    notify: NotifyView
    masking: MaskingView
    watcherCredential: CredentialView
    version: int


class WatcherRequest(ContractModel):
    watcher: WatcherPatch


class ModelItem(ContractModel):
    id: str
    name: str


class ProbeResult(ContractModel):
    ok: bool
    models: list[ModelItem] | None = None


def validate_watcher_limits(watcher: dict) -> None:
    if "concurrency" not in watcher or watcher["concurrency"] is None:
        return
    limits = WATCHER_LIMITS["concurrency"]
    value = watcher["concurrency"]
    if not limits["min"] <= value <= limits["max"]:
        raise HTTPException(
            status_code=422,
            detail=f"watcher.concurrency 必须在 {limits['min']}–{limits['max']} 之间",
        )


async def settings_snapshot(state) -> dict:
    config = await state.config_store.masked()
    watcher = dict(config.get("watcher", {}))
    provider_id = str(watcher.get("provider_id") or "")
    provider_configured = False
    if provider_id:
        provider = await state.model_providers.get(provider_id)
        provider_configured = bool(
            provider and provider.get("enabled", True)
            and provider["credential_configured"]
        )
        watcher["provider"] = (
            {
                "id": provider_id,
                "name": provider["name"],
                "configured": provider["credential_configured"],
            }
            if provider
            else {"id": provider_id, "name": "", "configured": False}
        )
    # Watcher 运行时密钥的两种来源：关联的模型服务（provider 密钥）或
    # watcher.credential 指定的系统凭据。provider 模式下密钥已配即为
    # 可调用，不应再要求独立的系统凭据。
    if provider_configured:
        credential = await state.credential_store.metadata(
            provider_credential_name(provider_id)
        )
    else:
        credential = await state.credential_store.metadata(
            state.config_store.watcher().get("credential") or "watcher_api_key"
        )
    return {
        "watcher": watcher,
        "watcherLimits": WATCHER_LIMITS,
        "policy": config.get("policy", {}),
        "dlp": config.get("dlp", {}),
        "ops": config.get("ops", {}),
        "notify": config.get("notify", {}),
        "masking": config.get("masking", {}),
        "watcherCredential": credential,
        "version": state.config_store.version,
    }


async def apply_settings(state, update: SettingsUpdate, actor: str, refresh_models) -> None:
    body = update.model_dump(by_alias=True, exclude_none=True)
    if update.version is None:
        raise HTTPException(status_code=428, detail="保存设置必须携带当前 version")
    validate_watcher_limits(body.get("watcher", {}))
    try:
        await update_system_settings(state, body, actor, refresh_models)
    except SettingsUpdateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


async def _resolved_watcher(state, patch: WatcherPatch) -> dict:
    watcher = patch.model_dump(by_alias=True, exclude_none=True)
    if str(watcher.get("provider_id") or ""):
        watcher = await resolve_watcher_runtime(
            watcher, state.model_providers, state.credential_store,
        )
    key = str(watcher.get("apiKey") or "")
    if not key or is_masked(key):
        name = state.config_store.watcher().get("credential") or "watcher_api_key"
        try:
            key = await state.credential_store.get(name)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    watcher["apiKey"] = key
    if not key:
        raise HTTPException(status_code=400, detail="API key is required")
    return watcher


def create_settings_router(
    state,
    *,
    require_auth,
    require_admin,
    refresh_models: Callable[[], Awaitable[None]],
    logger,
) -> APIRouter:
    router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

    @router.get(
        "/config", tags=["Config"], response_model=SettingsView,
        dependencies=[Depends(require_admin)],
    )
    async def get_config():
        return await settings_snapshot(state)

    @router.put(
        "/config", tags=["Config"], status_code=204,
        dependencies=[Depends(require_admin)],
    )
    async def put_config(body: SettingsUpdate, request: Request):
        await apply_settings(
            state, body, request.state.admin["username"], refresh_models,
        )
        logger.info("configuration updated and runtime consumers refreshed")

    @router.post(
        "/config/test", tags=["Config"], response_model=ProbeResult,
        dependencies=[Depends(require_admin)],
    )
    async def test_connection(body: WatcherRequest):
        from watcher.watcher import AnthropicClient, OpenAIClient

        watcher = await _resolved_watcher(state, body.watcher)
        base_url = str(watcher.get("baseUrl") or "")
        model = str(watcher.get("model") or "deepseek-chat")
        try:
            if watcher.get("apiFormat", "openai") == "anthropic":
                if AnthropicClient is None:
                    raise HTTPException(status_code=503, detail="anthropic package not installed")
                client = AnthropicClient(
                    api_key=watcher["apiKey"], base_url=base_url or None,
                    timeout=WATCHER_PROBE_TIMEOUT_S, max_retries=0,
                )
                await asyncio.to_thread(lambda: client.messages.create(
                    model=model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                ))
            else:
                if OpenAIClient is None:
                    raise HTTPException(status_code=503, detail="openai package not installed")
                client = OpenAIClient(
                    api_key=watcher["apiKey"], base_url=base_url,
                    timeout=WATCHER_PROBE_TIMEOUT_S, max_retries=0,
                )
                await asyncio.to_thread(lambda: client.chat.completions.create(
                    model=model, max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                ))
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)[:300]) from exc
        return {"ok": True}

    @router.post(
        "/config/models", tags=["Config"], response_model=ProbeResult,
        dependencies=[Depends(require_admin)],
    )
    async def list_models(body: WatcherRequest):
        from watcher.watcher import OpenAIClient

        watcher = await _resolved_watcher(state, body.watcher)
        if watcher.get("apiFormat", "openai") == "anthropic":
            return {"ok": True, "models": [
                {"id": "claude-sonnet-4-20250514", "name": "Claude Sonnet 4"},
                {"id": "claude-opus-4-20250514", "name": "Claude Opus 4"},
                {"id": "claude-haiku-3.5", "name": "Claude Haiku 3.5"},
            ]}
        if OpenAIClient is None:
            raise HTTPException(status_code=503, detail="openai package not installed")
        try:
            client = OpenAIClient(
                api_key=watcher["apiKey"], base_url=str(watcher.get("baseUrl") or ""),
                timeout=WATCHER_PROBE_TIMEOUT_S, max_retries=0,
            )
            response = await asyncio.to_thread(lambda: client.models.list())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)[:300]) from exc
        models = [{"id": model.id, "name": getattr(model, "name", model.id)} for model in response.data]
        models.sort(key=lambda item: item["id"])
        return {"ok": True, "models": models}

    @router.delete(
        "/config/watcher-credential", tags=["Config"], response_model=CredentialView,
        dependencies=[Depends(require_admin)],
    )
    async def revoke_watcher_credential(request: Request):
        actor = request.state.admin["username"]
        metadata = await state.credential_store.revoke("watcher_api_key", actor=actor)
        state.config_store.set_watcher_api_key("")
        state.watcher.configure(state.config_store.watcher())
        logger.info("Watcher credential revoked by %s", actor)
        return metadata

    @router.get(
        "/credentials", tags=["Config"], response_model=CredentialList,
        dependencies=[Depends(require_admin)],
    )
    async def list_credentials():
        return {"credentials": await state.credential_store.list_metadata()}

    @router.delete(
        "/credentials/{name}", tags=["Config"], response_model=CredentialView,
        dependencies=[Depends(require_admin)],
    )
    async def revoke_credential(name: str, request: Request):
        metadata = await state.credential_store.revoke(
            name, actor=request.state.admin["username"],
        )
        selected = state.config_store.watcher().get("credential") or "watcher_api_key"
        if name == selected:
            try:
                key = await state.credential_store.get(name)
            except RuntimeError:
                key = ""
            state.config_store.set_watcher_api_key(key)
            state.watcher.configure(state.config_store.watcher())
        return metadata

    return router
