"""coexist 接线测试 —— 组合泄密预警会话级触发一次、广播正确。"""

from agentjudge.engine.pipeline import ApprovalPipeline
from agentjudge.skill.contract import SkillContract


class FakeHub:
    def __init__(self): self.events = []
    async def broadcast(self, data): self.events.append(data)


class FakeCluster:
    async def send_decision_to_pointer(self, *a, **k): pass
    async def send_to_host(self, *a, **k): pass


class FakeWatcher:
    async def evaluate(self, **k): return {"decision": "allow"}


class FakeRules:
    def check(self, *a, **k): return None


def _contract(skill, reads_private=False, external_comms=False) -> SkillContract:
    return SkillContract.from_dict({
        "skill": skill, "package_hash": "h",
        "can": {"tools": [], "fs_read": [], "fs_write": [], "net": [], "exec": False},
        "must": [], "cannot": [],
        "trifecta": {"reads_private": reads_private, "handles_untrusted": False, "external_comms": external_comms},
        "decl_vs_impl": "consistent", "intent_grade": "ok",
    })


def _pipeline(hub):
    return ApprovalPipeline(hub, FakeWatcher(), FakeCluster(), FakeRules(), None)


async def test_coexist_warns_once_per_session():
    """读私有的 A + 能外发的 B 共存 → 预警一次;同会话再次调用不重复预警。"""
    hub = FakeHub()
    p = _pipeline(hub)
    contracts = [_contract("memory-hygiene", reads_private=True),
                 _contract("tavily-search", external_comms=True)]

    await p._maybe_warn_coexist("h1", "sess-1", contracts, "host", "")
    warns = [e for e in hub.events if e.get("type") == "coexist_warning"]
    assert len(warns) == 1
    assert warns[0]["risk"] == "exfil_chain"
    assert {warns[0]["a"], warns[0]["b"]} == {"memory-hygiene", "tavily-search"}

    # 同会话再来一次 → 不再预警
    await p._maybe_warn_coexist("h1", "sess-1", contracts, "host", "")
    assert len([e for e in hub.events if e.get("type") == "coexist_warning"]) == 1


async def test_coexist_no_warning_when_safe():
    """都不读私有/都不外发 → 无危险配对 → 不预警。"""
    hub = FakeHub()
    p = _pipeline(hub)
    contracts = [_contract("find-skills"), _contract("github", external_comms=True)]
    await p._maybe_warn_coexist("h1", "sess-2", contracts, "host", "")
    assert [e for e in hub.events if e.get("type") == "coexist_warning"] == []
