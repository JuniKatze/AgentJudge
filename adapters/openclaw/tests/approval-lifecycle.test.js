import assert from "node:assert/strict";
import test from "node:test";

import { registerApprovalHook } from "../approval.js";
import { registerLifecycle } from "../lifecycle.js";
import { dashboards, pending, terminalDecisions } from "../state.js";

function resetState() {
  for (const entry of pending.values()) clearTimeout(entry.timer);
  pending.clear();
  dashboards.clear();
  terminalDecisions.clear();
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

test("approval hook denies immediately when no Backend is connected", async () => {
  resetState();
  const harness = approvalApi();
  registerApprovalHook(harness.api, { decisionTimeoutMs: 50 });
  const result = await harness.getHook()({
    toolCallId: "offline-call", toolName: "exec", params: { command: "ls" },
    context: { sessionId: "session-1" },
  });
  assert.equal(result.block, true);
  assert.match(result.blockReason, /unavailable/);
  assert.equal(pending.size, 0);
});

test("approval hook timeout records a terminal deny and clears pending state", async () => {
  resetState();
  const messages = [];
  dashboards.set(1, {
    OPEN: 1, readyState: 1,
    send(payload) { messages.push(JSON.parse(payload)); },
  });
  const harness = approvalApi();
  registerApprovalHook(harness.api, { decisionTimeoutMs: 25 });
  const result = await harness.getHook()({
    toolCallId: "timeout-call", toolName: "exec", params: { command: "date" },
    context: { sessionId: "session-2" },
  });
  assert.equal(result.block, true);
  assert.match(result.blockReason, /监督裁决超时/);
  assert.equal(pending.has("timeout-call"), false);
  assert.equal(terminalDecisions.get("timeout-call").decision, "deny");
  assert.equal(messages.some((message) => message.type === "approval_request"), true);
  assert.equal(messages.some((message) => message.type === "approval_timeout"), true);
  resetState();
});

test("runtime cleanup denies pending calls, clears timers, and closes sockets", async () => {
  resetState();
  let cleanup;
  let resolved;
  let closed = false;
  const timer = setTimeout(() => {}, 10_000);
  pending.set("cleanup-call", {
    timer,
    resolve(value) { resolved = value; },
  });
  dashboards.set(1, { close() { closed = true; } });
  registerLifecycle({
    lifecycle: { registerRuntimeLifecycle(value) { cleanup = value.onCleanup; } },
  });

  await cleanup();
  assert.equal(resolved.allowed, false);
  assert.match(resolved.reason, /运行时清理/);
  assert.equal(terminalDecisions.get("cleanup-call").decision, "deny");
  assert.equal(pending.size, 0);
  assert.equal(dashboards.size, 0);
  assert.equal(closed, true);
  resetState();
});
