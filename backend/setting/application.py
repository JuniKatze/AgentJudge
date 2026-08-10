"""Application service for one atomic settings update."""

from __future__ import annotations

from log import get_logger
from setting.credentials import is_masked
from setting.model_providers import resolve_watcher_runtime
from setting.service import ConfigVersionConflict
from setting.vault import resolve_vault_secret


SMTP_PASSWORD_CREDENTIAL = "notification_smtp_password"
FEISHU_WEBHOOK_CREDENTIAL = "notification_feishu_webhook"
_log = get_logger(__name__)


class SettingsUpdateError(ValueError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def update_system_settings(state, body: dict, actor: str, refresh_models) -> None:
    """Persist config and secrets atomically, then refresh runtime consumers."""
    try:
        expected_version = int(body["version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SettingsUpdateError(428, "保存设置必须携带当前 version") from exc

    credential_updates: dict[str, str] = {}
    watcher_body = body.get("watcher") if isinstance(body.get("watcher"), dict) else {}
    provider_id = str(watcher_body.get("provider_id") or "").strip()
    if provider_id and not await state.model_providers.get(provider_id):
        raise SettingsUpdateError(400, "模型服务不存在")
    credential_name = (
        str(watcher_body.get("credential") or "watcher_api_key").strip()
        or "watcher_api_key"
    )
    incoming_key = str(watcher_body.get("apiKey") or "").strip()
    if incoming_key and not is_masked(incoming_key):
        credential_updates[credential_name] = incoming_key

    notify = body.get("notify") if isinstance(body.get("notify"), dict) else {}
    email = notify.get("email") if isinstance(notify.get("email"), dict) else {}
    feishu = notify.get("feishu") if isinstance(notify.get("feishu"), dict) else {}
    smtp_password = str(email.get("password") or "").strip()
    feishu_webhook = str(feishu.get("webhook") or "").strip()
    if smtp_password and not is_masked(smtp_password):
        credential_updates[SMTP_PASSWORD_CREDENTIAL] = smtp_password
    if feishu_webhook and not is_masked(feishu_webhook):
        credential_updates[FEISHU_WEBHOOK_CREDENTIAL] = feishu_webhook

    async def persist_credentials(conn):
        await state.credential_store.set_many_on_connection(
            conn, credential_updates, actor,
        )

    try:
        await state.config_store.update_bundle(
            body, actor=actor, expected_version=expected_version,
            transaction_hook=persist_credentials if credential_updates else None,
        )
    except ConfigVersionConflict as exc:
        raise SettingsUpdateError(
            409, "设置已被其他管理员修改，请刷新后重试",
        ) from exc

    smtp_password = await state.credential_store.get(SMTP_PASSWORD_CREDENTIAL)
    feishu_webhook = await state.credential_store.get(FEISHU_WEBHOOK_CREDENTIAL)
    state.config_store.set_notify_secrets(smtp_password, feishu_webhook)
    selected = state.config_store.watcher().get("credential") or "watcher_api_key"
    try:
        watcher_key = await state.credential_store.get(selected)
    except RuntimeError:
        watcher_key = ""
    if not watcher_key:
        watcher_key = await resolve_vault_secret(selected) or ""
    state.config_store.set_watcher_api_key(watcher_key)

    try:
        runtime = await resolve_watcher_runtime(
            state.config_store.watcher(), state.model_providers, state.credential_store,
        )
        state.watcher.configure(runtime)
        state.watcher.set_concurrency(runtime["concurrency"])
        state.policy.configure(state.config_store.policy())
        state.pipeline.configure_dlp(state.config_store.dlp())
        state.pipeline.set_session_allow(
            state.config_store.ops().get("sessionAllow", False),
        )
        await refresh_models()
    except Exception as exc:
        # Persistence has committed, so runtime activation cannot be rolled
        # back. Make the mismatch fail closed and visible instead of silently
        # continuing with a stale permissive runtime.
        _log.exception("settings persisted but runtime activation failed")
        state.watcher.configure({"enabled": False})
        state.pipeline.configure_dlp({"enabled": True})
        state.pipeline.set_session_allow(False)
        raise SettingsUpdateError(
            503,
            "设置已保存，但运行时激活失败；Watcher 已停用并进入安全阻断，请检查运行状态",
        ) from exc
