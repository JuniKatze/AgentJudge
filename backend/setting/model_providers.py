"""模型服务（Model Provider）注册表。

每个 provider 描述一类 LLM 服务（OpenAI compatible / Anthropic）:base URL、
API 格式与拉取缓存的模型列表。API 密钥不落本表,复用 ``CredentialStore``
信封加密(凭据名 ``model_provider:{id}``)。
Watcher 配置可通过 ``provider_id`` 关联 provider,``resolve_watcher_runtime``
把 base_url/api_format/apiKey 解析进运行时配置;未关联时保持手工配置。
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from store.pg import get_pool

CREDENTIAL_PREFIX = "model_provider:"

# 本地无鉴权服务（如 Ollama）的占位密钥：SDK 客户端要求非空 api_key，
# 占位值既能让调用通过，也不代表真实密钥。
PLACEHOLDER_KEY = "local"

# 内置默认模型服务（开发阶段开箱即用）：密钥不内置，由使用者在模型服务页填写。
BUILTIN_DEFAULT = {
    "id": "builtin-deepseek",
    "name": "DeepSeek",
    "api_format": "openai",
    "base_url": "https://api.deepseek.com",
}

_API_FORMATS = ("openai", "anthropic")
_NAME_MAX = 80

_BASE_URL_RE = re.compile(r"^https?://[^\s]+$")


def credential_name(provider_id: str) -> str:
    return f"{CREDENTIAL_PREFIX}{provider_id}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_jsonb(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return []
    return value


def _validate(name: str, api_format: str, base_url: str) -> None:
    name = str(name or "").strip()
    if not name or len(name) > _NAME_MAX:
        raise ValueError("模型服务名称不能为空且不超过 80 字符")
    if api_format not in _API_FORMATS:
        raise ValueError("API 格式仅支持 openai 或 anthropic")
    base_url = str(base_url or "").strip()
    if not base_url:
        raise ValueError("API 地址不能为空")
    if not _BASE_URL_RE.match(base_url) or " " in base_url:
        raise ValueError("API 地址需为 http(s):// 开头的有效 URL")


def _validate_api_key(api_key: str) -> None:
    """API 密钥必须可 ASCII 编码。

    密钥会放进 HTTP Authorization 头,httpx 按 ascii 编码 header 值;
    含非 ASCII 字符（如 ✓、中文）会在调用时抛 UnicodeEncodeError,
    这里在保存阶段就拒绝,并提示可能是粘贴了错误的文本。
    """
    if not api_key:
        return
    try:
        api_key.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError(
            "API 密钥只能包含 ASCII 字符，请检查是否粘贴了错误的文本"
        ) from exc


class ModelProviderStore:
    """PostgreSQL-backed model provider registry (schema from migrations)."""

    def __init__(self, credential_store) -> None:
        self._credentials = credential_store

    @staticmethod
    def _row(row) -> dict:
        return {
            "id": row["id"],
            "name": row["name"],
            "api_format": row["api_format"],
            "base_url": row["base_url"],
            "models": _load_jsonb(row["models"]),
            "models_fetched_at": row["models_fetched_at"] or "",
            "enabled": bool(row["enabled"]),
            "version": int(row["version"] or 1),
            "created_at": (
                row["created_at"].isoformat()
                if hasattr(row["created_at"], "isoformat") else str(row["created_at"] or "")
            ),
            "updated_at": (
                row["updated_at"].isoformat()
                if hasattr(row["updated_at"], "isoformat") else str(row["updated_at"] or "")
            ),
        }

    async def _decorate(self, row) -> dict:
        item = self._row(row)
        meta = await self._credentials.metadata(credential_name(item["id"]))
        item["credential_configured"] = bool(meta["configured"])
        return item

    async def list(self) -> list[dict]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM model_providers ORDER BY created_at, id"
            )
        return [await self._decorate(row) for row in rows]

    async def get(self, provider_id: str) -> dict | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM model_providers WHERE id=$1", str(provider_id)
            )
        if row is None:
            return None
        return await self._decorate(row)

    async def create(
        self, *, name: str, api_format: str, base_url: str,
        api_key: str = "", actor: str = "system",
    ) -> dict:
        name = str(name or "").strip()
        api_format = str(api_format or "openai").strip().lower()
        base_url = str(base_url or "").strip()
        api_key = str(api_key or "").strip()
        _validate(name, api_format, base_url)
        _validate_api_key(api_key)

        provider_id = str(uuid.uuid4())
        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                await conn.execute(
                    "INSERT INTO model_providers (id, name, api_format, base_url) "
                    "VALUES ($1, $2, $3, $4)",
                    provider_id, name, api_format, base_url,
                )
            except Exception as exc:
                if "unique" in str(exc).lower():
                    raise ValueError("模型服务名称已存在") from exc
                raise
        try:
            if api_key:
                await self._credentials.set(
                    credential_name(provider_id), api_key, actor=actor,
                )
        except Exception:
            # 凭据写入失败时补偿删除，避免留下半成品行。
            await self.delete(provider_id, actor=actor)
            raise
        provider = await self.get(provider_id)
        assert provider is not None
        return provider

    async def update(
        self, provider_id: str, *, name: str | None = None,
        api_format: str | None = None, base_url: str | None = None,
        api_key: str | None = None, enabled: bool | None = None,
        expected_version: int | None = None,
        actor: str = "system",
    ) -> dict | None:
        from setting.credentials import is_masked

        existing = await self.get(provider_id)
        if existing is None:
            return None
        next_name = str(name) if name is not None else existing["name"]
        next_format = str(api_format) if api_format is not None else existing["api_format"]
        next_base = str(base_url) if base_url is not None else existing["base_url"]
        _validate(next_name, next_format, next_base)

        pool = await get_pool()
        async with pool.acquire() as conn:
            try:
                result = await conn.execute(
                    "UPDATE model_providers SET name=$2, api_format=$3, base_url=$4, "
                    "enabled=$5, version=version+1, updated_at=NOW() WHERE id=$1 "
                    "AND ($6::integer IS NULL OR version=$6)",
                    provider_id, next_name, next_format, next_base,
                    existing["enabled"] if enabled is None else bool(enabled),
                    expected_version,
                )
            except Exception as exc:
                if "unique" in str(exc).lower():
                    raise ValueError("模型服务名称已存在") from exc
                raise
        if expected_version is not None and result.endswith("0"):
            raise ValueError("模型服务已被其他管理员修改，请刷新后重试")
        if api_key and str(api_key).strip() and not is_masked(str(api_key)):
            _validate_api_key(str(api_key))
            await self._credentials.set(
                credential_name(provider_id), str(api_key), actor=actor,
            )
        return await self.get(provider_id)

    async def delete(self, provider_id: str, actor: str = "system") -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM model_providers WHERE id=$1", str(provider_id)
            )
        deleted = result.endswith("1")
        if deleted:
            await self._credentials.revoke(
                credential_name(provider_id), actor=actor,
            )
        return deleted

    async def set_models(
        self, provider_id: str, models: list[dict],
    ) -> dict | None:
        payload = json.dumps(models, ensure_ascii=False)
        fetched_at = _now()
        pool = await get_pool()
        async with pool.acquire() as conn:
            result = await conn.execute(
                "UPDATE model_providers SET models=$2::jsonb, models_fetched_at=$3, "
                "updated_at=NOW() WHERE id=$1",
                provider_id, payload, fetched_at,
            )
        if not result.endswith("1"):
            return None
        return await self.get(provider_id)

    async def resolve_key(self, provider_id: str) -> str:
        """返回 provider 的解密密钥；未配置返回空串（本地无鉴权服务）。"""
        return await self._credentials.get(credential_name(provider_id))

    async def ensure_default(self) -> None:
        """幂等写入内置默认模型服务（DeepSeek 预设供应商）。

        密钥不落库——预设供应商仅提供开箱即用的地址与格式，
        API 密钥由使用者在模型服务页自行填写。名称/地址随代码更新
        （UPSERT），与开发者维护的预设保持一致。
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO model_providers (id, name, api_format, base_url) "
                "VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, "
                "api_format=EXCLUDED.api_format, base_url=EXCLUDED.base_url, "
                "updated_at=NOW()",
                BUILTIN_DEFAULT["id"], BUILTIN_DEFAULT["name"],
                BUILTIN_DEFAULT["api_format"], BUILTIN_DEFAULT["base_url"],
            )


