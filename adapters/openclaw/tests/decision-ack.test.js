import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import test from "node:test";

import { registerDashboardConn } from "../dashboard-conn.js";
import {
  broadcast, dashboards, pending, state, terminalDecisions, wss,
} from "../state.js";

function connectDashboard() {
  let route;
  const api = {
    logger: { info() {}, warn() {} },
    registerHttpRoute(value) { route = value; },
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
  route.handleUpgrade(
    { headers: { authorization: "Bearer test-token" } },
    {},
    null,
  );
  delete process.env.POINTER_AUTH_TOKEN;
  wss.handleUpgrade = originalUpgrade;
  return ws;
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

test("operator window replaces the short timer and retries are idempotent", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  const ws = connectDashboard();
  const entry = {
    resolve() {},
    expire() {},
    timer: setTimeout(() => {}, 10_000),
    extensionId: null,
    deadlineAt: new Date(Date.now() + 10_000).toISOString(),
  };
  pending.set("call-window", entry);

  const request = {
    type: "approval_window", extensionId: "window-1",
    toolCallId: "call-window", timeoutMs: 60_000,
  };
  ws.emit("message", Buffer.from(JSON.stringify(request)));
  const firstTimer = entry.timer;
  const firstDeadline = entry.deadlineAt;
  assert.equal(ws.sent.at(-1).type, "approval_window_ack");
  assert.equal(ws.sent.at(-1).applied, true);
  assert.equal(ws.sent.at(-1).timeoutMs, 60_000);

  ws.emit("message", Buffer.from(JSON.stringify(request)));
  assert.equal(entry.timer, firstTimer);
  assert.equal(entry.deadlineAt, firstDeadline);
  assert.equal(ws.sent.at(-1).applied, true);

  clearTimeout(entry.timer);
  pending.delete("call-window");
  ws.emit("close");
  dashboards.clear();
  terminalDecisions.clear();
  state.registered = false;
});

test("reconnect snapshot reports pending and terminal calls without extending deadlines", () => {
  dashboards.clear();
  pending.clear();
  terminalDecisions.clear();
  state.registered = false;

  const deadlineAt = new Date(Date.now() + 30_000).toISOString();
  const entry = {
    resolve() {}, expire() {}, timer: setTimeout(() => {}, 30_000),
    extensionId: "window-recovery", timeoutMs: 30_000, deadlineAt,
  };
  pending.set("call-pending", entry);
  terminalDecisions.set("call-closed", {
    decisionId: "decision-closed", decision: "deny", reason: "closed",
    appliedAt: new Date().toISOString(),
  });

  const first = connectDashboard();
  const snapshot = first.sent.find((message) => message.type === "approval_state_snapshot");
  assert.equal(snapshot.pending[0].toolCallId, "call-pending");
  assert.equal(snapshot.pending[0].deadlineAt, deadlineAt);
  assert.equal(snapshot.terminal[0].toolCallId, "call-closed");

  first.emit("close");
  assert.equal(pending.has("call-pending"), true);
  assert.equal(entry.deadlineAt, deadlineAt);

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
