import { WebSocketServer } from "ws";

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
export const pending = new Map();    // toolCallId → { resolve, reject, timer }
export const wss = new WebSocketServer({ noServer: true });

// Track the last user prompt per session for intent extraction.
// Populated by the llm_input hook, consumed when building approval_request.
export const sessionIntents = new Map(); // sessionId → intent string

// ── Helper: broadcast a payload to all connected dashboards ──
export function broadcast(payload) {
  const str = JSON.stringify(payload);
  let sent = 0;
  for (const [, ws] of dashboards) {
    if (ws.readyState === ws.OPEN) {
      ws.send(str);
      sent++;
    }
  }
  return sent;
}
