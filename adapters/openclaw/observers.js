import { dashboards, sessionIntents, runIntents, broadcast, runtimeIdentity } from "./state.js";

// ── API call observation (fire-and-forget) ──
export function registerObservers(api) {
  api.on("llm_input", async (event, ctx) => {
    // Track the user's last prompt as session intent
    const sid = event.sessionId || ctx?.sessionId || "";
    const prompt = String(event.prompt || "").slice(0, 500);
    if (sid && prompt) {
      if (sessionIntents.size >= 2000) {
        const oldest = sessionIntents.keys().next().value;
        sessionIntents.delete(oldest);
      }
      sessionIntents.set(sid, prompt);
    }
    if (event.runId && prompt) {
      if (runIntents.size >= 4000) {
        const oldest = runIntents.keys().next().value;
        runIntents.delete(oldest);
      }
      runIntents.set(event.runId, prompt);
    }

    if (dashboards.size === 0) return;
    api.logger.info(`[pointer] llm_input ${event.provider}/${event.model} run=${event.runId?.slice(0, 8)}`);
    broadcast({
      type: "llm_input",
      timestamp: new Date().toISOString(),
      runId: event.runId,
      sessionId: event.sessionId,
      provider: event.provider,
      model: event.model,
      systemPrompt: event.systemPrompt,
      prompt: event.prompt,
      intent: prompt,
      historyMessageCount: Array.isArray(event.historyMessages) ? event.historyMessages.length : 0,
      tools: event.tools,
      imagesCount: event.imagesCount,
      ...runtimeIdentity,
    });
  });

  api.on("llm_output", async (event) => {
    if (dashboards.size === 0) return;
    api.logger.info(`[pointer] llm_output ${event.provider}/${event.model} run=${event.runId?.slice(0, 8)} tokens=${event.usage?.total}`);
    broadcast({
      type: "llm_output",
      timestamp: new Date().toISOString(),
      runId: event.runId,
      sessionId: event.sessionId,
      provider: event.provider,
      model: event.model,
      resolvedRef: event.resolvedRef,
      harnessId: event.harnessId,
      assistantTexts: event.assistantTexts,
      usage: event.usage,
      ...runtimeIdentity,
    });
  });

  api.on("model_call_ended", async (event) => {
    if (dashboards.size === 0) return;
    api.logger.info(`[pointer] model_call_ended ${event.provider}/${event.model} outcome=${event.outcome} duration=${event.durationMs}ms`);
    broadcast({
      type: "model_call_ended",
      timestamp: new Date().toISOString(),
      runId: event.runId,
      callId: event.callId,
      provider: event.provider,
      model: event.model,
      outcome: event.outcome,
      durationMs: event.durationMs,
      timeToFirstByteMs: event.timeToFirstByteMs,
      requestPayloadBytes: event.requestPayloadBytes,
      responseStreamBytes: event.responseStreamBytes,
      ...runtimeIdentity,
    });
  });
}
