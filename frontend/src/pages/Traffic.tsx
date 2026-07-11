import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { motion } from 'motion/react'
import { useWebSocket } from '../lib/ws'
import { getSessionTrace } from '../lib/api'
import { ToolCallCard } from '../components/ToolCallCard'
import { ApiCallCard } from '../components/ApiCallCard'
import type {
  ApprovalRequestMsg,
  ApprovalAnalysisMsg,
  ApprovalResolvedMsg,
  LlmInputMsg,
  LlmOutputMsg,
  ModelCallEndedMsg,
  SkillViolationMsg,
  DataflowEdgeMsg,
  SnapshotMsg,
  ToolEvent,
  ApiEvent,
  ApiTrace,
  WsMessage,
} from '../lib/types'

// ── Constants ──────────────────────────────────────────────────────────────────
const MAX_EVENTS = 200
type Tab = 'stream' | 'timeline'
type Filter = 'all' | 'ghost' | 'obligation' | 'exfil' | 'honeytoken' | 'pending' | 'allowed'
type ViewMode = 'glance' | 'detail' | 'trace'

const FILTERS: { v: Filter; label: string }[] = [
  { v: 'all', label: '全部' },
  { v: 'ghost', label: '越权' },
  { v: 'obligation', label: '跳步' },
  { v: 'exfil', label: '外泄' },
  { v: 'honeytoken', label: '诱捕' },
  { v: 'pending', label: '待人工' },
  { v: 'allowed', label: '已放行' },
]

