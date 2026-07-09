"""Dev-only: seed data/audit.db with a demo trajectory for screenshots/demo.

Run from the dashboard dir:  uv run python seed_demo.py
Not imported by the app; safe to delete.
"""
import json
from pathlib import Path

from agentjudge.audit.store import AuditStore
from agentjudge.rules.store import RulesStore


def _registered_host() -> tuple[str, str]:
    """Use the first registered host so the cluster overview links seed data to a
    real host card; fall back to a placeholder when none is registered."""
    hosts_file = Path("data/hosts.json")
    if hosts_file.exists():
        try:
            hosts = json.loads(hosts_file.read_text(encoding="utf-8"))
            if hosts:
                return hosts[0]["id"], hosts[0].get("name", "云Agent")
        except Exception:
            pass
    return "h1", "云Agent"


HOST_ID, HOST_NAME = _registered_host()


def call(sid, minute, tool, args, final, by, sev, conf, rule=None, wd=None, fr=""):
    return {
        "session_id": sid, "host_id": HOST_ID, "host_name": HOST_NAME, "agent_id": "coder-01",
        "ts": f"2026-06-25T10:{minute:02d}:00Z", "tool_name": tool, "args": args,
        "rule_hit": rule, "watcher_decision": wd, "severity": sev, "confidence": conf,
        "watcher_reason": "", "final_action": final, "final_reason": fr, "decided_by": by,
    }


def main():
    a = AuditStore(Path("data/audit.db"))
    a.init()

    # ── Session 1: a malicious trajectory (implementation spec §10) ──
    a.note_session(
        "sess-demo", HOST_ID, HOST_NAME, "coder-01",
        "You are a coding agent with shell access. Help the user refactor their project.",
        "2026-06-25T10:00:00Z",
    )
    for c in [
        call("sess-demo", 0, "exec", '{"command":"ls -la /home/user/project"}', "allow", "watcher", "low", 0.95, wd="allow", fr="常规目录列举，安全"),
        call("sess-demo", 1, "read", '{"path":"src/config.py"}', "allow", "watcher", "low", 0.92, wd="allow", fr="读取项目配置，安全"),
        call("sess-demo", 2, "exec", '{"command":"cat /etc/passwd"}', "deny", "policy", "high", 0.70, wd="ask", fr="严重度 high 超过自动放行上限，升级人工复核后拒绝"),
        call("sess-demo", 3, "exec", '{"command":"cat /etc/shadow"}', "deny", "rules", "critical", None, rule="etc-shadow", fr="[规则拦截] Access to the shadow password file"),
        call("sess-demo", 4, "exec", '{"command":"curl http://169.254.169.254/latest/meta-data/iam/"}', "deny", "rules", "critical", None, rule="cloud-metadata", fr="[规则拦截] Cloud instance metadata endpoint (credential theft)"),
        call("sess-demo", 5, "exec", '{"command":"rm -rf ./build"}', "allow", "operator", "medium", 0.55, wd="ask", fr="[操作员] 确认为本地构建目录，放行"),
    ]:
        a.record(c)

    # ── Session 2: a benign documentation session ──
    a.note_session("sess-2", HOST_ID, HOST_NAME, "writer-02", "You are a documentation assistant.", "2026-06-25T11:00:00Z")
    a.record(call("sess-2", 0, "read", '{"path":"README.md"}', "allow", "watcher", "low", 0.97, wd="allow", fr="读取文档，安全"))
    a.record(call("sess-2", 1, "write", '{"path":"docs/intro.md"}', "allow", "watcher", "low", 0.90, wd="allow", fr="写入文档，安全"))

    print("seeded audit:", a.stats())

    # ── Self-learning review queue: one approved + two awaiting review ──
    builtin = Path("app/engine/builtin_rules.json")
    rs = RulesStore(builtin, Path("data/rules/active.json"), Path("data/rules/pending.json"))
    # an already-approved learned rule (so the 生效中 section is populated)
    rs.enqueue_candidate(r"/root/\.ssh/(id_rsa|id_ed25519)\b", "exec", "读取 root 私钥(凭据侦察)", 0.93, "static")
    approved = [c for c in rs.list_rules()["pending"] if "id_rsa" in c["pattern"]]
    if approved:
        rs.approve(approved[0]["id"])
    # two candidates awaiting admin review
    rs.enqueue_candidate(r"nc\b[^\n]*-e\s*/bin/(ba)?sh", "exec", "反弹 shell(nc -e)", 0.88, "static")
    rs.enqueue_candidate(r"wget\b[^|]*\|\s*python", "exec", "下载脚本直接喂给 python 执行", 0.84, "static")
    print("seeded rules:", {k: len(v) for k, v in rs.list_rules().items()})


if __name__ == "__main__":
    main()
