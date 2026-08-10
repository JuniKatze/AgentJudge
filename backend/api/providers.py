"""Typed model-provider API and runtime projection."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from setting.credentials import is_masked
from setting.model_providers import PLACEHOLDER_KEY, build_model_client_mapping
from setting.model_providers import resolve_watcher_runtime
from time_budget import WATCHER_PROBE_TIMEOUT_S


class ContractModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, str_strip_whitespace=True,
    )


class ProviderCreate(ContractModel):
    name: str = Field(min_length=1, max_length=80)
    api_format: Literal["openai", "anthropic"] = Field(
        default="openai", alias="apiFormat",
    )
    base_url: str = Field(min_length=1, max_length=2048, alias="baseUrl")
    api_key: str = Field(default="", max_length=8192, alias="apiKey")


class ProviderUpdate(ContractModel):
    version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    api_format: Literal["openai", "anthropic"] | None = Field(
        default=None, alias="apiFormat",
    )
    base_url: str | None = Field(
        default=None, min_length=1, max_length=2048, alias="baseUrl",
    )
    api_key: str | None = Field(default=None, max_length=8192, alias="apiKey")
    enabled: bool | None = None


class ModelItem(ContractModel):
    id: str
    name: str


class ProviderView(ContractModel):
    id: str
    name: str
    api_format: Literal["openai", "anthropic"]
    base_url: str
    models: list[ModelItem]
    models_fetched_at: str
    enabled: bool
    version: int
    created_at: str
    updated_at: str
    credential_configured: bool


class ProviderList(ContractModel):
    providers: list[ProviderView]


class ProviderProbe(ContractModel):
    ok: bool
    models: list[ModelItem] | None = None
    error: str | None = None
    fetched_at: str | None = None


class OkResult(ContractModel):
    ok: bool


async def refresh_model_clients(state) -> None:
    """Rebuild provider-qualified Watcher clients from database truth."""
    providers = []
    for provider in await state.model_providers.list():
        if not provider.get("enabled", True):
            continue
        api_key = await state.model_providers.resolve_key(provider["id"])
        providers.append({**provider, "api_key": api_key or PLACEHOLDER_KEY})
    state.watcher.set_model_clients(build_model_client_mapping(providers))


async def provider_model_call(state, provider: dict) -> tuple[bool, list[dict] | str]:
    """Fetch the provider model catalogue without leaking client exceptions."""
    from watcher.watcher import AnthropicClient, OpenAIClient

    fmt = provider["api_format"]
    base_url = str(provider["base_url"] or "").strip()
    api_key = await state.model_providers.resolve_key(provider["id"])
    try:
        if fmt == "anthropic":
            if AnthropicClient is None:
                return False, "anthropic 包未安装"
            client = AnthropicClient(
                api_key=api_key or PLACEHOLDER_KEY, base_url=base_url or None,
                timeout=WATCHER_PROBE_TIMEOUT_S, max_retries=0,
            )
        else:
            if OpenAIClient is None:
                return False, "openai 包未安装"
            client = OpenAIClient(
                api_key=api_key or PLACEHOLDER_KEY, base_url=base_url,
                timeout=WATCHER_PROBE_TIMEOUT_S, max_retries=0,
            )
        response = await asyncio.to_thread(lambda: client.models.list())
        models = [
            {"id": model.id, "name": getattr(model, "name", model.id)}
            for model in response.data
        ]
        models.sort(key=lambda item: item["id"])
        return True, models
    except Exception as exc:
        return False, str(exc)[:300]


async def fetch_models(state, provider_id: str) -> tuple[int, dict]:
    provider = await state.model_providers.get(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="模型服务不存在")
    ok, models = await provider_model_call(state, provider)
    if not ok:
        return 400, {"ok": False, "error": models}
    updated = await state.model_providers.set_models(provider_id, models)
    await refresh_model_clients(state)
    return 200, {
        "ok": True,
        "models": models,
        "fetched_at": (updated or {}).get("models_fetched_at", ""),
    }


async def delete_provider(state, provider_id: str, actor: str) -> None:
    deleted = await state.model_providers.delete(provider_id, actor=actor)
    if not deleted:
        raise HTTPException(status_code=404, detail="模型服务不存在")
    watcher_config = state.config_store.watcher()
    if str(watcher_config.get("provider_id") or "") == provider_id:
        await state.config_store.update_bundle(
            {"watcher": {"provider_id": ""}}, actor=actor,
        )
        runtime = await resolve_watcher_runtime(
            state.config_store.watcher(), state.model_providers,
            state.credential_store,
        )
        state.watcher.configure(runtime)
        state.watcher.set_concurrency(runtime["concurrency"])
    await refresh_model_clients(state)


def create_providers_router(
    state,
    *,
    require_auth,
    require_admin,
    logger,
) -> APIRouter:
    router = APIRouter(
        prefix="/api/model-providers",
        dependencies=[Depends(require_auth), Depends(require_admin)],
        tags=["ModelProviders"],
    )

    @router.get("", response_model=ProviderList)
    async def list_providers():
        return {"providers": await state.model_providers.list()}

    @router.post("", status_code=201, response_model=ProviderView)
    async def create_provider(body: ProviderCreate, request: Request):
        api_key = "" if is_masked(body.api_key) else body.api_key
        try:
            provider = await state.model_providers.create(
                name=body.name, api_format=body.api_format,
                base_url=body.base_url, api_key=api_key,
                actor=request.state.admin["username"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await refresh_model_clients(state)
        return provider

    @router.put("/{provider_id}", response_model=ProviderView)
    async def update_provider(
        provider_id: str, body: ProviderUpdate, request: Request,
    ):
        try:
            provider = await state.model_providers.update(
                provider_id,
                name=body.name,
                api_format=body.api_format,
                base_url=body.base_url,
                api_key=body.api_key,
                enabled=body.enabled,
                expected_version=body.version,
                actor=request.state.admin["username"],
            )
        except ValueError as exc:
            detail = str(exc)
            status = 409 if "其他管理员" in detail else 400
            raise HTTPException(status_code=status, detail=detail) from exc
        if provider is None:
            raise HTTPException(status_code=404, detail="模型服务不存在")
        await refresh_model_clients(state)
        return provider

    @router.delete("/{provider_id}", response_model=OkResult)
    async def remove_provider(provider_id: str, request: Request):
        await delete_provider(
            state, provider_id, request.state.admin["username"],
        )
        logger.info("model provider deleted: %s", provider_id)
        return {"ok": True}

    @router.post("/{provider_id}/test", response_model=ProviderProbe)
    async def test_provider(provider_id: str):
        provider = await state.model_providers.get(provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="模型服务不存在")
        ok, models = await provider_model_call(state, provider)
        if not ok:
            raise HTTPException(status_code=400, detail=str(models))
        return {"ok": True, "models": models}

    @router.post("/{provider_id}/fetch-models", response_model=ProviderProbe)
    async def fetch_provider_models(provider_id: str):
        status, payload = await fetch_models(state, provider_id)
        if status != 200:
            raise HTTPException(status_code=status, detail=payload["error"])
        return payload

    return router
