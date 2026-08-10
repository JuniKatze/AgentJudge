"""Settings application service safety tests."""

from types import SimpleNamespace

import pytest

from setting.application import SettingsUpdateError, update_system_settings


class _Config:
    def __init__(self):
        self.persisted = False

    async def update_bundle(self, body, **_kwargs):
        self.persisted = True

    def set_notify_secrets(self, *_args):
        pass

    def set_watcher_api_key(self, _key):
        pass

    def watcher(self):
        return {"enabled": True, "apiKey": "", "concurrency": 5, "model": "m"}

    def policy(self):
        return {"maxAutoAllowSeverity": "medium", "minAllowConfidence": 0.8}

    def dlp(self):
        return {"enabled": False}

    def ops(self):
        return {"sessionAllow": True}


class _Credentials:
    async def get(self, _name):
        return ""


class _Watcher:
    def __init__(self):
        self.calls = []

    def configure(self, value):
        self.calls.append(value)
        if len(self.calls) == 1:
            raise RuntimeError("client construction failed")

    def set_concurrency(self, _value):
        pass


class _Pipeline:
    def __init__(self):
        self.dlp = None
        self.session_allow = None

    def configure_dlp(self, value):
        self.dlp = value

    def set_session_allow(self, value):
        self.session_allow = value


async def test_runtime_activation_failure_enters_visible_fail_closed_state():
    config = _Config()
    watcher = _Watcher()
    pipeline = _Pipeline()
    state = SimpleNamespace(
        config_store=config,
        credential_store=_Credentials(),
        model_providers=SimpleNamespace(),
        watcher=watcher,
        policy=SimpleNamespace(configure=lambda _value: None),
        pipeline=pipeline,
    )

    with pytest.raises(SettingsUpdateError) as raised:
        await update_system_settings(
            state, {"version": 1}, "admin", lambda: None,
        )

    assert raised.value.status_code == 503
    assert config.persisted is True
    assert watcher.calls[-1] == {"enabled": False}
    assert pipeline.dlp == {"enabled": True}
    assert pipeline.session_allow is False
