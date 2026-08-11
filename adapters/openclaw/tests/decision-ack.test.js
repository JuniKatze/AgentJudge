import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";

import { registerApprovalHook } from "../approval.js";
import { registerDashboardConn } from "../dashboard-conn.js";
import {
  broadcast, dashboards, pending, state, terminalDecisions, wss,
} from "../state.js";

let dashboardRoute;

function connectDashboard() {
  const api = {
    logger: { info() {}, warn() {} },
    registerHttpRoute(value) { dashboardRoute = value; },
  };
  const ws = new EventEmitter();
  ws.OPEN = 1;
  ws.readyState = 1;
  ws.sent = [];
  ws.send = (payload) => ws.sent.push(JSON.parse(payload));

  const originalUpgrade = wss.handleUpgrade;
  wss.handleUpgrade = (_req, _socket, _head, callback) => callback(ws);
  registerDashboardConn(api);
  process.env.POINTER_AUTH_TOKEN = "test-token";
  dashboardRoute.handleUpgrade(
    { headers: { authorization: "Bearer test-token" } },
    {},
    null,
  );
  delete process.env.POINTER_AUTH_TOKEN;
  wss.handleUpgrade = originalUpgrade;
  return ws;
}

function approvalApi() {
  let hook;
  return {
    api: {
      on(name, handler) { if (name === "before_tool_call") hook = handler; },
      logger: { info() {}, warn() {}, error() {} },
    },
    getHook() { return hook; },
  };
}

test("C2: connection without matching token is rejected", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  let route;
  const api = { logger: { info() {}, warn() {} }, registerHttpRoute(value) { route = value; } };
  registerDashboardConn(api);
  let destroyed = 0;
  let written = "";
  const socket = {
    write(chunk) { written += chunk; },
    destroy() { destroyed += 1; },
  };
  const originalUpgrade = wss.handleUpgrade;
  wss.handleUpgrade = () => { throw new Error("must not upgrade"); };
  process.env.POINTER_AUTH_TOKEN = "secret";
  route.handleUpgrade({ headers: {} }, socket, null);
  delete process.env.POINTER_AUTH_TOKEN;
  wss.handleUpgrade = originalUpgrade;

  assert.equal(destroyed, 1);
  assert.match(written, /401/);
  assert.equal(dashboards.size, 0);
});

test("C1: broadcast with non-serializable params fails closed (returns 0)", () => {
  dashboards.clear();
  const ws = { OPEN: 1, readyState: 1, send() { throw new Error("must not send"); }, close() {} };
  dashboards.set(1, ws);
  assert.equal(broadcast({ type: "approval_request", params: { big: 10n } }), 0);
  dashboards.clear();
});

test("H-1: authToken from pluginConfig is honored; api.config top-level is ignored", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  let route;
  const api = {
    logger: { info() {}, warn() {} },
    pluginConfig: { authToken: "plugin-token" },
    config: { authToken: "legacy-token" }, // 主配置快照里的同名键不应被采用
    registerHttpRoute(value) { route = value; },
  };
  const ws = new EventEmitter();
  ws.OPEN = 1;
  ws.readyState = 1;
  ws.send = () => {};
  const originalUpgrade = wss.handleUpgrade;
  wss.handleUpgrade = (_req, _socket, _head, callback) => callback(ws);
  registerDashboardConn(api);

  // 回归防护:api.config 顶层不提供插件 authToken → 401 拒绝。
  let destroyed = 0;
  route.handleUpgrade(
    { headers: { authorization: "Bearer legacy-token" } },
    { write() {}, destroy() { destroyed += 1; } },
    null,
  );
  assert.equal(destroyed, 1);
  assert.equal(dashboards.size, 0);

  // pluginConfig.authToken 生效 → 连接成功。
  route.handleUpgrade(
    { headers: { authorization: "Bearer plugin-token" } },
    {},
    null,
  );
  assert.equal(dashboards.size, 1);

  for (const entry of dashboards.values()) entry.emit("close");
  dashboards.clear();
  terminalDecisions.clear();
  state.registered = false;
  wss.handleUpgrade = originalUpgrade;
});

test("terminal outcome is idempotent across ACK loss and new decision IDs", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  const ws = connectDashboard();
  let result;
  const timer = setTimeout(() => {}, 10_000);
  pending.set("call-1", { timer, resolve(value) { result = value; } });

  ws.emit("message", Buffer.from(JSON.stringify({
    type: "approval_decision", decisionId: "decision-1",
    toolCallId: "call-1", decision: "deny",
  })));
  assert.deepEqual(result, { allowed: false, reason: null });
  assert.equal(ws.sent.at(-1).applied, true);
  assert.equal(ws.sent.at(-1).replay, false);

  ws.emit("message", Buffer.from(JSON.stringify({
    type: "approval_decision", decisionId: "decision-after-restart",
    toolCallId: "call-1", decision: "deny",
  })));
  assert.equal(ws.sent.at(-1).applied, true);
  assert.equal(ws.sent.at(-1).replay, true);
  assert.equal(ws.sent.at(-1).conflict, false);

  ws.emit("message", Buffer.from(JSON.stringify({
    type: "approval_decision", decisionId: "conflicting-allow",
    toolCallId: "call-1", decision: "allow",
  })));
  assert.equal(ws.sent.at(-1).applied, false);
  assert.equal(ws.sent.at(-1).conflict, true);

  ws.emit("close");
  dashboards.clear();
  terminalDecisions.clear();
  state.registered = false;
});

