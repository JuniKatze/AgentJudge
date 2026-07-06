import { useParams, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { motion } from 'motion/react'
import { useDash } from '../lib/dash'
import { buildTraces, traceToLanes, type TraceLane, type TraceNode } from '../lib/store'
import type { DataflowEdgeMsg } from '../lib/types'
import { getSessionTrace } from '../lib/api'
import { SectionHead } from '../components/bmw'

// ── 文案映射 ──────────────────────────────────────────────────────────────────
const DECIDED_CN: Record<string, string> = {
  rules: '规则', watcher: 'AI', policy: '策略', operator: '人工',
  scanner: '扫描', dataflow: '数据流', contract: '契约', honeytoken: '诱捕',
}
const SEVERITY_CN: Record<string, string> = { critical: '严重', high: '高危', medium: '中', low: '低' }
const SOURCE_KIND_CN: Record<string, string> = { creds: '凭证', private_file: '私有文件', external_content: '外部内容' }
const SINK_KIND_CN: Record<string, string> = { external_send: '外部出口', exec: '执行' }

function decisionDot(n: TraceNode): string {
  if (n.decision === 'allow') return 'bg-sgreen'
  if (n.decision === 'deny' || n.decision === 'refuse') return 'bg-sred'
  if (n.status === 'analyzed' || n.decision === 'ask') return 'bg-samber animate-dot-pulse'
  return 'bg-low animate-dot-pulse' // pending — 等待裁决
}
function decisionLabel(n: TraceNode): string {
  if (n.decision === 'allow') return '放行'
  if (n.decision === 'deny' || n.decision === 'refuse') return '拒绝'
  if (n.status === 'analyzed' || n.decision === 'ask') return '待人工'
  return '研判中'
}

// ── 数据流边连接器(核心展示:虚线 + 疑似流动疑点) ────────────────────────────
function EdgeConnector({ edge }: { edge: DataflowEdgeMsg }) {
  const src = edge.source_event
  const snk = edge.sink_event
  const sevCls = edge.severity === 'critical' || edge.severity === 'high' ? 'text-sred' : 'text-mviolet'
  return (
    <div className="relative ml-3 mt-1.5 mb-2 pl-4">
      {/* 虚线竖脊 */}
      <span aria-hidden className="absolute left-0 top-0 h-full w-px border-l border-dashed border-mviolet" />
      <span aria-hidden className="absolute -left-[3px] top-2 h-1.5 w-1.5 rotate-45 border-b border-r border-mviolet" />
      <div className="rounded-md border border-mviolet/30 bg-mviolet/[0.04] px-3 py-2">
        <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-eyebrow text-mviolet">
          疑似数据流 · {edge.op}
          <span className={`ml-auto ${sevCls}`}>{SEVERITY_CN[edge.severity] ?? edge.severity}</span>
        </div>
        <div className="mt-1 font-mono text-[11px] leading-5 text-ink">
          <span className="text-mid">{SOURCE_KIND_CN[src.kind] ?? src.kind}</span>{' '}
          <span className="break-all">{src.detail}</span>
          <span className="mx-1 text-mviolet">→</span>
          <span className="text-mid">{SINK_KIND_CN[snk.kind] ?? snk.kind}</span>{' '}
          <span className="break-all">{snk.detail}</span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-low">
          <span>规则 {edge.rule}</span>
          <span>· call 级关联(非字段级污点)</span>
          {edge.cross_skill && edge.source_skill && edge.sink_skill && (
            <span className="text-sred">· 组合泄密 {edge.source_skill}→{edge.sink_skill}</span>
          )}
        </div>
      </div>
    </div>
  )
}

// ── 单个节点(模型唤起 / 工具调用) ───────────────────────────────────────────
function Node({ node, role }: { node: TraceNode; role?: 'source' | 'sink' }) {
  if (node.kind === 'model') {
    return (
      <div className="relative pl-5">
        <span aria-hidden className="absolute left-[-5px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-accent bg-canvas" />
        <div className="flex items-baseline gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-eyebrow text-accent">模型</span>
          {node.intent && <span className="truncate text-[12px] text-mid">{node.intent}</span>}
        </div>
        {node.hiddenAlert && (
          <div className="mt-1 text-[10px] font-medium text-sred">⚠ 隐写注入预警</div>
        )}
      </div>
    )
  }
  const operator = node.decidedBy === 'operator'
  const ringCls = role === 'source' ? 'ring-1 ring-mviolet/40' : role === 'sink' ? 'ring-1 ring-sred/40' : ''
  return (
    <div className="relative pl-5">
      <span aria-hidden className={`absolute left-[-5px] top-3 h-2.5 w-2.5 rounded-full ${decisionDot(node)}`} />
      <div className={`rounded-lg border border-line bg-white px-3 py-2.5 shadow-card ${ringCls}`}>
        <div className="flex items-center gap-2">
          <span className="truncate text-[13px] font-semibold text-ink">{node.toolName}</span>
          {role === 'source' && <span className="rounded-pill bg-mviolet/10 px-1.5 text-[9px] font-bold uppercase tracking-eyebrow text-mviolet">源</span>}
          {role === 'sink' && <span className="rounded-pill bg-sred/10 px-1.5 text-[9px] font-bold uppercase tracking-eyebrow text-sred">汇</span>}
          <span className="ml-auto flex items-center gap-1.5">
            <span className="text-[10px] font-semibold text-mid">{decisionLabel(node)}</span>
            {node.decidedBy && (
              <span className={`rounded-pill px-1.5 py-px text-[9px] font-bold uppercase tracking-eyebrow ${
                operator ? 'bg-ink text-canvas' : 'border border-line text-mid'
              }`}>
                {operator ? '👤 ' : ''}{DECIDED_CN[node.decidedBy] ?? node.decidedBy}
              </span>
            )}
          </span>
        </div>
        {node.args && <div className="mt-1 truncate font-mono text-[10px] text-low">{node.args}</div>}
        {node.violation && (
          <div className="mt-1 text-[10px] font-medium text-sred">⚠ {node.violation.reason}</div>
        )}
      </div>
    </div>
  )
}

// ── 一条对话泳道 ──────────────────────────────────────────────────────────────
function Lane({ lane, idx }: { lane: TraceLane; idx: number }) {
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
      className="w-[360px] min-w-[360px] rounded-lg border border-line bg-surf1/40 p-4"
    >
      {/* 泳道头 */}
      <div className="mb-3 border-b border-line pb-3">
        <div className="flex items-center gap-2">
          <span className={`h-2 w-2 rounded-full ${live ? 'bg-sgreen animate-dot-pulse' : 'bg-low'}`} />
          <span className="font-mono text-[11px] font-semibold text-ink">{lane.sessionId.slice(0, 18)}</span>
          <span className="ml-auto text-[10px] font-semibold uppercase tracking-eyebrow text-low">
            {live ? '延伸中' : '已完成'}
          </span>
        </div>
        {intent && <div className="mt-1.5 truncate text-[12px] text-mid">“{intent}”</div>}
        {!lane.reliable && (
          <div className="mt-1.5 inline-flex items-center gap-1 rounded-pill bg-samber/10 px-2 py-0.5 text-[10px] font-semibold text-samber">
            ⚠ 关联不可靠 · 跨步污点按低置信看待
          </div>
        )}
      </div>

      {/* 竖向节点流(左侧时间脊) */}
      <div className="relative space-y-2.5">
        <span aria-hidden className="absolute left-0 top-1 h-[calc(100%-0.5rem)] w-px bg-line" />
        {lane.nodes.map((n) => {
          const role = n.kind === 'tool' && n.toolCallId
            ? sinkOf.has(n.toolCallId) ? 'sink' : sources.has(n.toolCallId) ? 'source' : undefined
            : undefined
          const edge = n.kind === 'tool' && n.toolCallId ? sinkOf.get(n.toolCallId) : undefined
          return (
            <div key={n.key}>
              <Node node={n} role={role} />
              {edge && <EdgeConnector edge={edge} />}
            </div>
          )
        })}
      </div>
    </motion.section>
  )
}

