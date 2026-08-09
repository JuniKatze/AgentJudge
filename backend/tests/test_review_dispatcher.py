from adapters.review_dispatcher import ReviewNotificationDispatcher


class _Audit:
    def __init__(self):
        self.rows = []

    async def note_notification(self, *args):
        self.rows.append(args)


async def test_critical_review_is_sent_and_audited(monkeypatch):
    async def send(_config, _message):
        return {"email": True, "feishu": False, "errors": []}

    monkeypatch.setattr("adapters.review_dispatcher.send_review_notification", send)
    audit = _Audit()
    dispatcher = ReviewNotificationDispatcher(lambda: {
        "enabled": True,
        "email": {"enabled": True},
        "reviewAlerts": {"enabled": True, "immediatePriorities": ["critical"]},
    }, audit)

    await dispatcher.notify({"tool_call_id": "call-1", "priority": "critical"})
    await dispatcher.close()

    assert audit.rows == [("call-1", "email", "sent", "", 1)]


async def test_disabled_review_notifications_are_noop():
    audit = _Audit()
    dispatcher = ReviewNotificationDispatcher(lambda: {"enabled": False}, audit)
    await dispatcher.notify({"tool_call_id": "call-1", "priority": "critical"})
    await dispatcher.close()
    assert audit.rows == []