test("user cancellation is a terminal deny and rejects a late allow", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  const ws = connectDashboard();
  let result;
  const timer = setTimeout(() => {}, 10_000);
  pending.set("call-cancel", {
    timer,
    leaseId: "lease-cancel",
    resolve(value) { result = value; },
  });

  ws.emit("message", Buffer.from(JSON.stringify({
    type: "approval_cancel", decisionId: "cancel-1",
    toolCallId: "call-cancel", leaseId: "lease-cancel",
    reason: "operator cancelled",
  })));
  assert.deepEqual(result, { allowed: false, reason: "operator cancelled" });
  assert.equal(pending.has("call-cancel"), false);
  assert.equal(terminalDecisions.get("call-cancel").decision, "deny");

  ws.emit("message", Buffer.from(JSON.stringify({
    type: "approval_decision", decisionId: "late-allow",
    toolCallId: "call-cancel", decision: "allow",
  })));
  assert.equal(ws.sent.at(-1).applied, false);
  assert.equal(ws.sent.at(-1).conflict, true);
  assert.equal(ws.sent.at(-1).terminalDecision, "deny");

  ws.emit("close");
  dashboards.clear();
  terminalDecisions.clear();
  state.registered = false;
});

test("five minutes of healthy progress never expires the Pointer lease", {
  skip: process.env.POINTER_FIVE_MINUTE_ACCEPTANCE !== "1",
  timeout: 330_000,
}, async () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  const ws = connectDashboard();
  const harness = approvalApi();
  registerApprovalHook(harness.api);
  const decision = harness.getHook()({
    toolCallId: "call-five-minutes", toolName: "exec",
    params: { command: "true" }, context: { sessionId: "session-five-minutes" },
  });
  const request = ws.sent.find((message) => (
    message.type === "approval_request"
    && message.toolCallId === "call-five-minutes"
  ));
  assert.ok(request?.leaseId);

  const started = Date.now();
  let sequence = 0;
  while (Date.now() - started < 300_000) {
    await new Promise((resolve) => setTimeout(resolve, 5_000));
    sequence += 1;
    ws.emit("message", Buffer.from(JSON.stringify({
      type: "approval_progress", toolCallId: "call-five-minutes",
      leaseId: request.leaseId, sequence,
      phase: "watcher_reasoning", model: "primary", iteration: 3,
      elapsedMs: Date.now() - started,
    })));
    assert.equal(pending.has("call-five-minutes"), true);
  }
  assert.ok(Date.now() - started >= 300_000);
  assert.ok(sequence >= 60);

  ws.emit("message", Buffer.from(JSON.stringify({
    type: "approval_decision", decisionId: "five-minute-decision",
    toolCallId: "call-five-minutes", decision: "allow",
    reason: "healthy completion",
  })));
  assert.deepEqual(await decision, {});
  assert.equal(ws.sent.at(-1).applied, true);

  ws.emit("close");
  dashboards.clear();
  terminalDecisions.clear();
  state.registered = false;
});

test("reconnect snapshot reports the current renewable lease and terminal calls", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  const entry = {
    resolve() {}, expire() {}, timer: setTimeout(() => {}, 30_000),
    leaseId: "lease-1", leaseSequence: 4,
    lastRenewedAt: new Date().toISOString(), progress: { phase: "watcher_reasoning" },
    renew(progress) {
      clearTimeout(this.timer);
      this.progress = progress;
      this.lastRenewedAt = new Date().toISOString();
      this.timer = setTimeout(() => {}, 30_000);
    },
  };
  pending.set("call-pending", entry);
  terminalDecisions.set("call-closed", {
    decisionId: "decision-closed", decision: "deny", reason: "closed",
    appliedAt: new Date().toISOString(),
  });

  const first = connectDashboard();
  const snapshot = first.sent.find((message) => message.type === "approval_state_snapshot");
  assert.equal(snapshot.pending[0].toolCallId, "call-pending");
  assert.equal(snapshot.pending[0].leaseId, "lease-1");
  assert.equal(snapshot.pending[0].leaseSequence, 4);
  assert.equal(snapshot.terminal[0].toolCallId, "call-closed");

  first.emit("close");
  assert.equal(pending.has("call-pending"), true);
  assert.equal(entry.leaseId, "lease-1");

  const second = connectDashboard();
  second.emit("message", Buffer.from(JSON.stringify({
    type: "approval_progress", toolCallId: "call-pending",
    leaseId: "lease-1", sequence: 5,
    phase: "watcher_reasoning", model: "primary", iteration: 3,
    elapsedMs: 25_000,
  })));
  assert.equal(pending.has("call-pending"), true);
  assert.equal(entry.leaseSequence, 5);
  second.emit("close");

  clearTimeout(entry.timer);
  pending.clear();
  dashboards.clear();
  terminalDecisions.clear();
  state.registered = false;
});

test("broadcast isolates a socket send failure", () => {
  dashboards.clear();
  const broken = { OPEN: 1, readyState: 1, send() { throw new Error("closed"); }, close() {} };
  const sent = [];
  const healthy = { OPEN: 1, readyState: 1, send(value) { sent.push(JSON.parse(value)); } };
  dashboards.set(1, broken);
  dashboards.set(2, healthy);
  assert.equal(broadcast({ type: "test_event" }), 1);
  assert.equal(sent[0].type, "test_event");
  assert.equal(dashboards.has(1), false);
  dashboards.clear();
});
