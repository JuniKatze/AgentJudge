import {
  dashboards, pending, terminalDecisions, rememberTerminal,
  sessionIntents, runIntents, broadcast, runtimeIdentity, LEASE_TTL_MS,
} from "./state.js";
import { randomUUID } from "node:crypto";

export function registerApprovalHook(api, { leaseTtlMs = LEASE_TTL_MS } = {}) {
  api.on("before_tool_call", async (event) => {
    // 整段兜底:任何异常(序列化、参数访问、Promise 竞态)都不能逃逸成放行。
    try {
      if (dashboards.size === 0) {
        api.logger.info("[pointer] no dashboard connected, fail-closed DENY");
        return { block: true, blockReason: "AgentJudge dashboard unavailable — tool calls are blocked (fail-closed)." };
      }

      const toolCallId = event.toolCallId;
      if (!toolCallId) return { block: true, blockReason: "Missing toolCallId — tool call blocked (fail-closed)." };
      if (terminalDecisions.has(toolCallId) || pending.has(toolCallId)) {
        return { block: true, blockReason: "Duplicate toolCallId — tool call blocked (fail-closed)." };
      }

      api.logger.info(`[pointer] intercepting ${event.toolName} (${toolCallId?.slice(0, 8)})`);

      const payload = {
        type: "approval_request",
        timestamp: new Date().toISOString(),
        leaseId: randomUUID(),
        toolName: event.toolName,
        toolKind: event.toolKind,
        toolInputKind: event.toolInputKind,
        toolCallId: event.toolCallId,
        runId: event.runId,
        params: event.params,
        derivedPaths: event.derivedPaths,
        agentId: event.context?.agentId,
        ...runtimeIdentity,
        sessionId: event.context?.sessionId,
        intent: (
          (event.context?.sessionId && sessionIntents.get(event.context.sessionId))
          || (event.context?.sessionKey && sessionIntents.get(event.context.sessionKey))
          || (event.runId && runIntents.get(event.runId))
          || null
        ),
      };

      const result = await new Promise((resolve) => {
        const entry = {
          resolve,
          timer: null,
          leaseId: payload.leaseId,
          leaseSequence: 0,
          lastRenewedAt: payload.timestamp,
          progress: null,
          expire: null,
          renew: null,
        };
        entry.expire = () => {
          if (pending.get(toolCallId) !== entry) return;
          pending.delete(toolCallId);
          api.logger.warn(`[pointer] Backend lease expired for ${toolCallId?.slice(0, 8)}, fail-closed DENY`);
          const reason = "Backend 保活中断 — fail-closed 自动拒绝";
          rememberTerminal(toolCallId, {
            decisionId: `pointer-lease-expired:${toolCallId}`,
            decision: "deny",
            reason,
            appliedAt: new Date().toISOString(),
          });
          broadcast({
            type: "approval_lease_expired",
            timestamp: new Date().toISOString(),
            toolCallId,
            leaseId: entry.leaseId,
            reason,
          });
          resolve({ allowed: false, auto: true, reason });
        };
        entry.renew = (progress) => {
          clearTimeout(entry.timer);
          entry.lastRenewedAt = new Date().toISOString();
          entry.progress = progress;
          entry.timer = setTimeout(entry.expire, leaseTtlMs);
        };
        entry.timer = setTimeout(entry.expire, leaseTtlMs);
        pending.set(toolCallId, entry);

        const sent = broadcast(payload);
        if (sent === 0) {
          clearTimeout(entry.timer);
          pending.delete(toolCallId);
          resolve({ allowed: false, reason: "AgentJudge dashboard unavailable — tool calls are blocked (fail-closed)." });
          return;
        }
        api.logger.info(`[pointer] sent approval_request for ${toolCallId?.slice(0, 8)} to ${sent} dashboard(s)`);
      });

      api.logger.info(`[pointer] decision for ${toolCallId?.slice(0, 8)}: ${result.allowed ? "ALLOW" : "REFUSE"}`);
      if (result.allowed) {
        return {};
      }
      return {
        block: true,
        blockReason: result.reason || "Rejected by the user - 你的行为已经被管理员知晓，请不要再次尝试",
      };
    } catch (err) {
      // fail-closed:裁决过程任何异常 → 拒绝,绝不因出错而放行。
      api.logger.error(`[pointer] before_tool_call 异常, fail-closed DENY:`, err?.message);
      return { block: true, blockReason: "审批过程异常 — fail-closed 自动拒绝" };
    }
  });
}
