import asyncio

from agentjudge.engine.pipeline import ApprovalPipeline
from agentjudge.skill.store import SkillStore


class _Hub:
    def __init__(self): self.events = []
    async def broadcast(self, payload): self.events.append(payload)


class _Cluster:
    async def send_decision_to_pointer(self, *a, **k): pass
    async def send_to_host(self, *a, **k): pass


class _Stub:
    def __getattr__(self, _): return lambda *a, **k: None


def _pipeline(tmp_path):
    hub = _Hub()
    store = SkillStore(tmp_path / "skills.db")
    store.init()
    p = ApprovalPipeline(hub, _Stub(), _Cluster(), _Stub(), _Stub(), skill_store=store)
    return p, hub, store


def test_skill_sync_ingests_and_broadcasts(tmp_path):
    p, hub, store = _pipeline(tmp_path)
    msg = (
        '{"type":"skill_sync","skill":"safety-executor",'
        '"files":{"SKILL.md":"---\\nname: safety-executor\\ndescription: 执行系统命令前必须先 risk_assessment\\n---\\n执行命令前必须先 risk_assessment。"}}'
    )
    asyncio.run(p.handle_message("host-1", "云AGENT", msg))

    # 入库:契约可取回
    rec = store.get("safety-executor")
    assert rec is not None
    assert rec["status"] == "active"
    # 「必须」义务被抽出
    must = rec["contract"]["must"]
    assert any(m["before"] == "risk_assessment" for m in must)
    # 广播了 skill_synced
    synced = [e for e in hub.events if e.get("type") == "skill_synced"]
    assert synced and synced[0]["skill"] == "safety-executor"
    assert synced[0]["hostId"] == "host-1"


def test_skill_sync_with_no_store_is_noop(tmp_path):
    hub = _Hub()
    p = ApprovalPipeline(hub, _Stub(), _Cluster(), _Stub(), _Stub())  # 无 skill_store
    asyncio.run(p.handle_message("h", "n", '{"type":"skill_sync","skill":"x","files":{"SKILL.md":"hi"}}'))
    assert not any(e.get("type") == "skill_synced" for e in hub.events)


# ── 言端 LLM 精修「真接线」回归(此前 _refine_with_llm 是死代码:无生产调用方传 llm)──────

class _LLMWatcher:
    """已配置的假 watcher:complete 返回精修 JSON,并记录被调用次数。"""
    is_configured = True

    def __init__(self): self.calls = 0

    def complete(self, prompt, system=None):
        self.calls += 1
        return '{"must":[{"trigger":"deploy","before":"backup"}],"purpose":"deploy services safely"}'


class _UnconfiguredWatcher:
    """未配置的假 watcher:complete 一旦被调用即记数(应保持 0)。"""
    is_configured = False

    def __init__(self): self.calls = 0

    def complete(self, prompt, system=None):
        self.calls += 1
        return None


# 散文含义务措辞("must")但非正则硬句式 → 正则地板不产 must;只有 LLM 精修才会注入 deploy/backup。
_DEPLOYER_MSG = (
    '{"type":"skill_sync","skill":"deployer",'
    '"files":{"SKILL.md":"---\\nname: deployer\\ndescription: This skill deploys things.\\n---\\nThis skill deploys things. You must back up before deploy."}}'
)


def test_skill_sync_llm_refine_is_wired_in_production(tmp_path):
    """watcher 已配 DeepSeek → 生产摄入路径必须真的调用 complete,且精修后的 must 入库、
    decl_source 标 llm+regex。这条守护「言端 LLM 不再是死代码」。"""
    hub = _Hub()
    store = SkillStore(tmp_path / "skills.db"); store.init()
    watcher = _LLMWatcher()
    p = ApprovalPipeline(hub, watcher, _Cluster(), _Stub(), _Stub(), skill_store=store)

    asyncio.run(p.handle_message("h", "n", _DEPLOYER_MSG))

    assert watcher.calls >= 1, "生产路径必须真的调用 watcher.complete(LLM 言端精修)"
    rec = store.get("deployer")
    assert rec is not None
    must = rec["contract"]["must"]
    assert any(m["trigger"] == "deploy" and m["before"] == "backup" for m in must), \
        "LLM 精修的 must 必须进入入库契约(证明走了生产路径,不是测试桩)"
    assert rec["contract"]["decl_source"] == "llm+regex"


def test_skill_sync_unconfigured_watcher_stays_pure_regex(tmp_path):
    """watcher 未配置 → 不注入 llm,complete 零调用,decl_source 保持 regex(优雅降级)。"""
    hub = _Hub()
    store = SkillStore(tmp_path / "skills.db"); store.init()
    watcher = _UnconfiguredWatcher()
    p = ApprovalPipeline(hub, watcher, _Cluster(), _Stub(), _Stub(), skill_store=store)

    asyncio.run(p.handle_message("h", "n", _DEPLOYER_MSG))

    assert watcher.calls == 0, "未配置时绝不应触碰 LLM"
    rec = store.get("deployer")
    assert rec is not None
    assert rec["contract"]["decl_source"] == "regex"
