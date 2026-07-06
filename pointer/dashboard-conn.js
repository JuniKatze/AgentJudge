import { state, dashboards, pending, wss } from "./state.js";
import { sendSkillSync } from "./skill-sync.js";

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
        wss.handleUpgrade(req, socket, head, (ws) => {
          const connId = ++state.nextConnId;
          dashboards.set(connId, ws);
          api.logger.info(`[pointer] dashboard #${connId} connected`);

          // 连上即把本机所有 skill 同步给该 dashboard,由其做静态体检 + 抽契约。
          try { sendSkillSync(api, ws); } catch (e) { api.logger.warn(`[pointer] skill_sync 异常: ${e?.message}`); }

          ws.on("message", (data) => {
            let msg;
            try { msg = JSON.parse(data.toString()); } catch { return; }
            if (msg.type === "approval_decision" && msg.toolCallId) {
              const entry = pending.get(msg.toolCallId);
              api.logger.info(
                `[pointer] approval_decision: ${msg.decision} for ${msg.toolCallId?.slice(0, 8)} (found=${!!entry})`
              );
              if (entry) {
                clearTimeout(entry.timer);
                pending.delete(msg.toolCallId);
                entry.resolve({
                  allowed: msg.decision === "allow",
                  reason: msg.reason || null,
                });
              }
            }
          });

          ws.on("close", () => {
            api.logger.info(`[pointer] dashboard #${connId} disconnected`);
            dashboards.delete(connId);
            if (dashboards.size === 0) {
              for (const [id, entry] of pending) {
                clearTimeout(entry.timer);
                // fail-closed: deny pending calls once no dashboards remain
                entry.resolve({ allowed: false, auto: true, reason: "All dashboards disconnected — fail-closed deny." });
                pending.delete(id);
              }
            }
          });
        });
        return true;
      },
    });
  } // end if (!registered)
}
