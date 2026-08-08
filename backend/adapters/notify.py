"""通知适配器：邮件 + 飞书 Webhook。

只做"发通知"，不持有业务模型；消息内容来自 pipeline 的待审批/待复核上下文。
复核提醒只携带“查看复核”链接，不再携带一次性签名审批链接。
所有发送失败都只记录，绝不阻断审批。
"""

from __future__ import annotations

import asyncio
import ssl
import smtplib
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any
from urllib.parse import quote

from watcher.diagnostics import mask_secrets
from time_budget import NOTIFY_FEISHU_TIMEOUT_S, NOTIFY_SMTP_TIMEOUT_S


def normalize_notify_config(cfg: dict | None) -> dict:
    cfg = dict(cfg or {})
    email = dict(cfg.get("email") or {})
    feishu = dict(cfg.get("feishu") or {})
    review_alerts = dict(cfg.get("reviewAlerts") or {})
    email.setdefault("enabled", False)
    email.setdefault("smtpHost", "")
    email.setdefault("smtpPort", 465)
    email.setdefault("username", "")
    email.setdefault("password", "")
    email.setdefault("useTls", True)
    email.setdefault("from", "")
    email.setdefault("to", [])
    feishu.setdefault("enabled", False)
    feishu.setdefault("webhook", "")
    review_alerts.setdefault("enabled", False)
    review_alerts.setdefault("immediatePriorities", ["critical"])
    review_alerts.setdefault("digestIntervalSeconds", 300)
    review_alerts.setdefault("maxDigestItems", 20)
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "publicBaseUrl": str(cfg.get("publicBaseUrl", "")).strip(),
        "email": email,
        "feishu": feishu,
        "reviewAlerts": review_alerts,
    }


def build_approval_message(item: dict, allow_url: str, deny_url: str) -> dict:
    host = item.get("host_name") or item.get("host_id") or "未知主机"
    tool = item.get("tool_name") or "?"
    args = mask_secrets(item.get("args") or item.get("args_text") or "", 300)
    call_id = item.get("tool_call_id") or ""
    severity = item.get("severity") or "medium"
    reason = mask_secrets(item.get("llmReason") or item.get("reason") or "", 200)

    lines = [
        f"主机：{host}",
        f"工具：{tool}",
        f"参数：{args or '（空）'}",
        f"严重度：{severity}",
        f"事件：{call_id}",
    ]
    if reason:
        lines.append(f"理由：{reason}")
    text = "\n".join(lines)
    subject = f"[AgentJudge] 待审批事件 · {host} · {tool}"

    return {
        "subject": subject,
        "text": text,
        "allow_url": allow_url,
        "deny_url": deny_url,
    }


async def _send_email(cfg: dict, message: dict) -> None:
    email = cfg.get("email") or {}
    host = str(email.get("smtpHost") or "").strip()
    port = int(email.get("smtpPort") or 465)
    username = str(email.get("username") or "").strip()
    password = str(email.get("password") or "")
    from_addr = str(email.get("from") or username or "").strip()
    recipients = [str(addr).strip() for addr in (email.get("to") or []) if str(addr).strip()]
    if not (host and from_addr and recipients):
        raise RuntimeError("邮件配置不完整（smtpHost/from/to）")

    mail = MIMEText(message["text"], "plain", "utf-8")
    mail["Subject"] = Header(message["subject"], "utf-8")
    mail["From"] = formataddr(("AgentJudge", from_addr))
    mail["To"] = ", ".join(recipients)

    def _send() -> None:
        use_tls = bool(email.get("useTls", True))
        if use_tls:
            # 隐式 TLS 同样必须校验证书,否则 MITM 冒充 465 端口 SMTP
            # 服务器即可截获邮件中的一次性签名审批令牌。
            with smtplib.SMTP_SSL(
                host, port, timeout=NOTIFY_SMTP_TIMEOUT_S,
                context=ssl.create_default_context(),
            ) as smtp:
                if username:
                    smtp.login(username, password)
                smtp.sendmail(from_addr, recipients, mail.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=NOTIFY_SMTP_TIMEOUT_S) as smtp:
                # STARTTLS 必须校验证书,否则 MITM 可截获签名审批令牌。
                smtp.starttls(context=ssl.create_default_context())
                if username:
                    smtp.login(username, password)
                smtp.sendmail(from_addr, recipients, mail.as_string())

    await asyncio.to_thread(_send)


