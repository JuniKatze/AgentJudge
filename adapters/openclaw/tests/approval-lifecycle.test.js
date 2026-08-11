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
  registerApprovalHook(harness.api, { leaseTtlMs: 50 });
  const result = await harness.getHook()({
    toolCallId: "offline-call", toolName: "exec", params: { command: "ls" },
    context: { sessionId: "session-1" },
  });
  assert.equal(result.block, true);
  assert.match(result.blockReason, /unavailable/);
  assert.equal(pending.size, 0);
});

test("approval hook denies when the Backend liveness lease expires", async () => {
  resetState();
  const messages = [];
  dashboards.set(1, {
    OPEN: 1, readyState: 1,
    send(payload) { messages.push(JSON.parse(payload)); },
  });
  const harness = approvalApi();
  registerApprovalHook(harness.api, { leaseTtlMs: 25 });
  const pendingResult = harness.getHook()({
    toolCallId: "timeout-call", toolName: "exec", params: { command: "date" },
    context: { sessionId: "session-2" },
  });
  dashboards.clear(); // Backend transport drops and does not return within the lease grace.
  const result = await pendingResult;
  assert.equal(result.block, true);
  assert.match(result.blockReason, /Backend 保活中断/);
  assert.equal(pending.has("timeout-call"), false);
  assert.equal(terminalDecisions.get("timeout-call").decision, "deny");
  assert.equal(messages.some((message) => message.type === "approval_request"), true);
  assert.equal(messages.some((message) => message.type === "approval_lease_expired"), false);
  resetState();
});

test("renewed Backend lease allows reasoning across many lease periods", async () => {
  resetState();
  dashboards.set(1, { OPEN: 1, readyState: 1, send() {} });
  const harness = approvalApi();
  registerApprovalHook(harness.api, { leaseTtlMs: 25 });
  const decision = harness.getHook()({
    toolCallId: "long-call", toolName: "exec", params: { command: "date" },
    context: { sessionId: "session-long" },
  });

  for (let sequence = 1; sequence <= 5; sequence++) {
    await new Promise((resolve) => setTimeout(resolve, 15));
    const entry = pending.get("long-call");
    assert.ok(entry);
    entry.leaseSequence = sequence;
    entry.renew({ phase: "watcher_reasoning", iteration: sequence });
  }

  const entry = pending.get("long-call");
  clearTimeout(entry.timer);
  pending.delete("long-call");
  entry.resolve({ allowed: true });
  assert.deepEqual(await decision, {});
  assert.equal(terminalDecisions.has("long-call"), false);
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
