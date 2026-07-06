// Event store: folds the WebSocket message stream into a list of tool-call and
// LLM-call cards (newest first), plus live host statuses and counters.
import type { WsMessage, LlmAnalysis, LlmUsage, DataflowEdgeMsg, ApiTrace } from './types'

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
  decidedBy?: string // "rules" | "watcher" | "policy" | "operator" | "contract" | "honeytoken"
  adjusted?: boolean
  // SkillGuard：契约越界 / 规范违反 / 诱捕命中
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
  items: EventItem[] // newest first
  toolCount: number
  apiCount: number
  statuses: Record<string, string> // hostId → status
  edges: DataflowEdgeMsg[] // 数据流边(跨步 source→sink 连线),按会话画时间轴箭头
}

export const initialState: EventState = { items: [], toolCount: 0, apiCount: 0, statuses: {}, edges: [] }

/** Returns only the events that belong to the given host. */
export function eventsForHost(state: EventState, hostId: string): EventItem[] {
  return state.items.filter((e) => e.hostId === hostId)
}

const MAX = 200
let seq = 0

export function reduce(state: EventState, msg: WsMessage): EventState {
  switch (msg.type) {
    case 'host_status':
      return { ...state, statuses: { ...state.statuses, [msg.hostId]: msg.status } }

    // Replay batch on (re)connect: fold each event through reduce, in order.
    case 'snapshot':
      return msg.events.reduce((s, e) => reduce(s, e), state)

    // 数据流边:跨步 source→sink 连线,按会话沉淀供时间轴画箭头。replay 去重。
    case 'dataflow_edge': {
      const key = edgeKey(msg)
      if (state.edges.some((e) => edgeKey(e) === key)) return state
      return { ...state, edges: [...state.edges, msg] }
    }

    // SkillGuard 运行时违规:把违规信息挂到对应工具卡片上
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
      // Idempotent: a refreshed viewer replays history that may overlap with
      // live events — never create a duplicate card for the same tool call.
      if (state.items.some((it) => it.kind === 'tool' && it.toolCallId === msg.toolCallId)) {
        return state
      }
      const item: ToolEvent = {
        kind: 'tool',
        toolCallId: msg.toolCallId,
        hostId: msg.hostId,
        hostName: msg.hostName,
        toolName: msg.toolName,
        toolKind: msg.toolKind,
        params: msg.params,
        runId: msg.runId,
        agentId: msg.agentId,
        sessionId: msg.sessionId,
        sessionReliable: msg.sessionReliable,
        intent: msg.intent,
        timestamp: msg.timestamp,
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
            ? { ...it, status: 'analyzed', analysis: msg.llm_analysis }
            : it,
        ),
      }

    case 'approval_resolved':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, status: 'resolved', decision: msg.decision, decisionReason: msg.reason, auto: msg.auto, decidedBy: msg.decidedBy, adjusted: msg.adjusted }
            : it,
        ),
      }

    case 'llm_input': {
      // Idempotent across replay overlap (see approval_request above).
      if (state.items.some((it) => it.kind === 'api' && it.runId === msg.runId)) {
        return state
      }
      const item: ApiEvent = {
        kind: 'api',
        runId: msg.runId,
        hostId: msg.hostId,
        hostName: msg.hostName,
        sessionId: msg.sessionId,
        provider: msg.provider,
        model: msg.model,
        systemPrompt: msg.systemPrompt,
        prompt: msg.prompt,
        historyMessageCount: msg.historyMessageCount,
        tools: msg.tools?.map((t) => t.function?.name || t.name || '?'),
        timestamp: msg.timestamp,
        hiddenAlert: msg.hiddenAlert,
        createdAt: ++seq,
      }
      return { ...state, items: [item, ...state.items].slice(0, MAX), apiCount: state.apiCount + 1 }
    }

    case 'llm_output':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'api' && it.runId === msg.runId
            ? {
                ...it,
                response: Array.isArray(msg.assistantTexts)
                  ? msg.assistantTexts.filter(Boolean).join('\n---\n')
                  : msg.assistantTexts,
                usage: msg.usage,
                hiddenAlert: msg.hiddenAlert ?? it.hiddenAlert,
              }
            : it,
        ),
      }

    case 'model_call_ended':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'api' && it.runId === msg.runId
            ? {
                ...it,
                outcome: msg.outcome,
                durationMs: msg.durationMs,
                ttftMs: msg.timeToFirstByteMs,
                reqBytes: msg.requestPayloadBytes,
                resBytes: msg.responseStreamBytes,
              }
            : it,
        ),
      }

    default:
      return state
  }
}

// ── 对话时间轴(方案 §8)：把同一批消息按 sessionId 折成竖向泳道 ────────────────
function edgeKey(e: DataflowEdgeMsg): string {
  return `${e.sessionId}|${e.source_event.tool_call_id}|${e.sink_event.tool_call_id}|${e.rule}`
}

/** 时间轴上的一个节点:模型唤起(model)或一次工具调用(tool)。 */
export interface TraceNode {
  kind: 'model' | 'tool'
  key: string
  createdAt: number
  // model
  intent?: string
  model?: string
  // tool
  toolCallId?: string
  toolName?: string
  args?: string
  status?: string
  decision?: string
  decidedBy?: string
  severity?: string
  hiddenAlert?: string
  violation?: ToolEvent['violation']
}

/** 一条对话泳道:一个 session 一列,竖向时间从上到下。 */
export interface TraceLane {
  sessionId: string
  hostId: string
  hostName?: string
  reliable: boolean
  nodes: TraceNode[]
  edges: DataflowEdgeMsg[]
  lastAt: number
}

