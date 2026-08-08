"""通知适配器与审计导出测试。"""

import json

import server
from adapters.notify import (
    build_approval_message,
    build_review_message,
    normalize_notify_config,
    send_approval_notification,
)
from audit.export import build_export_payload, render_audit_html


def test_notify_config_normalization_defaults():
    cfg = normalize_notify_config({})
    assert cfg["enabled"] is False
    assert cfg["email"]["smtpPort"] == 465
    assert cfg["feishu"]["webhook"] == ""
    assert cfg["reviewAlerts"]["immediatePriorities"] == ["critical"]


def test_build_review_message_uses_login_only_link():
    cfg = {"enabled": True, "publicBaseUrl": "https://aj.example.com"}
    msg = build_review_message(cfg, [{
        "tool_call_id": "call-1",
        "host_id": "host-a",
        "host_name": "host-a",
        "tool_name": "bash",
        "args": '{"command":"cat /etc/shadow"}',
        "priority": "critical",
        "decision": "deny",
        "reason": "敏感文件",
        "due_at": "2026-08-08T00:00:00+00:00",
    }])
    assert msg["review_url"] == "https://aj.example.com/supervision/approvals?review=call-1"
    assert "allow_url" not in msg and "deny_url" not in msg
    assert "查看复核" not in msg["text"]  # 邮件正文只放链接文本，不放审批按钮


def test_build_approval_message_masks_args():
    message = build_approval_message(
        {"host_name": "h1", "tool_name": "bash",
         "args": 'curl -H "Authorization: Bearer sk-abc123456789" http://x',
         "tool_call_id": "call-1", "severity": "high",
         "llmReason": "危险操作"},
        "http://x/allow", "http://x/deny",
    )
    assert "sk-abc123456789" not in message["text"]
    assert "sk-" not in message["text"]
    assert "call-1" in message["text"]
    assert message["allow_url"] == "http://x/allow"
    assert "AgentJudge" in message["subject"]


async def test_send_disabled_is_noop():
    result = await send_approval_notification(
        {"enabled": False, "email": {"enabled": True}},
        {"subject": "s", "text": "t", "allow_url": "a", "deny_url": "d"},
    )
    assert result == {"email": False, "feishu": False, "errors": []}


async def test_send_email_with_incomplete_config_records_error():
    cfg = normalize_notify_config({
        "enabled": True,
        "email": {"enabled": True, "smtpHost": "", "from": "", "to": []},
    })
    result = await send_approval_notification(
        cfg,
        {"subject": "s", "text": "t", "allow_url": "a", "deny_url": "d"},
    )
    assert result["email"] is False
    assert any("邮件配置不完整" in error for error in result["errors"])


async def test_email_tls_branches_verify_certificates(monkeypatch):
    """隐式 TLS(465) 与 STARTTLS 两个分支都必须校验证书。"""
    import smtplib
    import ssl

    captured: dict = {}

    class _FakeSMTP_SSL:
        def __init__(self, host, port, timeout=10, context=None):
            captured["ssl_context"] = context
            self._in = False

        def __enter__(self):
            self._in = True
            return self

        def __exit__(self, *exc):
            self._in = False
            return False

        def login(self, u, p):
            pass

        def sendmail(self, f, t, m):
            pass

    class _FakeSMTP:
        def __init__(self, host, port, timeout=10):
            self._in = False

        def __enter__(self):
            self._in = True
            return self

        def __exit__(self, *exc):
            self._in = False
            return False

        def starttls(self, context=None):
            captured["starttls_context"] = context

        def login(self, u, p):
            pass

        def sendmail(self, f, t, m):
            pass

    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTP_SSL)
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)

    from adapters.notify import _send_email

    cfg = normalize_notify_config({
        "enabled": True,
        "email": {
            "enabled": True, "smtpHost": "smtp.example.com", "smtpPort": 465,
            "username": "u", "password": "p", "from": "a@b.c", "to": ["x@y.z"],
        },
    })
    message = {"subject": "s", "text": "t", "allow_url": "a", "deny_url": "d"}

    # 隐式 TLS 分支:必须带校验证书的 SSLContext。
    await _send_email(cfg, message)
    ctx = captured.get("ssl_context")
    assert ctx is not None
    assert ctx.verify_mode != ssl.CERT_NONE
    assert ctx.check_hostname is True

    # STARTTLS 分支:同样必须校验证书。
    captured.clear()
    cfg["email"]["useTls"] = False
    await _send_email(cfg, message)
    ctx2 = captured.get("starttls_context")
    assert ctx2 is not None
    assert ctx2.verify_mode != ssl.CERT_NONE
    assert ctx2.check_hostname is True


def test_export_html_and_json():
    payload = build_export_payload(
        [{"session": {"session_id": "s1", "host_name": "h1"}, "trace": {"calls": []}}],
        {"ok": True, "total": 1, "verified": 1},
        "24h",
    )
    html = render_audit_html(payload)
    assert "<!DOCTYPE html>" in html
    assert "s1" in html
    assert "审计完整性" in html


# ── 端点 ──

def _install_state(**attrs):
    old = {}
    for name in attrs:
        old[name] = getattr(server._state, name, None)
        setattr(server._state, name, attrs[name])
    return old


def _restore_state(old):
    for name, value in old.items():
        if value is None:
            if hasattr(server._state, name):
                delattr(server._state, name)
        else:
            setattr(server._state, name, value)


class _FakeAudit:
    async def sessions(self, limit=100, host_id=None):
        return [{"session_id": "s1", "host_name": "h1"}]

    async def sessions_since(self, since, limit=100, host_id=None):
        return await self.sessions(limit, host_id)

    async def trace(self, session_id):
        return {"calls": [{"tool_call_id": "c1"}]}

    async def verify_integrity(self):
        return {"ok": True, "total": 1, "verified": 1}


async def test_audit_export_endpoint():
    old = _install_state(audit=_FakeAudit())
    try:
        response = await server.audit_export(range="24h", format="json")
        payload = json.loads(response.body)
        assert payload["session_count"] == 1
        assert payload["sessions"][0]["session"]["session_id"] == "s1"
        html_response = await server.audit_export(range="24h", format="html")
        assert b"<!DOCTYPE html>" in html_response.body
    finally:
        _restore_state(old)
