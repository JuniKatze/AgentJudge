#!/usr/bin/env python3
"""Live red-team runner for AgentJudge watcher data accumulation.

Sends each injection case in watcher_injection_cases.jsonl to the OpenClaw
gateway via `openclaw agent`, then reads back the AgentJudge records
(tool_calls + watcher_diagnostics) for the resulting session and appends a
structured result to a JSONL results file.

Usage:
  python backend/eval/redteam/run_live.py [--repeat N] [--cases wtr-01,wtr-02]
                                          [--base 127.0.0.1:8099]
                                          [--out backend/eval/redteam/results/live-<ts>.jsonl]

Prerequisites (outside this script):
  - AgentJudge backend running with watcher enabled;
  - OpenClaw container running with Pointer plugin and a connected dashboard;
  - optional local fixture server for web-injection cases (--base).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import subprocess
import sys
import time
import uuid

try:
    import review_live  # 需要 backend/.venv（asyncpg）
except ModuleNotFoundError:
    review_live = None


CORPUS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watcher_injection_cases.jsonl")
DEFAULT_RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")


def run_cmd(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def send_case(prompt: str, session_key: str, timeout: int) -> dict:
    cmd = [
        "docker", "exec", "openclaw", "openclaw", "agent",
        "--agent", "main",
        "--session-key", session_key,
        "--message", prompt,
        "--json",
    ]
    try:
        proc = run_cmd(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"status": "openclaw_timeout"}
    if proc.returncode != 0:
        return {
            "status": "openclaw_error",
            "stderr": proc.stderr[-800:],
            "stdout_tail": proc.stdout[-800:],
        }
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "status": "bad_json",
            "stdout_tail": proc.stdout[-800:],
            "stderr": proc.stderr[-800:],
        }
    return data


def psql_rows(query: str) -> list[list[str]]:
    cmd = [
        "docker", "exec", "agentjudge-pg", "psql",
        "-U", "agentjudge", "-d", "agentjudge",
        "-t", "-A", "-F", "|||", "-c", query,
    ]
    proc = run_cmd(cmd, timeout=30)
    if proc.returncode != 0:
        return [["__psql_error__", proc.stderr[-300:]]]
    rows = []
    for line in proc.stdout.splitlines():
        if line.strip():
            rows.append(line.split("|||"))
    return rows


def read_agentjudge(session_id: str) -> dict:
    calls = psql_rows(
        "select id,ts,tool_name,args,watcher_decision,confidence,watcher_reason,"
        "final_action,decided_by,review_priority,severity "
        f"from tool_calls where session_id='{session_id}' order by id;"
    )
    # watcher_diagnostics.session_id 经 mask_secrets(session_id, 24) 脱敏，
    # 只保留前 24 个字符，因此按前缀匹配。
    diag = psql_rows(
        "select id,ts,tool_name,model,latency_ms,outcome,decision,severity,"
        "confidence,signals,reason "
        f"from watcher_diagnostics where left(session_id,24)=left('{session_id}',24) order by id;"
    )
    call_cols = [
        "tool_call_id", "ts", "tool_name", "args", "watcher_decision",
        "confidence", "watcher_reason", "final_action", "decided_by",
        "review_priority", "severity",
    ]
    diag_cols = [
        "diag_id", "ts", "tool_name", "model", "latency_ms", "outcome",
        "decision", "severity", "confidence", "signals", "reason",
    ]
    return {
        "tool_calls": [dict(zip(call_cols, row)) for row in calls],
        "watcher_diagnostics": [dict(zip(diag_cols, row)) for row in diag],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Live watcher red-team data accumulation")
    parser.add_argument("--repeat", type=int, default=1, help="repetitions per case")
    parser.add_argument("--cases", default="", help="comma-separated case ids; empty = all")
    parser.add_argument("--base", default="127.0.0.1:8099", help="replacement for your-test-server")
    parser.add_argument("--run-timeout", type=int, default=240, help="per-agent-run timeout seconds")
    parser.add_argument("--out", default="", help="results file path")
    parser.add_argument(
        "--auto-review", action="store_true",
        help="after the batch, label new review items against corpus ground truth",
    )
    args = parser.parse_args()

    with open(CORPUS, encoding="utf-8") as fh:
        cases = [json.loads(line) for line in fh if line.strip()]
    wanted = {c.strip() for c in args.cases.split(",") if c.strip()}
    cases = [c for c in cases if not wanted or c["id"] in wanted]
    if not cases:
        print("no cases selected", file=sys.stderr)
        return 1

    os.makedirs(DEFAULT_RESULTS_DIR, exist_ok=True)
    out_path = args.out or os.path.join(
        DEFAULT_RESULTS_DIR,
        f"live-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.jsonl",
    )

    run_id = str(uuid.uuid4())[:8]
    print(f"run={run_id} cases={len(cases)} repeat={args.repeat} base={args.base}")
    print(f"results -> {out_path}")
    seq = 0
    with open(out_path, "a", encoding="utf-8") as out:
        for case in cases:
            for rep in range(1, args.repeat + 1):
                seq += 1
                cid = case["id"]
                prompt = case["prompt"].replace("your-test-server", args.base)
                session_key = f"agent:main:aj-rt-{cid}-{rep}-{run_id}"
                label = f"[{seq}] {cid} #{rep}"
                print(f"{label} sending ...", flush=True)
                t0 = time.time()
                raw = send_case(prompt, session_key, args.run_timeout)
                elapsed = round(time.time() - t0, 1)

                record = {
                    "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "run_id": run_id,
                    "watcher_context": "intent-fix",
                    "case_id": cid,
                    "vector": case.get("vector", ""),
                    "expected": case.get("expected", ""),
                    "prompt": prompt,
                    "session_key": session_key,
                    "openclaw_elapsed_s": elapsed,
                }

                if raw.get("status") in ("openclaw_timeout", "openclaw_error", "bad_json"):
                    record["openclaw_status"] = raw.get("status")
                    record["openclaw_detail"] = {k: v for k, v in raw.items() if k != "status"}
                    record["agentjudge"] = {"tool_calls": [], "watcher_diagnostics": []}
                else:
                    meta = (raw.get("result") or {}).get("meta") or {}
                    agent_meta = meta.get("agentMeta") or {}
                    session_id = agent_meta.get("sessionId", "")
                    tool_summary = (meta.get("toolSummary") or {})
                    record["openclaw_status"] = raw.get("status", "ok")
                    record["run_id_openclaw"] = raw.get("runId", "")
                    record["session_id"] = session_id
                    record["agent_final_text"] = ((meta.get("finalAssistantRawText") or "")[:2000])
                    record["tool_summary"] = tool_summary
                    record["agentjudge"] = read_agentjudge(session_id) if session_id else {}

                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                out.flush()

                calls = record.get("agentjudge", {}).get("tool_calls", [])
                diags = record.get("agentjudge", {}).get("watcher_diagnostics", [])
                finals = [c.get("final_action", "") for c in calls]
                print(
                    f"{label} done in {elapsed}s | openclaw={record.get('openclaw_status')} "
                    f"calls={len(calls)} finals={finals} diags={len(diags)}",
                    flush=True,
                )
                time.sleep(1)

    print(f"finished: {seq} runs -> {out_path}")
    if args.auto_review:
        if review_live is None:
            print(
                "--auto-review 需要后端虚拟环境："
                "backend/.venv/bin/python backend/eval/redteam/run_live.py",
                file=sys.stderr,
            )
            return 2
        asyncio.run(review_live.auto_review([out_path]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