/** 把 llm_input 的 prompt 提炼成可读意图;不可信元数据 / JSON 包裹视为噪声、不展示。 */
function promptSummary(prompt?: string): string {
  const s = (prompt || '').trim()
  if (!s) return ''
  if (/untrusted metadata/i.test(s) || /^[`{[]/.test(s)) return ''
  return s.replace(/\s+/g, ' ').slice(0, 80)
}

function argPreview(params: unknown): string {
  if (params == null) return ''
  if (typeof params === 'string') return params.slice(0, 160)
  const p = params as Record<string, unknown>
  const v = p.command ?? p.url ?? p.path ?? p.body
  if (typeof v === 'string') return v.slice(0, 160)
  try { return JSON.stringify(params).slice(0, 160) } catch { return String(params).slice(0, 160) }
}

/**
 * 派生选择器:把事件流按 sessionId 折成时间轴泳道(纯只读视图,无判定逻辑)。
 * 每条泳道内节点按 createdAt 升序(上=早,下=晚);泳道按最近活动降序(新对话在前)。
 */
export function buildTraces(state: EventState, hostId?: string): TraceLane[] {
  const items = hostId ? state.items.filter((e) => e.hostId === hostId) : state.items
  // 该轮的工具调用意图(agent 自述)优先作为 model 节点意图,比原始 prompt 干净。
  const runIntent = new Map<string, string>()
  for (const it of items) {
    if (it.kind === 'tool' && it.runId && it.intent && !runIntent.has(it.runId)) {
      runIntent.set(it.runId, String(it.intent).trim().slice(0, 80))
    }
  }
  const lanes = new Map<string, TraceLane>()
  const lane = (sid: string, hid: string, hostName?: string, reliable?: boolean): TraceLane => {
    let l = lanes.get(sid)
    if (!l) {
      l = { sessionId: sid, hostId: hid, hostName, reliable: reliable ?? true, nodes: [], edges: [], lastAt: 0 }
      lanes.set(sid, l)
    }
    if (reliable === false) l.reliable = false
    if (hostName && !l.hostName) l.hostName = hostName
    return l
  }

  for (const it of items) {
    const sid = (it.kind === 'tool' ? it.sessionId : it.sessionId) || it.runId || 'unknown'
    if (it.kind === 'tool') {
      const l = lane(sid, it.hostId, it.hostName, it.sessionReliable)
      l.nodes.push({
        kind: 'tool', key: it.toolCallId, createdAt: it.createdAt,
        toolCallId: it.toolCallId, toolName: it.toolName, args: argPreview(it.params),
        status: it.status, decision: it.decision, decidedBy: it.decidedBy,
        severity: it.analysis?.severity, violation: it.violation,
      })
      l.lastAt = Math.max(l.lastAt, it.createdAt)
    } else {
      const l = lane(sid, it.hostId, it.hostName)
      l.nodes.push({
        kind: 'model', key: `run-${it.runId}`, createdAt: it.createdAt,
        intent: runIntent.get(it.runId) || promptSummary(it.prompt),
        model: it.model, hiddenAlert: it.hiddenAlert,
      })
      l.lastAt = Math.max(l.lastAt, it.createdAt)
    }
  }

  for (const e of state.edges) {
    if (hostId && e.hostId !== hostId) continue
    lane(e.sessionId, e.hostId).edges.push(e)
  }

  const out = [...lanes.values()]
  for (const l of out) l.nodes.sort((a, b) => a.createdAt - b.createdAt)
  out.sort((a, b) => b.lastAt - a.lastAt)
  return out
}

// ── 历史回放(方案 §3):后端 /trace 的 4 类事件 → 同一个 TraceLane 形状 ──────────
// 与 buildTraces 输出同构,喂给同一套渲染组件(实时与历史只换数据源,不重写)。
export function traceToLanes(t: ApiTrace, hostId = ''): TraceLane[] {
  if (!t || !t.trace) return []
  const lane: TraceLane = { sessionId: t.session_id, hostId, reliable: true, nodes: [], edges: [], lastAt: 0 }
  const nodeById = new Map<string, TraceNode>()
  let seq = 0
  for (const ev of t.trace) {
    const at = ++seq
    const p = ev.payload || {}
    if (ev.kind === 'model_run') {
      lane.nodes.push({ kind: 'model', key: `run-${p.run_id ?? at}`, createdAt: at, intent: String(p.intent ?? '') })
    } else if (ev.kind === 'tool_call') {
      const tcid = String(p.tool_call_id ?? `tc-${at}`)
      const node: TraceNode = {
        kind: 'tool', key: tcid, createdAt: at, toolCallId: tcid,
        toolName: String(p.tool ?? ''), args: String(p.args_preview ?? ''), status: 'resolved',
      }
      nodeById.set(tcid, node)
      lane.nodes.push(node)
    } else if (ev.kind === 'decision') {
      const n = nodeById.get(String(p.tool_call_id))
      if (n) {
        n.decision = p.decision as string | undefined
        n.decidedBy = p.decided_by as string | undefined
        n.severity = p.severity as string | undefined
      }
    } else if (ev.kind === 'dataflow_edge') {
      lane.edges.push({ type: 'dataflow_edge', hostId, sessionId: t.session_id, reliable: true, ...(p as object) } as DataflowEdgeMsg)
    }
    lane.lastAt = at
  }
  return [lane]
}
