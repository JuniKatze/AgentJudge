import type { WsMessage, DataflowEdgeMsg, EventRuleMeta } from './types'

export interface LlmAnalysis {
  decision: string
  reason?: string
  reasoning?: string
  severity?: string
  confidence?: number
  reviewPriority?: string
  signals?: string[]
  policyAdjusted?: boolean
  watcherDecision?: string
}

export interface LlmUsage {
  input?: number
  output?: number
  cacheRead?: number
  cacheWrite?: number
  total?: number
}

export interface ToolEvent {
  kind: 'tool'
  toolCallId: string
  hostId: string
  hostName?: string
  groupId?: string
  groupName?: string
  principal?: string
  principalUid?: number
  principalGid?: number
  toolName: string
  toolKind?: string
  params?: unknown
  runId?: string
  agentId?: string
  sessionId?: string
  sessionReliable?: boolean
  sessionSource?: string
  intent?: string | null
  timestamp: string
  status: 'pending' | 'resolved'
  /** 事件级版本号(approval_states.version):旧消息不得覆盖新状态 */
  version?: number
  analysis?: LlmAnalysis
  decision?: string
  decisionReason?: string
  auto?: boolean
  decidedBy?: string
  adjusted?: boolean
  reviewPriority?: string
  guardHits?: number
  rule?: EventRuleMeta
  ruleHit?: string
  configVersion?: string
  ruleVersions?: string[]
  durationMs?: number
  deliveryAcknowledged?: boolean
  deliveryApplied?: boolean
  deliveryReason?: string
  escalated?: boolean
  reviewedBy?: string
  receivedAt?: number
  progress?: {
    sequence: number
    phase: string
    model: string
    iteration: number
    elapsedMs: number
    modelElapsedMs: number
    fallbackReason?: string
    lastHeartbeatAt: string
  }
  modelAttempts?: Array<{ model: string; elapsedMs: number; status?: string; reason?: string }>
  watcherDiagnosis?: { category?: string; summary?: string; queue_ms?: number }
  violation?: { kind: string; rule: string; skill: string; reason: string; evidence: string; action: string }
  createdAt: number
}

export interface ApiEvent {
  kind: 'api'
  runId: string
  hostId: string
  hostName?: string
  groupId?: string
  groupName?: string
  principal?: string
  sessionId?: string
  provider: string
  model: string
  systemPrompt?: string
  prompt?: string
  intent?: string
  historyMessageCount?: number
  tools?: string[]
  timestamp: string
  response?: string
  usage?: LlmUsage
  outcome?: string
  durationMs?: number
  ttftMs?: number
  reqBytes?: number
  resBytes?: number
  hiddenAlert?: string
  receivedAt?: number
  createdAt: number
}

export type EventItem = ToolEvent | ApiEvent

export interface EventState {
  items: EventItem[]
  toolCount: number
  apiCount: number
  statuses: Record<string, string>
  edges: DataflowEdgeMsg[]
}

export const initialState: EventState = { items: [], toolCount: 0, apiCount: 0, statuses: {}, edges: [] }

const MAX = 200
let seq = 0

/**
 * 版本防护:消息带 version 且低于条目当前 version 时视为过期的乱序/回放消息。
 * 任一侧缺 version(旧式消息或 /api/events 之前的投影)时放行,保持旧行为。
 */
function isStale(msgType: string, toolCallId: string, itemVersion?: number, msgVersion?: number): boolean {
  if (msgVersion === undefined || itemVersion === undefined || msgVersion >= itemVersion) return false
  console.debug(`[store] drop stale ${msgType} for ${toolCallId}: v${msgVersion} < v${itemVersion}`)
  return true
}