// ── Trace types ────────────────────────────────────────────────────────────────
interface TraceNode {
  kind: 'model' | 'tool'
  key: string
  createdAt: number
  intent?: string
  model?: string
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

interface TraceLane {
  sessionId: string
  hostId: string
  hostName?: string
  reliable: boolean
  nodes: TraceNode[]
  edges: DataflowEdgeMsg[]
  lastAt: number
}

// ── Helpers ────────────────────────────────────────────────────────────────────

function argPreview(params: unknown): string {
  if (params == null) return ''
  try { return JSON.stringify(params).slice(0, 160) } catch { return String(params).slice(0, 160) }
}

function promptSummary(prompt?: string): string {
  const s = (prompt || '').trim()
  if (!s) return ''
  if (/untrusted metadata/i.test(s) || /^[`{\[]/.test(s)) return ''
  return s.replace(/\s+/g, ' ').slice(0, 80)
}

// ── Trace building ─────────────────────────────────────────────────────────────

function buildTraces(
  toolEvents: ToolEvent[],
  apiEvents: ApiEvent[],
  edges: DataflowEdgeMsg[],
  hostId?: string,
): TraceLane[] {
  const items = [...toolEvents, ...apiEvents].filter((e) => (hostId ? e.hostId === hostId : true))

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
    const sid = it.sessionId || it.runId || 'unknown'
    if (it.kind === 'tool') {
      const l = lane(sid, it.hostId, it.hostName)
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

  for (const e of edges) {
    if (hostId && e.hostId !== hostId) continue
    lane(e.sessionId, e.hostId).edges.push(e)
  }

  const out = [...lanes.values()]
  for (const l of out) l.nodes.sort((a, b) => a.createdAt - b.createdAt)
  out.sort((a, b) => b.lastAt - a.lastAt)
  return out
}

function traceToLanes(t: ApiTrace, hostId = ''): TraceLane[] {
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

// ── Timeline sub-components ────────────────────────────────────────────────────

const DECIDED_CN: Record<string, string> = {
  rules: '规则', watcher: 'AI', policy: '策略', operator: '人工',
  scanner: '扫描', dataflow: '数据流', contract: '契约', honeytoken: '诱捕',
}
const SEVERITY_CN: Record<string, string> = { critical: '严重', high: '高危', medium: '中', low: '低' }
const SOURCE_KIND_CN: Record<string, string> = { creds: '凭证', private_file: '私有文件', external_content: '外部内容' }
const SINK_KIND_CN: Record<string, string> = { external_send: '外部出口', exec: '执行' }

function decisionDot(n: TraceNode): string {
  if (n.decision === 'allow') return 'bg-success'
  if (n.decision === 'deny' || n.decision === 'refuse') return 'bg-danger'
  if (n.status === 'analyzed' || n.decision === 'ask') return 'bg-warning animate-dot-pulse'
  return 'bg-text-secondary animate-dot-pulse'
}

function decisionLabel(n: TraceNode): string {
  if (n.decision === 'allow') return '放行'
  if (n.decision === 'deny' || n.decision === 'refuse') return '拒绝'
  if (n.status === 'analyzed' || n.decision === 'ask') return '待人工'
  return '研判中'
}

function EdgeConnector({ edge }: { edge: DataflowEdgeMsg }) {
  const src = edge.source_event
  const snk = edge.sink_event
  const sevCls = edge.severity === 'critical' || edge.severity === 'high' ? 'text-danger' : 'text-primary'
  return (
    <div className="relative ml-3 mt-1.5 mb-2 pl-4">
      <span aria-hidden className="absolute left-0 top-0 h-full w-px border-l border-dashed border-primary/50" />
      <span aria-hidden className="absolute -left-[3px] top-2 h-1.5 w-1.5 rotate-45 border-b border-r border-primary/50" />
      <div className="rounded-md border border-primary/20 bg-primary/[0.04] px-3 py-2">
        <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-primary">
          疑似数据流 · {edge.op}
          <span className={`ml-auto ${sevCls}`}>{SEVERITY_CN[edge.severity] ?? edge.severity}</span>
        </div>
        <div className="mt-1 font-mono text-[11px] leading-5 text-text">
          <span className="text-text-secondary">{SOURCE_KIND_CN[src.kind] ?? src.kind}</span>{' '}
          <span className="break-all">{src.detail}</span>
          <span className="mx-1 text-primary">→</span>
          <span className="text-text-secondary">{SINK_KIND_CN[snk.kind] ?? snk.kind}</span>{' '}
          <span className="break-all">{snk.detail}</span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-text-secondary">
          <span>规则 {edge.rule}</span>
          <span>· call 级关联(非字段级污点)</span>
          {edge.cross_skill && edge.source_skill && edge.sink_skill && (
            <span className="text-danger">· 组合泄密 {edge.source_skill}→{edge.sink_skill}</span>
          )}
        </div>
      </div>
    </div>
  )
}

function TraceNodeView({ node, role }: { node: TraceNode; role?: 'source' | 'sink' }) {
  if (node.kind === 'model') {
    return (
      <div className="relative pl-5">
        <span aria-hidden className="absolute left-[-5px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-primary bg-white" />
        <div className="flex items-baseline gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-primary">模型</span>
          {node.intent && <span className="truncate text-[12px] text-text-secondary">{node.intent}</span>}
        </div>
        {node.hiddenAlert && (
          <div className="mt-1 text-[10px] font-medium text-danger">⚠ 隐写注入预警</div>
        )}
      </div>
    )
  }
  const operator = node.decidedBy === 'operator'
  const ringCls = role === 'source' ? 'ring-1 ring-primary/40' : role === 'sink' ? 'ring-1 ring-danger/40' : ''
  return (
    <div className="relative pl-5">
      <span aria-hidden className={`absolute left-[-5px] top-3 h-2.5 w-2.5 rounded-full ${decisionDot(node)}`} />
      <div className={`rounded-lg border border-border bg-card px-3 py-2.5 shadow-sm ${ringCls}`}>
        <div className="flex items-center gap-2">
          <span className="truncate text-[13px] font-semibold text-text">{node.toolName}</span>
          {role === 'source' && <span className="rounded-full bg-primary/10 px-1.5 text-[9px] font-bold uppercase tracking-wider text-primary">源</span>}
          {role === 'sink' && <span className="rounded-full bg-danger/10 px-1.5 text-[9px] font-bold uppercase tracking-wider text-danger">汇</span>}
          <span className="ml-auto flex items-center gap-1.5">
            <span className="text-[10px] font-semibold text-text-secondary">{decisionLabel(node)}</span>
            {node.decidedBy && (
              <span className={`rounded-full px-1.5 py-px text-[9px] font-bold uppercase tracking-wider ${
                operator ? 'bg-text text-white' : 'border border-border text-text-secondary'
              }`}>
                {operator ? '👤 ' : ''}{DECIDED_CN[node.decidedBy] ?? node.decidedBy}
              </span>
            )}
          </span>
        </div>
        {node.args && <div className="mt-1 truncate font-mono text-[10px] text-text-secondary">{node.args}</div>}
        {node.violation && (
          <div className="mt-1 text-[10px] font-medium text-danger">⚠ {node.violation.reason}</div>
        )}
      </div>
    </div>
  )
}

function TraceLaneView({ lane, idx }: { lane: TraceLane; idx: number }) {
  const live = lane.nodes.some((n) => n.kind === 'tool' && n.status !== 'resolved')
  const sinkOf = new Map<string, DataflowEdgeMsg>()
  const sources = new Set<string>()
  for (const e of lane.edges) {
    sinkOf.set(e.sink_event.tool_call_id, e)
    sources.add(e.source_event.tool_call_id)
  }
  const intent = lane.nodes.find((n) => n.kind === 'model' && n.intent)?.intent

  return (
    <motion.section
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, delay: idx * 0.06, ease: [0.16, 1, 0.3, 1] }}
      className="w-[360px] min-w-[360px] rounded-lg border border-border bg-card/40 p-4"
    >
      <div className="mb-3 border-b border-border pb-3">
        <div className="flex items-center gap-2">
          <span className={`h-2 w-2 rounded-full ${live ? 'bg-success animate-dot-pulse' : 'bg-text-secondary'}`} />
          <span className="font-mono text-[11px] font-semibold text-text">{lane.sessionId.slice(0, 18)}</span>
          <span className="ml-auto text-[10px] font-semibold uppercase tracking-wider text-text-secondary">
            {live ? '延伸中' : '已完成'}
          </span>
        </div>
        {intent && <div className="mt-1.5 truncate text-[12px] text-text-secondary">"{intent}"</div>}
        {!lane.reliable && (
          <div className="mt-1.5 inline-flex items-center gap-1 rounded-full bg-warning/10 px-2 py-0.5 text-[10px] font-semibold text-warning">
            ⚠ 关联不可靠 · 跨步污点按低置信看待
          </div>
        )}
      </div>

      <div className="relative space-y-2.5">
        <span aria-hidden className="absolute left-0 top-1 h-[calc(100%-0.5rem)] w-px bg-border" />
        {lane.nodes.map((n) => {
          const role = n.kind === 'tool' && n.toolCallId
            ? sinkOf.has(n.toolCallId) ? 'sink' : sources.has(n.toolCallId) ? 'source' : undefined
            : undefined
          const edge = n.kind === 'tool' && n.toolCallId ? sinkOf.get(n.toolCallId) : undefined
          return (
            <div key={n.key}>
              <TraceNodeView node={n} role={role} />
              {edge && <EdgeConnector edge={edge} />}
            </div>
          )
        })}
      </div>
    </motion.section>
  )
}

function TimelineLegend() {
  const dot = (cls: string, label: string) => (
    <span className="inline-flex items-center gap-1.5 text-[11px] text-text-secondary">
      <span className={`h-2 w-2 rounded-full ${cls}`} />{label}
    </span>
  )
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
      {dot('bg-success', '放行')}
      {dot('bg-danger', '拒绝')}
      {dot('bg-warning', '待人工')}
      <span className="inline-flex items-center gap-1.5 text-[11px] text-primary">
        <span className="h-px w-4 border-t border-dashed border-primary/50" />数据流疑点
      </span>
      <span className="inline-flex items-center gap-1.5 text-[11px] text-text-secondary">
        <span className="rounded-full bg-text px-1.5 text-[9px] font-bold uppercase tracking-wider text-white">👤 人工</span>谁拍板
      </span>
    </div>
  )
}

function TimelineView({ lanes, empty }: { lanes: TraceLane[]; empty: string }) {
  return (
    <>
      <div className="mb-5"><TimelineLegend /></div>
      {lanes.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border bg-card/40 px-6 py-16 text-center">
          <div className="text-[13px] font-semibold text-text-secondary">暂无对话</div>
          <div className="mt-1 text-[12px] text-text-secondary">{empty}</div>
        </div>
      ) : (
        <div className="flex gap-5 overflow-x-auto pb-4">
          {lanes.map((lane, i) => (
            <TraceLaneView key={lane.sessionId} lane={lane} idx={i} />
          ))}
        </div>
      )}
    </>
  )
}

// ── Event matching ─────────────────────────────────────────────────────────────

function matchesToolEvent(it: ToolEvent, s: string): boolean {
  if (!s) return true
  const hay = `${it.toolName} ${it.hostName ?? ''} ${it.decisionReason ?? ''} ${it.toolCallId}`
  return hay.toLowerCase().includes(s)
}

// ── Main Traffic component ─────────────────────────────────────────────────────

export default function Traffic() {
  const [tab, setTab] = useState<Tab>('stream')

  // ── Stream state ──
  const [toolEvents, setToolEvents] = useState<ToolEvent[]>([])
  const [apiEvents, setApiEvents] = useState<ApiEvent[]>([])
  const [edges, setEdges] = useState<DataflowEdgeMsg[]>([])
  const [paused, setPaused] = useState(false)
  const [filter, setFilter] = useState<Filter>('all')
  const [mode, setMode] = useState<ViewMode>('glance')
  const [q, setQ] = useState('')
  const pausedRef = useRef(false)
  const toolRef = useRef<ToolEvent[]>([])
  const apiRef = useRef<ApiEvent[]>([])
  const edgesRef = useRef<DataflowEdgeMsg[]>([])
  let seq = useRef(0)

  useWebSocket(useCallback((msg: WsMessage) => {
    if (pausedRef.current) return

    // Snapshot: replay all events
    if (msg.type === 'snapshot') {
      const snap = msg as SnapshotMsg
      toolRef.current = []
      apiRef.current = []
      edgesRef.current = []
      seq.current = 0
      for (const e of snap.events) {
        handleMsg(e as unknown as Record<string, unknown> & { type: string })
      }
      return
    }

    handleMsg(msg as unknown as Record<string, unknown> & { type: string })
  }, []))

  function handleMsg(m: Record<string, unknown> & { type: string }) {
    switch (m.type) {
      case 'approval_request': {
        const msg = m as unknown as ApprovalRequestMsg
        if (toolRef.current.some((it) => it.toolCallId === msg.toolCallId)) return
        const item: ToolEvent = {
          kind: 'tool',
          toolCallId: msg.toolCallId,
          hostId: msg.hostId,
          hostName: msg.hostName,
          toolName: msg.toolName,
          params: msg.params,
          runId: msg.runId,
          sessionId: msg.sessionId,
          intent: msg.intent ?? null,
          timestamp: new Date().toISOString(),
          status: 'pending',
          createdAt: ++seq.current,
        }
        toolRef.current = [item, ...toolRef.current].slice(0, MAX_EVENTS)
        setToolEvents([...toolRef.current])
        break
      }

      case 'approval_analysis': {
        const msg = m as unknown as ApprovalAnalysisMsg
        toolRef.current = toolRef.current.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, status: 'analyzed' as const, analysis: { decision: msg.decision, severity: msg.severity, confidence: msg.confidence, reasoning: msg.reasoning } }
            : it,
        )
        setToolEvents([...toolRef.current])
        break
      }

      case 'approval_resolved': {
        const msg = m as unknown as ApprovalResolvedMsg
        toolRef.current = toolRef.current.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, status: 'resolved' as const, decision: msg.finalAction, decisionReason: msg.finalReason, decidedBy: msg.decidedBy }
            : it,
        )
        setToolEvents([...toolRef.current])
        break
      }

      case 'skill_violation': {
        const msg = m as unknown as SkillViolationMsg
        toolRef.current = toolRef.current.map((it) =>
          it.kind === 'tool' && it.toolCallId === msg.toolCallId
            ? { ...it, violation: { kind: msg.kind, rule: msg.rule, skill: msg.skill, reason: msg.reason, evidence: msg.evidence, action: msg.action } }
            : it,
        )
        setToolEvents([...toolRef.current])
        break
      }

      case 'dataflow_edge': {
        const msg = m as unknown as DataflowEdgeMsg
        const key = `${msg.sessionId}|${msg.source_event.tool_call_id}|${msg.sink_event.tool_call_id}|${msg.rule}`
        if (edgesRef.current.some((e) => `${e.sessionId}|${e.source_event.tool_call_id}|${e.sink_event.tool_call_id}|${e.rule}` === key)) return
        edgesRef.current = [...edgesRef.current, msg]
        setEdges([...edgesRef.current])
        break
      }

      case 'llm_input': {
        const msg = m as unknown as LlmInputMsg
        if (apiRef.current.some((it) => it.runId === msg.runId)) return
        const item: ApiEvent = {
          kind: 'api',
          runId: msg.runId,
          hostId: msg.hostId,
          sessionId: msg.sessionId,
          provider: msg.provider,
          model: msg.model,
          prompt: msg.prompt,
          timestamp: new Date().toISOString(),
          createdAt: ++seq.current,
        }
        apiRef.current = [item, ...apiRef.current].slice(0, MAX_EVENTS)
        setApiEvents([...apiRef.current])
        break
      }

      case 'llm_output': {
        const msg = m as unknown as LlmOutputMsg
        apiRef.current = apiRef.current.map((it) =>
          it.kind === 'api' && it.runId === msg.runId
            ? { ...it, usage: msg.usage as ApiEvent['usage'] }
            : it,
        )
        setApiEvents([...apiRef.current])
        break
      }

      case 'model_call_ended': {
        const msg = m as unknown as ModelCallEndedMsg
        apiRef.current = apiRef.current.map((it) =>
          it.kind === 'api' && it.runId === msg.runId
            ? { ...it, outcome: msg.outcome, durationMs: msg.durationMs }
            : it,
        )
        setApiEvents([...apiRef.current])
        break
      }
    }
  }

  // ── Filters for stream view ──
  const allEvents = useMemo(() => [...toolEvents, ...apiEvents].sort((a, b) => b.createdAt - a.createdAt), [toolEvents, apiEvents])

  const pending = useMemo(
    () => toolEvents.filter((it) => it.status === 'analyzed'),
    [toolEvents],
  )
  const topPending = pending[0]

  // Keyboard shortcuts: A approve / D deny
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')) return
      if (!topPending) return
      const k = e.key.toLowerCase()
      if (k === 'a') {
        e.preventDefault()
        // send decision via WebSocket — we don't have sendDecision here,
        // so signal that the user wants to allow
        console.log('[Traffic] Keyboard approve:', topPending.toolCallId)
      } else if (k === 'd') {
        e.preventDefault()
        console.log('[Traffic] Keyboard deny:', topPending.toolCallId)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [topPending])

  const streamList = useMemo(() => {
    const s = q.trim().toLowerCase()
    const source = allEvents

    let xs = source.filter((it) => {
      if (mode !== 'trace' && it.kind === 'api') return false
      if (it.kind === 'tool') return matchesToolEvent(it, s)
      return true
    })

    if (filter === 'ghost') xs = xs.filter((it) => it.kind === 'tool' && it.violation?.kind === 'ghost_capability')
    else if (filter === 'obligation') xs = xs.filter((it) => it.kind === 'tool' && it.violation?.kind === 'obligation_violation')
    else if (filter === 'exfil') xs = xs.filter((it) => it.kind === 'tool' && it.decidedBy === 'dataflow')
    else if (filter === 'honeytoken') xs = xs.filter((it) => it.kind === 'tool' && (it.violation?.kind === 'honeytoken' || it.decidedBy === 'honeytoken'))
    else if (filter === 'pending') xs = xs.filter((it) => it.kind === 'tool' && it.status === 'analyzed')
    else if (filter === 'allowed') xs = xs.filter((it) => it.kind === 'tool' && it.status === 'resolved' && it.decision === 'allow')

    // Pin awaiting-decision cards to the top, otherwise newest-first
    return [...xs].sort((a, b) => {
      const pa = a.kind === 'tool' && a.status === 'analyzed' ? 1 : 0
      const pb = b.kind === 'tool' && b.status === 'analyzed' ? 1 : 0
      return pb - pa || b.createdAt - a.createdAt
    }) as (ToolEvent | ApiEvent)[]
  }, [allEvents, q, filter, mode])

  // ── Timeline data ──
  const [params] = useSearchParams()
  const session = params.get('session') || ''
  const historical = !!session

  const { data: apiTrace } = useQuery({
    queryKey: ['session-trace', session],
    queryFn: () => getSessionTrace(session),
    enabled: !!session,
  })

  const traceLanes = useMemo(() => {
    if (historical) return apiTrace ? traceToLanes(apiTrace) : []
    return buildTraces(toolEvents, apiEvents, edges)
  }, [historical, apiTrace, toolEvents, apiEvents, edges])

  return (
    <div className="flex flex-col h-full">
      {/* Tab selector */}
      <div className="flex items-center gap-0 mb-4">
        <button
          onClick={() => setTab('stream')}
          className={`px-4 py-2 text-sm font-semibold transition-colors border-b-2 ${
            tab === 'stream'
              ? 'border-primary text-primary'
              : 'border-transparent text-text-secondary hover:text-text'
          }`}
        >
          实时流
        </button>
        <button
          onClick={() => setTab('timeline')}
          className={`px-4 py-2 text-sm font-semibold transition-colors border-b-2 ${
            tab === 'timeline'
              ? 'border-primary text-primary'
              : 'border-transparent text-text-secondary hover:text-text'
          }`}
        >
          时间轴
        </button>
        <div className="ml-auto flex items-center gap-2 text-xs text-text-secondary">
          <span>事件 {toolEvents.length + apiEvents.length}</span>
        </div>
      </div>

      {/* ── '实时流' Tab ── */}
      {tab === 'stream' && (
        <>
          {/* Pending-ask bar */}
          {pending.length > 0 && (
            <div className="mb-4 flex items-center justify-between gap-4 border border-warning/40 bg-warning/8 px-4 py-2.5 rounded">
              <div className="flex items-center gap-2.5">
                <span className="h-2 w-2 rounded-full bg-warning animate-dot-pulse" />
                <span className="text-[12px] font-bold text-warning">{pending.length} 待人工复核</span>
                <span className="text-[11px] text-text-secondary">
                  按 <kbd className="border border-border bg-card px-1 font-mono text-[10px] text-text">A</kbd> 批准 ·{' '}
                  <kbd className="border border-border bg-card px-1 font-mono text-[10px] text-text">D</kbd> 拒绝最新一条
                </span>
              </div>
              <button
                onClick={() => setFilter('pending')}
                className="shrink-0 border border-warning/40 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-warning transition hover:bg-warning/10 rounded"
              >
                只看待处理
              </button>
            </div>
          )}

          {/* Toolbar */}
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-1.5">
              {FILTERS.map((f) => (
                <button
                  key={f.v}
                  onClick={() => setFilter(f.v)}
                  className={`border px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider transition rounded ${
                    filter === f.v
                      ? 'border-text-secondary bg-card text-text'
                      : 'border-border bg-white text-text-secondary hover:text-text'
                  }`}
                >
                  {f.label}
                  {f.v === 'pending' && pending.length > 0 ? ` ${pending.length}` : ''}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              {/* View mode: glance / detail / trace */}
              <div className="flex overflow-hidden rounded-full border border-border">
                {(['glance', 'detail', 'trace'] as const).map((m) => (
                  <button
                    key={m}
                    onClick={() => setMode(m)}
                    className={`px-3 py-1.5 text-[12px] font-semibold transition ${
                      mode === m ? 'bg-primary text-white' : 'bg-white text-text-secondary hover:text-text'
                    }`}
                  >
                    {m === 'glance' ? '速览' : m === 'detail' ? '详查' : '溯源'}
                  </button>
                ))}
              </div>
              <input
                className="border border-border bg-white rounded px-3 py-1.5 w-56 text-[12px] text-text placeholder:text-text-secondary focus:outline-none focus:border-primary focus:ring-1 focus:ring-primary/20"
                placeholder="搜索 工具 / 主机 / 模型…"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                aria-label="搜索事件"
              />
              <button
                onClick={() => { setPaused(!paused); pausedRef.current = !paused }}
                className={`border px-3 py-1.5 text-[11px] font-bold uppercase tracking-wider transition rounded ${
                  paused
                    ? 'border-warning/40 bg-warning/8 text-warning'
                    : 'border-border bg-white text-text-secondary hover:text-text'
                }`}
              >
                {paused ? '▶ 继续' : '⏸ 暂停'}
              </button>
            </div>
          </div>

          {/* Stream list */}
          <div className="flex-1 overflow-y-auto space-y-0.5">
            {toolEvents.length === 0 && apiEvents.length === 0 ? (
              <div className="flex flex-col items-center py-32 text-center">
                <span className="mb-7 block h-[2px] w-16 bg-primary" />
                <p className="font-mono text-[12px] font-bold uppercase tracking-[0.3em] text-text">
                  <span className="mr-1 inline-block h-2 w-2 rounded-full bg-success animate-dot-pulse align-middle" /> Awaiting Events
                </p>
                <p className="mt-2.5 font-mono text-[11px] uppercase tracking-[0.2em] text-text-secondary">
                  监听集群工具调用与 LLM API…
                </p>
              </div>
            ) : streamList.length === 0 ? (
              <div className="border border-border bg-card p-10 text-center text-[12px] text-text-secondary rounded">
                无匹配事件
              </div>
            ) : (
              streamList.map((it) =>
                it.kind === 'tool' ? (
                  <ToolCallCard
                    key={'t' + it.toolCallId + it.createdAt}
                    ev={it}
                    compact={mode === 'glance'}
                    onDecision={(d) => {
                      console.log('[Traffic] Decision:', d, it.toolCallId)
                    }}
                  />
                ) : (
                  <ApiCallCard key={'a' + it.runId + it.createdAt} ev={it} />
                ),
              )
            )}
          </div>
        </>
      )}

      {/* ── '时间轴' Tab ── */}
      {tab === 'timeline' && (
        <div className="flex-1 overflow-auto">
          <div className="mb-4">
            <div className="flex items-baseline gap-3">
              <span className="text-[10px] font-bold uppercase tracking-[0.3em] text-text-secondary">Conversation Timeline</span>
              <span className="text-sm font-semibold text-text">对话时间轴</span>
              <span className="text-[11px] text-text-secondary">
                {historical ? `历史回放 · ${session.slice(0, 12)}` : `${traceLanes.length} 段对话 · 复盘台`}
              </span>
            </div>
          </div>
          <p className="mb-4 max-w-[680px] text-[12px] leading-5 text-text-secondary">
            把一次对话里 agent 依次做了什么,按会话折成竖向泳道——工具节点、谁拍的板、违规红点,
            以及跨步骤的<span className="text-primary">数据流疑点连线(读密钥→外发)</span>。这是运行时
            证据的可解释回放。{historical && ' (回放历史会话)'}
          </p>
          <TimelineView
            lanes={traceLanes}
            empty={historical
              ? '该历史会话暂无可回放事件。'
              : '连接 agent 后,工具调用会在此按对话折成时间轴。'}
          />
        </div>
      )}
    </div>
  )
}
