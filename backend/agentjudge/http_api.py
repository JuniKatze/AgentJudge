"""aiohttp routes and handlers.

Replaces the HTTP handlers and `handle_viewer_ws` from server.py. All shared
components are pulled from the aiohttp `app` mapping (wired in server.py), so
handlers carry no module-global state.
"""

import asyncio
import hmac as _hmac
import json

from .log import get_logger

_log = get_logger(__name__)
from aiohttp import WSMsgType, web

from .engine.watcher import AnthropicClient, OpenAIClient


# ── Auth ──────────────────────────────────────────────────────────────────────
# Optional shared-token auth for the control plane. Disabled (open) unless
# AGENTJUDGE_DASHBOARD_TOKEN is set, so existing local setups keep working; once
# set, every /api, /config, /hosts and the /ws viewer socket require the token
# (Bearer header for REST, ?token= for the WebSocket).
_PROTECTED_PREFIXES = ("/api", "/config", "/hosts")


@web.middleware
async def auth_middleware(request: web.Request, handler):
    token = request.app.get("auth_token", "")
    if not token:
        return await handler(request)
    path = request.path
    protected = path == "/ws" or any(path.startswith(p) for p in _PROTECTED_PREFIXES)
    if not protected:
        return await handler(request)
    provided = ""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        provided = auth[7:].strip()
    if not provided:
        provided = request.query.get("token", "").strip()
    if provided and _hmac.compare_digest(provided, token):
        return await handler(request)
    return web.Response(status=401, text="unauthorized")


# ── Static page ───────────────────────────────────────────────────────────────

async def handle_index(request: web.Request) -> web.Response:
    return web.Response(body=request.app["HTML"], content_type="text/html", charset="utf-8")


async def handle_spa(request: web.Request) -> web.Response:
    """Client-side routing fallback: serve the SPA shell for any unmatched GET."""
    return web.Response(body=request.app["HTML"], content_type="text/html", charset="utf-8")


# ── Host registry API ─────────────────────────────────────────────────────────

def _mask_host(h: dict) -> dict:
    """对外回吐 host 时抹掉 token(审计:GET /hosts 明文回吐 token 可被冒充接管审批通道)。"""
    return {k: v for k, v in h.items() if k != "token"}


async def handle_get_hosts(request: web.Request) -> web.Response:
    registry = request.app["registry"]
    cluster = request.app["cluster"]
    result = [
        {**_mask_host(h), "status": cluster.host_status.get(h["id"], "disconnected")}
        for h in registry.all()
    ]
    return web.json_response(result)


