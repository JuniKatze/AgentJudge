import {
  state, dashboards, pending, terminalDecisions, rememberTerminal,
  approvalStateSnapshot, wss,
} from "./state.js";
import { startSkillSync } from "./skill-sync.js";

// ── Register /pointer route on the Gateway (first-call only) ──────
// register() is called once per plugin context (HTTP server + agent runtime).
// The HTTP route must only be registered once; hooks are registered every
// call so they fire in both contexts, sharing module-scoped state.
export function registerDashboardConn(api) {
  if (!state.registered) {
    state.registered = true;
    api.registerHttpRoute({
      path: "/pointer",
      auth: "plugin",
      handler: (_req, res) => {
        res.writeHead(426, { "Content-Type": "text/plain" });
        res.end("This endpoint only accepts WebSocket connections.");
        return true;
      },
      handleUpgrade: (req, socket, head) => {
        // 只接受携带正确 Bearer token 的合法 Backend 连接。
        // token 来源:插件专属配置 pluginConfig.authToken(plugins.entries.pointer.config),
        // 或环境变量 POINTER_AUTH_TOKEN。api.config 是主配置快照,不含插件 config 段。
        const expectedToken = (
          (api.pluginConfig && api.pluginConfig.authToken)
          || process.env.POINTER_AUTH_TOKEN
          || ""
        ).trim();
        const header = String(req.headers.authorization || "");
        if (!expectedToken || header !== `Bearer ${expectedToken}`) {
          api.logger.warn("[pointer] dashboard connection rejected: missing/invalid auth token");
          socket.write(
            "HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n"
          );
          socket.destroy();
          return;
        }
        wss.handleUpgrade(req, socket, head, (ws) => {
          const connId = ++state.nextConnId;
          dashboards.set(connId, ws);
          api.logger.info(`[pointer] dashboard #${connId} connected`);

          ws.on("error", (err) => {
            api.logger.warn("[pointer] dashboard socket error: " + (err?.message || err));
          });

          // 连接后发送完整清单，并持续增量发现新增、修改和删除的 Skill。
          let stopSkillSync = () => {};
          try { stopSkillSync = startSkillSync(api, ws); }
          catch (e) { api.logger.warn(`[pointer] skill_sync 异常: ${e?.message}`); }

          try {
            ws.send(JSON.stringify({ protocolVersion: 1, ...approvalStateSnapshot() }));
          } catch (e) {
            api.logger.warn(`[pointer] approval state snapshot failed: ${e?.message}`);
          }

          ws.on("message", (data) => {
            let msg;
            try { msg = JSON.parse(data.toString()); } catch { return; }
            if (!msg || typeof msg !== "object") return;
            if (msg.type === "approval_progress" && msg.toolCallId) {
              const entry = pending.get(msg.toolCallId);
              const sequence = Number(msg.sequence);
              if (
                entry
                && msg.leaseId === entry.leaseId
                && Number.isInteger(sequence)
                && sequence > entry.leaseSequence
              ) {
                entry.leaseSequence = sequence;
                entry.renew({
                  phase: msg.phase || "evaluating",
                  model: msg.model || "",
                  iteration: Number(msg.iteration) || 0,
                  elapsedMs: Number(msg.elapsedMs) || 0,
                  fallbackReason: msg.fallbackReason || "",
                  modelElapsedMs: Number(msg.modelElapsedMs) || 0,
                });
              }
              return;
            }
            if (msg.type === "approval_cancel" && msg.toolCallId) {
              const entry = pending.get(msg.toolCallId);
              if (!entry || (msg.leaseId && msg.leaseId !== entry.leaseId)) return;
              clearTimeout(entry.timer);
              pending.delete(msg.toolCallId);
              const reason = msg.reason || "用户取消了 Watcher 研判";
              rememberTerminal(msg.toolCallId, {
                decisionId: msg.decisionId || `pointer-cancel:${msg.toolCallId}`,
                decision: "deny", reason, appliedAt: new Date().toISOString(),
              });
              entry.resolve({ allowed: false, reason });
              return;
            }
            if (msg.type === "approval_decision" && msg.toolCallId) {
              const decisionId = String(msg.decisionId || `legacy:${msg.toolCallId}:${msg.decision}`);
              const entry = pending.get(msg.toolCallId);
              const terminal = terminalDecisions.get(msg.toolCallId);
              api.logger.info(
                `[pointer] approval_decision: ${msg.decision} for ${msg.toolCallId?.slice(0, 8)} (found=${!!entry})`
              );
              let ack;
              if (terminal) {
                const requestedDecision = msg.decision === "allow" ? "allow" : "deny";
                // Idempotency is defined by the terminal outcome, not only by
                // a transport attempt ID.  This lets Backend safely replay the
                // same outcome after an ACK loss or restart without executing
                // the tool twice.  A different outcome remains a conflict.
                const same = terminal.decision === requestedDecision;
                ack = {
                  type: "approval_decision_ack", decisionId, toolCallId: msg.toolCallId,
                  applied: same, replay: same, conflict: !same,
                  terminalDecision: terminal.decision,
                  reason: same ? terminal.reason : "Tool call already has a different terminal decision",
                };
              } else if (entry) {
                clearTimeout(entry.timer);
                pending.delete(msg.toolCallId);
                const applied = {
                  decisionId,
                  decision: msg.decision === "allow" ? "allow" : "deny",
                  reason: msg.reason || null,
                  appliedAt: new Date().toISOString(),
                };
                rememberTerminal(msg.toolCallId, applied);
                ack = {
                  type: "approval_decision_ack", decisionId, toolCallId: msg.toolCallId,
                  applied: true, replay: false, conflict: false,
                  terminalDecision: applied.decision,
                };
                entry.resolve({
                  allowed: applied.decision === "allow",
                  reason: msg.reason || null,
                });
              } else {
                ack = {
                  type: "approval_decision_ack", decisionId, toolCallId: msg.toolCallId,
                  applied: false, replay: false, conflict: false,
                  reason: "Tool call is not pending",
                };
              }
              try { ws.send(JSON.stringify({ protocolVersion: 1, ...ack })); } catch {}
            }
          });

          ws.on("close", () => {
            stopSkillSync();
            api.logger.info(`[pointer] dashboard #${connId} disconnected`);
            dashboards.delete(connId);
            // Do not create a new terminal result merely because the Backend
            // transport flickered. Existing analysis/operator timers remain the
            // fail-closed boundary and a reconnect can reconcile them safely.
          });
        });
        return true;
      },
    });
  } // end if (!registered)
}