export function reduce(state: EventState, msg: WsMessage): EventState {
  switch (msg.type) {
    case 'host_status':
      return { ...state, statuses: { ...state.statuses, [msg.hostId]: msg.status } }

    case 'snapshot':
      // A reconnect snapshot is authoritative. Rebuilding from a clean event
      // state removes approvals that expired while this browser was offline.
      return msg.events.reduce(
        (s, e) => reduce(s, e),
        { ...initialState, statuses: state.statuses },
      )

    case 'dataflow_edge': {
      const key = `${msg.sessionId}|${msg.source_event.tool_call_id}|${msg.sink_event.tool_call_id}|${msg.rule}`
      if (state.edges.some((e) => `${e.sessionId}|${e.source_event.tool_call_id}|${e.sink_event.tool_call_id}|${e.rule}` === key)) return state
      return { ...state, edges: [...state.edges, msg] }
    }

    case 'skill_violation':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, violation: { kind: msg.kind, rule: msg.rule, skill: msg.skill, reason: msg.reason, evidence: msg.evidence, action: msg.action } }
            : it,
        ),
      }

    case 'approval_request': {
      if (state.items.some((it) => it.kind === 'tool' && it.toolCallId === msg.toolCallId)) {
        return state
      }
      const item: ToolEvent = {
        kind: 'tool',
        toolCallId: msg.toolCallId,
        hostId: msg.hostId,
        hostName: msg.hostName,
        groupId: msg.groupId,
        groupName: msg.groupName,
        principal: msg.principal,
        principalUid: msg.principalUid,
        principalGid: msg.principalGid,
        toolName: msg.toolName,
        params: msg.params,
        runId: msg.runId,
        sessionId: msg.sessionId,
        sessionReliable: msg.sessionReliable,
        sessionSource: msg.sessionSource,
        intent: msg.intent,
        configVersion: msg.configVersion,
        ruleVersions: msg.ruleVersions,
        timestamp: msg.timestamp || new Date().toISOString(),
        status: 'pending',
        version: msg.version,
        receivedAt: Date.now(),
        createdAt: ++seq,
      }
      return { ...state, items: [item, ...state.items].slice(0, MAX), toolCount: state.toolCount + 1 }
    }

    case 'approval_resolved':
      return {
        ...state,
        items: state.items.map((it) => {
          if (it.kind !== 'tool' || it.toolCallId !== msg.toolCallId) return it
          if (isStale(msg.type, msg.toolCallId, it.version, msg.version)) return it
          const analysis = msg.analysis
            ? { ...it.analysis, ...msg.analysis }
            : msg.watcherDecision
              ? { ...it.analysis, decision: it.analysis?.decision || msg.watcherDecision, watcherDecision: msg.watcherDecision, reviewPriority: msg.reviewPriority ?? it.analysis?.reviewPriority }
              : it.analysis
          return { ...it, version: msg.version ?? it.version, status: 'resolved', decision: msg.decision, decisionReason: msg.reason, decidedBy: msg.decidedBy, auto: msg.auto, adjusted: msg.adjusted, reviewPriority: msg.reviewPriority ?? it.reviewPriority, guardHits: msg.guardHits ?? it.guardHits, rule: msg.rule || it.rule, analysis, durationMs: msg.durationMs ?? Math.max(0, Date.now() - (it.receivedAt ?? Date.now())), deliveryAcknowledged: msg.deliveryAcknowledged, deliveryApplied: msg.deliveryApplied, deliveryReason: msg.deliveryReason, watcherDiagnosis: msg.watcherDiagnosis ?? it.watcherDiagnosis, modelAttempts: msg.modelAttempts?.length ? msg.modelAttempts : it.modelAttempts }
        }),
      }

    case 'approval_progress':
      return {
        ...state,
        items: state.items.map((it) => {
          if (it.kind !== 'tool' || it.toolCallId !== msg.toolCallId || it.status === 'resolved') return it
          if (isStale(msg.type, msg.toolCallId, it.version, msg.version)) return it
          if (it.progress && msg.sequence <= it.progress.sequence) return it
          const attempts = [...(it.modelAttempts || [])]
          if (msg.model) {
            const existing = attempts.findIndex((attempt) => attempt.model === msg.model)
            const next = { model: msg.model, elapsedMs: msg.modelElapsedMs, reason: msg.fallbackReason || undefined }
            if (existing >= 0) attempts[existing] = { ...attempts[existing], ...next }
            else attempts.push(next)
          }
          return {
            ...it,
            version: msg.version ?? it.version,
            progress: {
              sequence: msg.sequence,
              phase: msg.phase,
              model: msg.model,
              iteration: msg.iteration,
              elapsedMs: msg.elapsedMs,
              modelElapsedMs: msg.modelElapsedMs,
              fallbackReason: msg.fallbackReason,
              lastHeartbeatAt: msg.lastHeartbeatAt,
            },
            modelAttempts: attempts,
          }
        }),
      }

    case 'llm_input': {
      if (state.items.some((it) => it.kind === 'api' && it.runId === msg.runId && it.hostId === msg.hostId)) {
        return state
      }
      const item: ApiEvent = {
        kind: 'api',
        runId: msg.runId,
        hostId: msg.hostId,
        hostName: msg.hostName,
        groupId: msg.groupId,
        groupName: msg.groupName,
        principal: msg.principal,
        sessionId: msg.sessionId,
        provider: msg.provider,
        model: msg.model,
        prompt: msg.prompt,
        intent: msg.intent,
        timestamp: msg.timestamp || new Date().toISOString(),
        receivedAt: Date.now(),
        createdAt: ++seq,
      }
      return { ...state, items: [item, ...state.items].slice(0, MAX), apiCount: state.apiCount + 1 }
    }

    case 'model_call_ended':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'api' && it.runId === msg.runId && (!msg.hostId || it.hostId === msg.hostId)
            ? { ...it, outcome: msg.outcome, durationMs: msg.durationMs }
            : it,
        ),
      }

    case 'llm_output':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'api' && it.runId === msg.runId && (!msg.hostId || it.hostId === msg.hostId)
            ? { ...it, usage: msg.usage ? { input: msg.usage.input_tokens, output: msg.usage.output_tokens, total: msg.usage.input_tokens + msg.usage.output_tokens } : undefined }
            : it,
        ),
      }

    case 'coexist_warning':
      // Non-blocking exfil-chain warning — no state mutation needed (alerts come via API)
      return state

    case 'approval_conflict':
    case 'approval_error':
    case 'rule_shadow_match':
    case 'skill_synced':
    case 'skill_removed':
      // Notification-only messages; query-backed pages refresh independently.
      return state

    case 'approval_escalated':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, escalated: true }
            : it,
        ),
      }

    case 'approval_reviewed':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, reviewedBy: msg.reviewer }
            : it,
        ),
      }

    default:
      return state
  }
}