async def _send_feishu(cfg: dict, message: dict) -> None:
    webhook = str((cfg.get("feishu") or {}).get("webhook") or "").strip()
    if not webhook:
        raise RuntimeError("飞书 webhook 未配置")
    actions = []
    if message.get("review_url"):
        actions.append({
            "tag": "button", "text": {"tag": "plain_text", "content": "查看复核"},
            "type": "primary", "url": message["review_url"],
        })
    elif message.get("allow_url") and message.get("deny_url"):
        actions.extend([
            {"tag": "button", "text": {"tag": "plain_text", "content": "允许"},
             "type": "primary", "url": message["allow_url"]},
            {"tag": "button", "text": {"tag": "plain_text", "content": "拒绝"},
             "type": "danger", "url": message["deny_url"]},
        ])
    elements = [
        {"tag": "div", "text": {"tag": "lark_md", "content": message["text"]}},
    ]
    if actions:
        elements.append({"tag": "action", "actions": actions})
    card = {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": "orange",
                "title": {"tag": "plain_text", "content": message["subject"]},
            },
            "elements": elements,
        },
    }
    import httpx
    async with httpx.AsyncClient(timeout=NOTIFY_FEISHU_TIMEOUT_S) as client:
        response = await client.post(webhook, json=card)
        response.raise_for_status()


async def send_approval_notification(cfg: dict, message: dict) -> dict:
    """按配置发送通知；返回 {email, feishu, errors}，绝不抛异常。"""
    result: dict[str, Any] = {"email": False, "feishu": False, "errors": []}
    if not cfg.get("enabled"):
        return result
    tasks = []
    email_cfg = cfg.get("email") or {}
    feishu_cfg = cfg.get("feishu") or {}
    if email_cfg.get("enabled"):
        tasks.append(("email", _send_email(cfg, message)))
    if feishu_cfg.get("enabled"):
        tasks.append(("feishu", _send_feishu(cfg, message)))
    for name, coro in tasks:
        try:
            await coro
            result[name] = True
        except Exception as exc:
            result["errors"].append(f"{name}: {str(exc)[:200]}")
    return result


_PRIORITY_LABELS = {
    "critical": "严重",
    "urgent": "紧急",
    "routine": "常规",
}


def build_review_message(cfg: dict, items: list[dict]) -> dict:
    """Build a review-alert message with a login-only review link.

    ``items`` is one element for immediate alerts or several for a digest.
    The message never contains allow/deny actions or signed tokens.
    """
    base_url = str(cfg.get("publicBaseUrl") or "").strip().rstrip("/")
    if not base_url:
        base_url = ""
    single = len(items) == 1
    if single:
        item = items[0]
        host = item.get("host_name") or item.get("host_id") or "未知主机"
        tool = item.get("tool_name") or "?"
        priority = str(item.get("priority") or "routine")
        severity = str(item.get("severity") or "medium")
        subject = (
            f"[AgentJudge] 待复核 · {_PRIORITY_LABELS.get(priority, priority)}"
            f" · {host} · {tool}"
        )
        review_url = f"{base_url}/supervision/approvals?review={quote(item.get('tool_call_id') or '')}"
    else:
        priorities = sorted({
            str(item.get("priority") or "routine") for item in items
        }, key=lambda p: ("critical", "urgent", "routine").index(p) if p in ("critical", "urgent", "routine") else 9)
        labels = "、".join(_PRIORITY_LABELS.get(p, p) for p in priorities)
        subject = f"[AgentJudge] 待复核摘要 · {len(items)} 条 · {labels}"
        review_url = f"{base_url}/supervision/approvals"

    lines = []
    for item in items:
        host = item.get("host_name") or item.get("host_id") or "未知主机"
        tool = item.get("tool_name") or "?"
        args = mask_secrets(item.get("args") or item.get("args_text") or "", 200)
        priority = str(item.get("priority") or "routine")
        decision = str(item.get("decision") or "deny")
        reason = mask_secrets(item.get("reason") or "", 160)
        due = str(item.get("due_at") or "")[:19].replace("T", " ")
        lines.append(
            f"- [{_PRIORITY_LABELS.get(priority, priority)}] {host} · {tool}"
            f" · {decision}"
            + (f" · {args or '（空）'}" if args else "")
            + (f" · {reason}" if reason else "")
            + (f" · 目标复核 {due}" if due else "")
        )
    text = "\n".join(lines)
    return {
        "subject": subject,
        "text": text,
        "review_url": review_url,
        "digest": not single,
    }


async def send_review_notification(cfg: dict, message: dict) -> dict:
    """发送复核提醒；返回 {email, feishu, errors}，绝不抛异常。"""
    result: dict[str, Any] = {"email": False, "feishu": False, "errors": []}
    if not cfg.get("enabled"):
        return result
    tasks = []
    email_cfg = cfg.get("email") or {}
    feishu_cfg = cfg.get("feishu") or {}
    if email_cfg.get("enabled"):
        tasks.append(("email", _send_email(cfg, message)))
    if feishu_cfg.get("enabled"):
        tasks.append(("feishu", _send_feishu(cfg, message)))
    for name, coro in tasks:
        try:
            await coro
            result[name] = True
        except Exception as exc:
            result["errors"].append(f"{name}: {str(exc)[:200]}")
    return result
