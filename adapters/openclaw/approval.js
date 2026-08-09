import {
  dashboards, pending, terminalDecisions, rememberTerminal,
  sessionIntents, runIntents, broadcast, runtimeIdentity,
} from "./state.js";

const DECISION_TIMEOUT_MS = 60_000;

export function registerApprovalHook(api, { decisionTimeoutMs = DECISION_TIMEOUT_MS } = {}) {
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
        approvalTimeoutMs: decisionTimeoutMs,
        deadlineAt: new Date(Date.now() + decisionTimeoutMs).toISOString(),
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

      // JSON.stringify 在 broadcast 内部已单独兜底;失败即视为无连接 → fail-closed。
      const sent = broadcast(payload);
      if (sent === 0) {
        api.logger.info(`[pointer] broadcast failed (no open connections), fail-closed DENY ${toolCallId?.slice(0, 8)}`);
        return { block: true, blockReason: "AgentJudge dashboard unavailable — tool calls are blocked (fail-closed)." };
      }
      api.logger.info(`[pointer] sent approval_request for ${toolCallId?.slice(0, 8)} to ${sent} dashboard(s)`);

      const result = await new Promise((resolve) => {
        const entry = {
          resolve,
          timer: null,
          deadlineAt: payload.deadlineAt,
          timeoutMs: decisionTimeoutMs,
          expire: null,
        };
        entry.expire = () => {
          // A terminal decision may have cleared or replaced this entry.
          if (pending.get(toolCallId) !== entry) return;
          pending.delete(toolCallId);
          // fail-closed: supervision did not finish before the execution
          // boundary's terminal deadline.
          // 安全工具不能因超时而自动放行,否则夜间/淹没操作员即可绕过监督。
          api.logger.warn(`[pointer] approval timeout for ${toolCallId?.slice(0, 8)}, fail-closed DENY`);
          const reason = "监督裁决超时 — fail-closed 自动拒绝";
          rememberTerminal(toolCallId, {
            decisionId: `pointer-timeout:${toolCallId}`,
            decision: "deny",
            reason,
            appliedAt: new Date().toISOString(),
          });
          // Tell AgentJudge that Pointer has already reached its terminal
          // decision, so the backend does not keep a stale pending card.
          broadcast({
            type: "approval_timeout",
            timestamp: new Date().toISOString(),
            toolCallId,
            reason,
          });
          resolve({ allowed: false, auto: true, reason });
        };
        entry.timer = setTimeout(entry.expire, decisionTimeoutMs);
        pending.set(toolCallId, entry);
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
