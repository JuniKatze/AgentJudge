import { dashboards, pending, rememberTerminal } from "./state.js";

export function registerLifecycle(api) {
  api.lifecycle?.registerRuntimeLifecycle?.({
    id: "pointer-cleanup",
    async onCleanup() {
      for (const [id, entry] of pending) {
        clearTimeout(entry.timer);
        // fail-closed:关停/重载时把挂起调用一律拒绝,绝不趁清理之机自动放行。
        const reason = "运行时清理 — fail-closed 自动拒绝";
        rememberTerminal(id, {
          decisionId: `pointer-cleanup:${id}`, decision: "deny", reason,
          appliedAt: new Date().toISOString(),
        });
        entry.resolve({ allowed: false, auto: true, reason });
      }
      pending.clear();
      for (const [, ws] of dashboards) {
        try { ws.close(); } catch {}
      }
      dashboards.clear();
    },
  });
}