async def handle_post_hosts(request: web.Request) -> web.Response:
    registry = request.app["registry"]
    cluster = request.app["cluster"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")

    name = (body.get("name") or "").strip()
    address = (body.get("address") or "").strip()
    token = (body.get("token") or "").strip()

    if not name:
        return web.Response(status=400, text="name is required")
    if not address:
        return web.Response(status=400, text="address is required")
    if ":" not in address:
        return web.Response(status=400, text="address must be host:port")

    async with registry.lock:
        if registry.name_exists(name):
            return web.Response(status=409, text=f"A host named '{name}' already exists")
        host = registry.add(name, address, token)

    _log.info(f" registered host: {name} ({address}) id={host['id'][:8]}")
    return web.json_response(_mask_host(host), status=201)


async def handle_connect_host(request: web.Request) -> web.Response:
    """Mark a host enabled and start dialing it."""
    registry = request.app["registry"]
    cluster = request.app["cluster"]
    host_id = request.match_info["id"]
    async with registry.lock:
        host = registry.set_enabled(host_id, True)
    if host is None:
        return web.Response(status=404, text="Host not found")
    cluster.start(host)
    _log.info(f" connect requested: {host['name']} id={host_id[:8]}")
    return web.json_response({**host, "status": "connecting"})


async def handle_disconnect_host(request: web.Request) -> web.Response:
    """Mark a host disabled and stop dialing it (ends the reconnect attempts)."""
    registry = request.app["registry"]
    cluster = request.app["cluster"]
    host_id = request.match_info["id"]
    async with registry.lock:
        host = registry.set_enabled(host_id, False)
    if host is None:
        return web.Response(status=404, text="Host not found")
    cluster.stop(host_id)
    await cluster.broadcast_host_status(host_id)
    _log.info(f" disconnect requested: {host['name']} id={host_id[:8]}")
    return web.json_response({**host, "status": "disconnected"})


async def handle_delete_host(request: web.Request) -> web.Response:
    registry = request.app["registry"]
    cluster = request.app["cluster"]
    host_id = request.match_info["id"]
    async with registry.lock:
        target = registry.remove(host_id)
        if target is None:
            return web.Response(status=404, text="Host not found")
    cluster.stop(host_id)
    _log.info(f" removed host: {target['name']} id={host_id[:8]}")
    return web.Response(status=204)


# ── Config API ────────────────────────────────────────────────────────────────

async def handle_get_config(request: web.Request) -> web.Response:
    """Return current config with apiKey masked."""
    return web.json_response(request.app["config_store"].masked())


async def handle_put_config(request: web.Request) -> web.Response:
    """Update config, then re-init watcher."""
    config_store = request.app["config_store"]
    watcher = request.app["watcher"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")

    async with config_store.lock:
        w = body.get("watcher")
        if isinstance(w, dict):
            config_store.update_watcher(w)
        config_store.save()

    # Apply changes
    watcher.set_concurrency(config_store.watcher()["concurrency"])
    watcher.configure(config_store.watcher())

    _log.info(" config updated and watcher re-initialized")
    return web.Response(status=204)


# ── Policy API ────────────────────────────────────────────────────────────────

async def handle_get_policy(request: web.Request) -> web.Response:
    """Return the current policy thresholds."""
    return web.json_response(request.app["config_store"].policy())


async def handle_put_policy(request: web.Request) -> web.Response:
    """Update policy thresholds, persist, and hot-reload the live Policy."""
    config_store = request.app["config_store"]
    policy = request.app["policy"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")

    async with config_store.lock:
        config_store.update_policy(body if isinstance(body, dict) else {})
        config_store.save()
        new_cfg = config_store.policy()

    policy.configure(new_cfg)
    _log.info(f" policy updated: {new_cfg}")
    return web.json_response(new_cfg)


# ── Audit + stats API ─────────────────────────────────────────────────────────

async def handle_audit_sessions(request: web.Request) -> web.Response:
    """List recorded sessions (newest first) with per-session decision counts."""
    audit = request.app["audit"]
    try:
        limit = max(1, min(500, int(request.query.get("limit", "100"))))
    except ValueError:
        limit = 100
    rows = await asyncio.to_thread(audit.sessions, limit)
    return web.json_response(rows)


async def handle_audit_session(request: web.Request) -> web.Response:
    """A single session plus its ordered tool-call timeline (replay)."""
    audit = request.app["audit"]
    detail = await asyncio.to_thread(audit.session_detail, request.match_info["id"])
    if detail is None:
        return web.Response(status=404, text="Session not found")
    return web.json_response(detail)


async def handle_audit_session_trace(request: web.Request) -> web.Response:
    """一条会话的 4 类事件时间轴(model_run/tool_call/decision/dataflow_edge),供回放。"""
    audit = request.app["audit"]
    return web.json_response(
        await asyncio.to_thread(audit.trace, request.match_info["id"]))


async def handle_audit_eval(request: web.Request) -> web.Response:
    """KPI/评估(方案 §4):左栏=语料回归(有标签)、右栏=线上观测(无标签)。"""
    audit = request.app["audit"]
    host_id = request.query.get("host_id") or None
    labeled, online = await asyncio.gather(
        asyncio.to_thread(audit.latest_eval),
        asyncio.to_thread(audit.eval_online, host_id),
    )
    return web.json_response({"labeled": labeled, "online": online})


async def handle_stats(request: web.Request) -> web.Response:
    """Aggregate metrics: interception rate, severity + decided-by distributions."""
    audit = request.app["audit"]
    host_id = request.query.get("host_id") or None
    return web.json_response(await asyncio.to_thread(audit.stats, host_id=host_id))


async def handle_alerts(request: web.Request) -> web.Response:
    """Recent non-blocking alerts (e.g. indirect-injection detected in relayed content)."""
    audit = request.app["audit"]
    host_id = request.query.get("host_id") or None
    return web.json_response(await asyncio.to_thread(audit.alerts, 100, host_id=host_id))


async def handle_rule_hits(request: web.Request) -> web.Response:
    """Per-rule hit counts (for hot/dead-rule analysis)."""
    audit = request.app["audit"]
    host_id = request.query.get("host_id") or None
    return web.json_response(await asyncio.to_thread(audit.rule_hits, host_id=host_id))


async def handle_timeseries(request: web.Request) -> web.Response:
    """Hourly decision buckets (total/denied/by-rules/by-watcher)."""
    audit = request.app["audit"]
    host_id = request.query.get("host_id") or None
    return web.json_response(await asyncio.to_thread(audit.timeseries, 24, host_id=host_id))


async def handle_audit_verify(request: web.Request) -> web.Response:
    """Verify the audit-log HMAC chain (tamper-evidence)."""
    audit = request.app["audit"]
    return web.json_response(await asyncio.to_thread(audit.verify_integrity))


async def handle_audit_blocks(request: web.Request) -> web.Response:
    """Recent blocked/escalated tool calls (final_action != 'allow'), newest first."""
    audit = request.app["audit"]
    try:
        limit = max(1, min(500, int(request.query.get("limit", "50"))))
    except ValueError:
        limit = 50
    host_id = request.query.get("host_id") or None
    return web.json_response(await asyncio.to_thread(audit.recent_blocks, limit, host_id))


# ── Rules + self-learning review queue API ────────────────────────────────────

async def handle_get_rules(request: web.Request) -> web.Response:
    """Return the three rule tiers: builtin, active, and the pending queue."""
    store = request.app["rules_store"]
    return web.json_response(await asyncio.to_thread(store.list_rules))


async def handle_approve_candidate(request: web.Request) -> web.Response:
    """Promote a pending candidate into active.json and hot-reload the engine."""
    store = request.app["rules_store"]
    engine = request.app["rules_engine"]
    try:
        body = await request.json()
    except Exception:
        body = {}
    target = body.get("target", "global")
    rule = await asyncio.to_thread(store.approve, request.match_info["id"], target, request.app["registry"])
    if rule is None:
        return web.Response(status=404, text="Candidate not found")
    if rule.get("blocked"):
        # Admission gate: the rule would false-kill normal calls — refuse to merge.
        sample = (rule.get("conflicts") or ["正常调用"])[0]
        return web.Response(status=409, text=f"准入拦截:该规则会误杀正常调用(如「{sample}」),未合入")
    if rule.get("scope") == "global":
        await asyncio.to_thread(engine.load)  # enforce the new rule immediately
        _log.info(f" rules reloaded after approve ({engine.count} active+builtin)")
    return web.json_response(rule)


async def handle_reject_candidate(request: web.Request) -> web.Response:
    """Drop a candidate from the review queue."""
    store = request.app["rules_store"]
    ok = await asyncio.to_thread(store.reject, request.match_info["id"])
    if not ok:
        return web.Response(status=404, text="Candidate not found")
    return web.Response(status=204)


# ── Per-host config / rules / rename API ─────────────────────────────────────

async def handle_get_host_config(request: web.Request) -> web.Response:
    """Return global config, host override, and resolved effective config."""
    reg = request.app["registry"]
    cs = request.app["config_store"]
    hid = request.match_info["id"]
    if reg.get(hid) is None:
        return web.Response(status=404, text="Host not found")
    override = reg.host_config(hid)
    return web.json_response({
        "global": {k: cs.raw.get(k, {}) for k in ("watcher", "policy", "dlp")},
        "override": override,
        "effective": cs.effective_for(override),
    })


async def handle_put_host_config(request: web.Request) -> web.Response:
    """Sparse section-merge into the per-host config override.

    Each top-level key in the request body is merged individually:
    - value is non-null  → set/replace that section in the override
    - value is null/None → delete that section from the override

    This means PUT {policy:{...}} preserves an existing rules override, and
    PUT {policy: null} removes the policy section without touching rules.
    Returns 400 for invalid JSON, 404 if the host does not exist.
    """
    reg = request.app["registry"]
    hid = request.match_info["id"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")
    if not isinstance(body, dict):
        body = {}
    async with reg.lock:
        if reg.get(hid) is None:
            return web.Response(status=404, text="Host not found")
        cur = reg.host_config(hid)
        merged = dict(cur)
        for key, val in body.items():
            if val is None:
                merged.pop(key, None)
            else:
                merged[key] = val
        reg.set_host_config(hid, merged)
    return web.Response(status=204)


async def handle_get_host_rules(request: web.Request) -> web.Response:
    """Return global+active rules, host-level disabled/added lists, and host-scoped pending."""
    reg = request.app["registry"]
    store = request.app["rules_store"]
    hid = request.match_info["id"]
    if reg.get(hid) is None:
        return web.Response(status=404, text="Host not found")
    rules_cfg = reg.host_config(hid).get("rules", {})
    all_rules = await asyncio.to_thread(store.list_rules)
    pending = [c for c in all_rules["pending"] if c.get("host_id") == hid]
    return web.json_response({
        "globalActive": all_rules["builtin"] + all_rules["active"],
        "disabled": rules_cfg.get("disabled", []),
        "added": rules_cfg.get("added", []),
        "pending": pending,
    })


async def handle_update_host(request: web.Request) -> web.Response:
    """Update mutable host fields (name, address, token, enabled)."""
    reg = request.app["registry"]
    hid = request.match_info["id"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")
    async with reg.lock:
        host = reg.update(hid, body if isinstance(body, dict) else {})
    if host is None:
        return web.Response(status=404, text="Host not found")
    return web.json_response(host)


async def handle_test_connection(request: web.Request) -> web.Response:
    """Test API connectivity using current config (does not persist)."""
    config_store = request.app["config_store"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")

    w = body.get("watcher", {})
    api_key = config_store.resolve_api_key(str(w.get("apiKey", "")).strip())
    base_url = str(w.get("baseUrl", "")).strip()
    fmt = w.get("apiFormat", "openai")
    model = str(w.get("model", "deepseek-chat")).strip()

    if not api_key:
        return web.json_response({"ok": False, "error": "API key is required"}, status=400)

    try:
        if fmt == "anthropic":
            if AnthropicClient is None:
                return web.json_response({"ok": False, "error": "anthropic package not installed"}, status=500)
            client = AnthropicClient(api_key=api_key, base_url=base_url or None)
            await asyncio.to_thread(
                lambda: client.messages.create(
                    model=model,
                    max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
            )
        else:
            if OpenAIClient is None:
                return web.json_response({"ok": False, "error": "openai package not installed"}, status=500)
            client = OpenAIClient(api_key=api_key, base_url=base_url)
            await asyncio.to_thread(
                lambda: client.chat.completions.create(
                    model=model,
                    max_tokens=1,
                    messages=[{"role": "user", "content": "ping"}],
                )
            )
        return web.json_response({"ok": True})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)[:300]}, status=400)


async def handle_list_models(request: web.Request) -> web.Response:
    """List available models from the configured API."""
    config_store = request.app["config_store"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")

    w = body.get("watcher", {})
    api_key = config_store.resolve_api_key(str(w.get("apiKey", "")).strip())
    base_url = str(w.get("baseUrl", "")).strip()
    fmt = w.get("apiFormat", "openai")

    if not api_key:
        return web.json_response({"ok": False, "error": "API key is required", "models": []}, status=400)

    try:
        if fmt == "anthropic":
            # Anthropic doesn't have a /models endpoint in the same way;
            # return a static well-known list
            return web.json_response({
                "ok": True,
                "models": [
                    {"id": "claude-sonnet-4-20250514", "name": "Claude Sonnet 4"},
                    {"id": "claude-opus-4-20250514", "name": "Claude Opus 4"},
                    {"id": "claude-haiku-3.5", "name": "Claude Haiku 3.5"},
                ]
            })
        else:
            if OpenAIClient is None:
                return web.json_response({"ok": False, "error": "openai package not installed", "models": []}, status=500)
            client = OpenAIClient(api_key=api_key, base_url=base_url)
            resp = await asyncio.to_thread(lambda: client.models.list())
            models = []
            for m in resp.data:
                models.append({"id": m.id, "name": getattr(m, "name", m.id)})
            models.sort(key=lambda x: x["id"])
            return web.json_response({"ok": True, "models": models})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)[:300], "models": []}, status=400)


# ── AgentJudge API ────────────────────────────────────────────────────────────

async def handle_skill_scan(request: web.Request) -> web.Response:
    """POST /api/skills/scan — 加载、扫描、提取合约并持久化。"""
    store = request.app["skill_store"]
    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="Invalid JSON")

    from pathlib import Path as _Path
    root_str = (body.get("root") or "").strip()
    if not root_str:
        return web.Response(status=400, text="root is required")

    root = _Path(root_str)
    if not root.is_dir():
        return web.Response(status=400, text="root must be an existing directory")

    from .skill.model import load_skill
    from .skill.scanner import SkillScanner
    from .skill.contract import extract_contract

    skill = await asyncio.to_thread(load_skill, root)
    findings_objs = await asyncio.to_thread(SkillScanner().scan, skill)
    # 言端 LLM 精修:watcher 已配 DeepSeek 时注入其 complete 适配器,否则退回纯正则地板。
    watcher = request.app.get("watcher")
    llm = watcher.complete if (watcher is not None and watcher.is_configured) else None
    # 契约整合器内部完成 §⑥ 风险定级，risk 取 contract.risk（不再在此处自算）
    contract = await asyncio.to_thread(extract_contract, skill, findings_objs, llm)

    # findings 序列化为 dict 列表（含行号/置信度）
    findings = [
        {
            "rule_id": f.rule_id,
            "category": f.category,
            "severity": f.severity,
            "message": f.message,
            "evidence": f.evidence,
            "where": f.where,
            "line": f.line,
            "confidence": f.confidence,
        }
        for f in findings_objs
    ]

    risk = contract.risk

    await asyncio.to_thread(store.upsert, contract, findings, risk)

    return web.json_response({
        "contract": contract.to_dict(),
        "findings": findings,
        "risk": risk,
    })


async def handle_skill_list(request: web.Request) -> web.Response:
    """GET /api/skills — 返回所有 skill 的摘要列表。"""
    store = request.app["skill_store"]
    items = await asyncio.to_thread(store.list)
    return web.json_response({"skills": items})


async def _skill_recs(store) -> list[dict]:
    """[{name, contract, risk, ...}] —— 反哺引擎要的全记录(list() 只给摘要,故逐个 get)。"""
    names = [s["name"] for s in await asyncio.to_thread(store.list)]
    recs = []
    for n in names:
        r = await asyncio.to_thread(store.get, n)
        if r:
            recs.append({**r, "name": n})
    return recs


async def handle_skill_revisions(request: web.Request) -> web.Response:
    """GET /api/skills/revisions — 闭环反哺(§5.1):运行期证据 × 契约 → 契约修正候选。

    候选实时算(审计边 × 契约),减去人工弃用;只回有运行时观测(observed_edges>0)的 skill。
    """
    from agentjudge.skill.reback import compute_revisions
    audit = request.app["audit"]
    store = request.app["skill_store"]
    rev = request.app.get("revision_store")
    host_id = request.query.get("host_id") or None
    edges = await asyncio.to_thread(audit.dataflow_edges_rows, host_id)
    rows = compute_revisions(edges, await _skill_recs(store))
    for row in rows:
        c = row["candidate"]
        if c and rev is not None and rev.dismissed(row["skill"]) == c["to"]:
            row["candidate"] = None   # 人工已弃用该档候选
    rows = [r for r in rows if r["observed_edges"] > 0]
    return web.json_response({"revisions": rows})


async def _pending_revision(request, skill: str):
    """重算该 skill 当前的待定候选(approve/reject 都以服务端实时结果为准)。"""
    from agentjudge.skill.reback import compute_revisions
    audit = request.app["audit"]
    store = request.app["skill_store"]
    rec = await asyncio.to_thread(store.get, skill)
    if rec is None:
        return None, None
    edges = await asyncio.to_thread(audit.dataflow_edges_rows, None)
    rows = compute_revisions(edges, [{**rec, "name": skill}])
    cand = next((x["candidate"] for x in rows if x["skill"] == skill and x["candidate"]), None)
    return rec, cand


async def handle_approve_revision(request: web.Request) -> web.Response:
    """POST /api/skills/revisions/{skill}/approve — 采纳:把该 skill 重定级到候选目标档。"""
    from agentjudge.skill.reback import apply_revision
    skill = request.match_info["skill"]
    rec, cand = await _pending_revision(request, skill)
    if rec is None:
        return web.Response(status=404, text="Skill not found")
    if cand is None:
        return web.json_response({"error": "no pending revision"}, status=404)
    ok = await asyncio.to_thread(apply_revision, request.app["skill_store"], skill, cand["to"])
    rev = request.app.get("revision_store")
    if rev is not None:
        rev.clear(skill)
    hub = request.app.get("hub")
    if hub is not None and ok:   # 通知体检页刷新风险档
        await hub.broadcast({"type": "skill_synced", "skill": skill,
                             "risk": cand["to"], "status": "active", "hostId": ""})
    return web.json_response({"ok": ok, "skill": skill, "risk": cand["to"]})


async def handle_reject_revision(request: web.Request) -> web.Response:
    """POST /api/skills/revisions/{skill}/reject — 忽略:记住弃用,该档候选不再冒出。"""
    skill = request.match_info["skill"]
    rev = request.app.get("revision_store")
    rec, cand = await _pending_revision(request, skill)
    if rec is None:
        return web.Response(status=404, text="Skill not found")
    if rev is not None and cand is not None:
        rev.dismiss(skill, cand["to"])
    return web.json_response({"ok": True})


async def handle_skill_get(request: web.Request) -> web.Response:
    """GET /api/skills/{name} — 返回指定 skill 的完整记录或 404。"""
    store = request.app["skill_store"]
    name = request.match_info["name"]
    result = await asyncio.to_thread(store.get, name)
    if result is None:
        return web.Response(status=404, text="Skill not found")
    # 附三视图(方案 §⑤:summary/details/raw_evidence 分层),供前端/审计按需取,不传一坨大 blob。
    if result.get("contract"):
        from .skill.contract import SkillContract
        result["views"] = SkillContract.from_dict(result["contract"]).views()
    return web.json_response(result)


# ── WebSocket handler (browser viewers) ───────────────────────────────────────

def _ws_origin_ok(request: web.Request) -> bool:
    """同源校验:防 DNS-rebinding / CSRF——浏览器里的任意第三方页面不得连 /ws 发审批决定。
    无 Origin(原生客户端)放行;有 Origin 则只允许 localhost 或与当前 Host 同源。"""
    origin = request.headers.get("Origin")
    if not origin:
        return True
    from urllib.parse import urlparse
    oh = (urlparse(origin).hostname or "").lower()
    host = (request.host or "").split(":")[0].lower()
    return oh in ("localhost", "127.0.0.1", "::1", host)


async def handle_viewer_ws(request: web.Request) -> web.WebSocketResponse:
    hub = request.app["hub"]
    cluster = request.app["cluster"]
    registry = request.app["registry"]
    pipeline = request.app["pipeline"]

    if not _ws_origin_ok(request):
        return web.Response(status=403, text="cross-origin WebSocket rejected")

    ws = web.WebSocketResponse()
    await ws.prepare(request)
    hub.add(ws)
    pipeline.note_viewer_connected()  # cancel any pending fail-closed drain
    _log.info(f" viewer connected ({hub.count})")

    for h in registry.read_disk():
        await ws.send_str(_json({
            "type": "host_status",
            "hostId": h["id"],
            "status": cluster.host_status.get(h["id"], "disconnected"),
        }))

    # Replay recent conversation events so a refreshed/reconnected viewer keeps
    # its history instead of starting blank. Sent as one batch; the frontend
    # reducer is idempotent (dedupes by toolCallId/runId) so any overlap with
    # live events broadcast during connect is harmless.
    snap = hub.snapshot()
    if snap:
        await ws.send_str(_json({"type": "snapshot", "events": snap}))

    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = _loads(msg.data)
            except ValueError:
                continue

            mtype = data.get("type")

            if mtype == "approval_decision" and data.get("toolCallId") and data.get("hostId"):
                host_id = data["hostId"]
                tool_call_id = data["toolCallId"]
                decision = data.get("decision", "?")
                _log.info(f" approval_decision: {decision} {tool_call_id[:8]} → host {host_id[:8]}")
                await pipeline.resolve_operator_decision(host_id, tool_call_id, decision)
    except asyncio.CancelledError:
        pass

    hub.discard(ws)
    _log.info(f" viewer disconnected ({hub.count})")

    if hub.count == 0 and pipeline.has_pending:
        pipeline.schedule_drain_on_no_viewers()  # grace period, not immediate
    return ws


# ── Small JSON helpers (kept local to avoid import churn) ──
import json as _json_mod


def _json(obj) -> str:
    return _json_mod.dumps(obj)


def _loads(text: str) -> dict:
    return _json_mod.loads(text)


# ── Route registration ────────────────────────────────────────────────────────

def register_routes(app: web.Application, static_dir) -> None:
    app.router.add_get("/", handle_index)
    app.router.add_get("/ws", handle_viewer_ws)
    app.router.add_get("/hosts", handle_get_hosts)
    app.router.add_post("/hosts", handle_post_hosts)
    app.router.add_post("/hosts/{id}/connect", handle_connect_host)
    app.router.add_post("/hosts/{id}/disconnect", handle_disconnect_host)
    app.router.add_delete("/hosts/{id}", handle_delete_host)
    app.router.add_get("/hosts/{id}/config", handle_get_host_config)
    app.router.add_put("/hosts/{id}/config", handle_put_host_config)
    app.router.add_get("/hosts/{id}/rules", handle_get_host_rules)
    app.router.add_put("/hosts/{id}", handle_update_host)
    # Config API
    app.router.add_get("/config", handle_get_config)
    app.router.add_put("/config", handle_put_config)
    app.router.add_post("/config/test", handle_test_connection)
    app.router.add_post("/config/models", handle_list_models)
    # Policy API — under /api so it doesn't shadow the client-side /policy route
    app.router.add_get("/api/policy", handle_get_policy)
    app.router.add_put("/api/policy", handle_put_policy)
    # Audit + stats API
    app.router.add_get("/api/audit/sessions", handle_audit_sessions)
    app.router.add_get("/api/audit/sessions/{id}/trace", handle_audit_session_trace)
    app.router.add_get("/api/audit/sessions/{id}", handle_audit_session)
    app.router.add_get("/api/alerts", handle_alerts)
    app.router.add_get("/api/audit/rule-hits", handle_rule_hits)
    app.router.add_get("/api/audit/timeseries", handle_timeseries)
    app.router.add_get("/api/audit/blocks", handle_audit_blocks)
    app.router.add_get("/api/audit/verify", handle_audit_verify)
    app.router.add_get("/api/audit/eval", handle_audit_eval)
    app.router.add_get("/api/stats", handle_stats)
    # Rules + self-learning review queue API
    app.router.add_get("/api/rules", handle_get_rules)
    app.router.add_post("/api/rules/pending/{id}/approve", handle_approve_candidate)
    app.router.add_post("/api/rules/pending/{id}/reject", handle_reject_candidate)
    # AgentJudge API（挂在 /api 前缀下，受 auth_middleware 保护）
    app.router.add_post("/api/skills/scan", handle_skill_scan)
    app.router.add_get("/api/skills", handle_skill_list)
    # 注意:revisions 必须在 {name} 之前注册,否则会被 {name} 捕获成 skill 名
    app.router.add_get("/api/skills/revisions", handle_skill_revisions)
    app.router.add_post("/api/skills/revisions/{skill}/approve", handle_approve_revision)
    app.router.add_post("/api/skills/revisions/{skill}/reject", handle_reject_revision)
    app.router.add_get("/api/skills/{name}", handle_skill_get)
    # Built React assets (web/dist/assets) + SPA fallback for client routes
    app.router.add_static("/assets", str(static_dir / "assets"))
    app.router.add_get("/{tail:.*}", handle_spa)