async def resolve_watcher_runtime(
    wcfg: dict, provider_store: ModelProviderStore, credential_store,
) -> dict:
    """把 watcher 配置解析为运行时可执行形态。

    配置带 provider_id 且 provider 存在且启用时，用 provider 的
    base_url/api_format/apiKey 覆盖；provider 缺失或被停用则清空
    provider_id 回到手工模式（配置中的手工 baseUrl/apiKey 原样保留）。
    apiKey 为空时使用占位密钥（本地无鉴权服务）。
    """
    out = dict(wcfg)
    provider_id = str(wcfg.get("provider_id") or "").strip()
    if not provider_id:
        return out
    provider = await provider_store.get(provider_id)
    if provider is None or not provider.get("enabled", True):
        out["provider_id"] = ""
        return out
    key = await credential_store.get(credential_name(provider_id)) or PLACEHOLDER_KEY
    out["provider_id"] = provider_id
    out["provider_name"] = provider["name"]
    out["baseUrl"] = provider["base_url"]
    out["apiFormat"] = provider["api_format"]
    out["apiKey"] = key
    return out


def build_model_client_mapping(providers: list[dict]) -> dict[str, dict]:
    """Build collision-safe provider/model references for Watcher fallbacks.

    Every model is addressable as ``provider_id::model_id``.  A legacy bare
    model id is retained only when it is globally unambiguous.
    """
    mapping: dict[str, dict] = {}
    bare: dict[str, list[dict]] = {}
    for provider in providers:
        if not provider.get("enabled", True):
            continue
        provider_id = str(provider.get("id") or "")
        for model in provider.get("models", []):
            model_id = str(model.get("id") or "").strip()
            if not provider_id or not model_id:
                continue
            info = {
                "base_url": provider.get("base_url") or "",
                "api_format": provider.get("api_format") or "openai",
                "api_key": provider.get("api_key") or "",
                "model": model_id,
                "provider_id": provider_id,
            }
            mapping[f"{provider_id}::{model_id}"] = info
            bare.setdefault(model_id, []).append(info)
    for model_id, candidates in bare.items():
        if len(candidates) == 1:
            mapping[model_id] = candidates[0]
        else:
            mapping[model_id] = {"ambiguous": True, "model": model_id}
    return mapping
