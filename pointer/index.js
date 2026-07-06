import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { registerDashboardConn } from "./dashboard-conn.js";
import { registerObservers } from "./observers.js";
import { registerApprovalHook } from "./approval.js";
import { registerLifecycle } from "./lifecycle.js";

export default definePluginEntry({
  id: "pointer",
  name: "Pointer",
  description: "Intercepts tool calls for approval and observes LLM API calls for monitoring via a dashboard",

  register(api) {
    const approvalTimeoutMs = api.pluginConfig?.approvalTimeoutMs || 120_000;

    // Register the /pointer HTTP route (guarded to run only once across contexts).
    registerDashboardConn(api);

    // Register hooks on every register() call so they fire in both the HTTP
    // server and agent runtime contexts, sharing module-scoped state.
    registerObservers(api);
    registerApprovalHook(api, { approvalTimeoutMs });
    registerLifecycle(api);
  },
});