// ── 图例 ──────────────────────────────────────────────────────────────────────
function Legend() {
  const dot = (cls: string, label: string) => (
    <span className="inline-flex items-center gap-1.5 text-[11px] text-mid">
      <span className={`h-2 w-2 rounded-full ${cls}`} />{label}
    </span>
  )
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
      {dot('bg-sgreen', '放行')}
      {dot('bg-sred', '拒绝')}
      {dot('bg-samber', '待人工')}
      <span className="inline-flex items-center gap-1.5 text-[11px] text-mviolet">
        <span className="h-px w-4 border-t border-dashed border-mviolet" />数据流疑点
      </span>
      <span className="inline-flex items-center gap-1.5 text-[11px] text-mid">
        <span className="rounded-pill bg-ink px-1.5 text-[9px] font-bold uppercase tracking-eyebrow text-canvas">👤 人工</span>谁拍板
      </span>
    </div>
  )
}

// 纯展示:吃 TraceLane[],实时与历史共用(方案 §3)。
function TimelineView({ lanes, empty }: { lanes: TraceLane[]; empty: string }) {
  return (
    <>
      <div className="mb-5"><Legend /></div>
      {lanes.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line bg-surf1/40 px-6 py-16 text-center">
          <div className="text-[13px] font-semibold text-mid">暂无对话</div>
          <div className="mt-1 text-[12px] text-low">{empty}</div>
        </div>
      ) : (
        <div className="flex gap-5 overflow-x-auto pb-4">
          {lanes.map((lane, i) => (
            <Lane key={lane.sessionId} lane={lane} idx={i} />
          ))}
        </div>
      )}
    </>
  )
}

export function Timeline() {
  const { id = '' } = useParams<{ id: string }>()
  const [params] = useSearchParams()
  const session = params.get('session') || ''
  const { state } = useDash()

  // 带 ?session= → 历史回放(fetch /trace);否则 → 实时(live store)。
  const { data: apiTrace } = useQuery({
    queryKey: ['session-trace', session],
    queryFn: () => getSessionTrace(session),
    enabled: !!session,
  })
  const historical = !!session
  const lanes = historical
    ? (apiTrace ? traceToLanes(apiTrace, id) : [])
    : buildTraces(state, id)

  return (
    <div data-testid="page-timeline">
      <SectionHead
        en="Conversation Timeline"
        cn="对话时间轴"
        meta={historical ? `历史回放 · ${session.slice(0, 12)}` : `${lanes.length} 段对话 · 复盘台`}
      />
      <p className="mb-4 max-w-[680px] text-[12px] leading-5 text-mid">
        把一次对话里 agent 依次做了什么,按会话折成竖向泳道——工具节点、谁拍的板、违规红点,
        以及跨步骤的<span className="text-mviolet">数据流疑点连线(读密钥→外发)</span>。这是运行时
        证据的可解释回放。{historical && ' (回放历史会话)'}
      </p>
      <TimelineView
        lanes={lanes}
        empty={historical
          ? '该历史会话暂无可回放事件。'
          : '连接 agent 后,工具调用会在此按对话折成时间轴。'}
      />
    </div>
  )
}
