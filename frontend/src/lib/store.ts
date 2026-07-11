import type { WsMessage, DataflowEdgeMsg } from './types'

export interface LlmAnalysis {
  decision: string
  reason?: string
  reasoning?: string
  severity?: string
  confidence?: number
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
  toolName: string
  toolKind?: string
  params?: unknown
  runId?: string
  agentId?: string
  sessionId?: string
  sessionReliable?: boolean
  intent?: string | null
  timestamp: string
  status: 'pending' | 'analyzed' | 'resolved'
  analysis?: LlmAnalysis
  decision?: string
  decisionReason?: string
  auto?: boolean
  decidedBy?: string
  adjusted?: boolean
  violation?: { kind: string; rule: string; skill: string; reason: string; evidence: string; action: string }
  createdAt: number
}

export interface ApiEvent {
  kind: 'api'
  runId: string
  hostId: string
  hostName?: string
  sessionId?: string
  provider: string
  model: string
  systemPrompt?: string
  prompt?: string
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

export function reduce(state: EventState, msg: WsMessage): EventState {
  switch (msg.type) {
    case 'host_status':
      return { ...state, statuses: { ...state.statuses, [msg.host_id]: msg.status } }

    case 'snapshot':
      return msg.events.reduce((s, e) => reduce(s, e), state)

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
        toolName: msg.toolName,
        params: msg.params,
        runId: msg.runId,
        sessionId: msg.sessionId,
        intent: msg.intent,
        timestamp: new Date().toISOString(),
        status: 'pending',
        createdAt: ++seq,
      }
      return { ...state, items: [item, ...state.items].slice(0, MAX), toolCount: state.toolCount + 1 }
    }

    case 'approval_analysis':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, status: 'analyzed', analysis: { decision: msg.decision, severity: msg.severity, confidence: msg.confidence, reasoning: msg.reasoning } }
            : it,
        ),
      }

    case 'approval_resolved':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, status: 'resolved', decision: msg.finalAction, decisionReason: msg.finalReason, decidedBy: msg.decidedBy }
            : it,
        ),
      }

    case 'llm_input': {
      if (state.items.some((it) => it.kind === 'api' && it.runId === msg.runId)) {
        return state
      }
      const item: ApiEvent = {
        kind: 'api',
        runId: msg.runId,
        hostId: msg.hostId,
        provider: msg.provider,
        model: msg.model,
        prompt: msg.prompt,
        timestamp: new Date().toISOString(),
        createdAt: ++seq,
      }
      return { ...state, items: [item, ...state.items].slice(0, MAX), apiCount: state.apiCount + 1 }
    }

    case 'model_call_ended':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'api' && it.runId === msg.runId
            ? { ...it, outcome: msg.outcome, durationMs: msg.durationMs }
            : it,
        ),
      }

    default:
      return state
  }
}
