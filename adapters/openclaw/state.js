import { WebSocketServer } from "ws";
import { userInfo } from "node:os";

// ── Module-scoped shared state ────────────────────────────────────────────
// OpenClaw calls register() in separate contexts (HTTP server vs agent runtime),
// so dashboards/pending MUST live at module scope to be shared across calls.
//
// `nextConnId` and `registered` need to be reassigned across modules. Since a
// `let` binding cannot be mutated through an import, they live on a mutable
// `state` object that every module shares (ES module singletons), so reads and
// writes go through a single instance.

export const state = {
  nextConnId: 0,
  registered: false,
};

export const dashboards = new Map(); // connId → ws.WebSocket
export const pending = new Map();    // toolCallId → { resolve, timer, expire, extensionId, deadlineAt }
export const terminalDecisions = new Map(); // toolCallId → applied terminal decision
export const wss = new WebSocketServer({ noServer: true });

export function rememberTerminal(toolCallId, value) {
  terminalDecisions.delete(toolCallId);
  terminalDecisions.set(toolCallId, value);
  if (terminalDecisions.size > 4000) {
    terminalDecisions.delete(terminalDecisions.keys().next().value);
  }
}

export function approvalStateSnapshot() {
  return {
    type: "approval_state_snapshot",
    pending: [...pending.entries()].map(([toolCallId, entry]) => ({
      toolCallId,
      deadlineAt: entry.deadlineAt || null,
      timeoutMs: entry.timeoutMs || null,
      extensionId: entry.extensionId || null,
    })),
    terminal: [...terminalDecisions.entries()].map(([toolCallId, value]) => ({
      toolCallId,
      decisionId: value.decisionId || "",
      decision: value.decision || "deny",
      reason: value.reason || "",
      appliedAt: value.appliedAt || null,
    })),
  };
}

// Track the last user prompt per session for intent extraction.
// Populated by the llm_input hook, consumed when building approval_request.
export const sessionIntents = new Map(); // sessionId → intent string

// Execution identity of the OpenClaw process.  USER/LOGNAME are commonly
// absent in containers, while os.userInfo() still resolves the effective UID
// through /etc/passwd (for the official image this is `node`, uid 1000).
export const runtimeIdentity = (() => {
  try {
    const info = userInfo();
    return { principal: info.username || `uid:${info.uid}`, principalUid: info.uid, principalGid: info.gid };
  } catch {
    const uid = typeof process.getuid === "function" ? process.getuid() : null;
    const gid = typeof process.getgid === "function" ? process.getgid() : null;
    return { principal: uid == null ? "unknown" : `uid:${uid}`, principalUid: uid, principalGid: gid };
  }
})();

// ── Helper: broadcast a payload to all connected dashboards ──
export function broadcast(payload) {
  // JSON.stringify 对 BigInt/循环引用/toJSON 抛错等攻击性参数单独兜底:
  // 序列化失败视为"没有可送达的连接",由调用方 fail-closed 拒绝,绝不逃逸成放行。
  let str;
  try {
    str = JSON.stringify({ protocolVersion: 1, ...payload });
  } catch {
    return 0;
  }
  let sent = 0;
  for (const [connId, ws] of dashboards) {
    if (ws.readyState === ws.OPEN) {
      try {
        ws.send(str);
        sent++;
      } catch {
        dashboards.delete(connId);
        try { ws.close(); } catch {}
      }
    }
  }
  return sent;
}
