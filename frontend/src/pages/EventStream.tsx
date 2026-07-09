import { useEffect, useMemo, useRef, useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { useDash } from '../lib/dash'
import { eventsForHost } from '../lib/store'
import { ToolCallCard } from '../components/ToolCallCard'
import { ApiCallCard } from '../components/ApiCallCard'
import type { EventItem } from '../lib/store'
import { requestNotifyPermission, usePendingNotify } from '../lib/useNotify'
import { inputCls as inputClsBase } from '../components/bmw'

// 按 AgentJudge 裁决/违规类别分(不再按 工具 vs API 的技术维度)
type Filter = 'all' | 'ghost' | 'obligation' | 'exfil' | 'honeytoken' | 'pending' | 'allowed'

const FILTERS: { v: Filter; label: string }[] = [
  { v: 'all', label: '全部' },
  { v: 'ghost', label: '越权' },
  { v: 'obligation', label: '跳步' },
  { v: 'exfil', label: '外泄' },
  { v: 'honeytoken', label: '诱捕' },
  { v: 'pending', label: '待人工' },
  { v: 'allowed', label: '已放行' },
]

function matches(it: EventItem, s: string): boolean {
  if (!s) return true
  const hay =
    it.kind === 'tool'
      ? `${it.toolName} ${it.hostName ?? ''} ${it.decisionReason ?? ''} ${it.toolCallId}`
      : `${it.provider} ${it.model} ${it.hostName ?? ''} ${it.runId}`
  return hay.toLowerCase().includes(s)
}

export function EventStream() {
  const { id = '' } = useParams<{ id: string }>()
  const { state, sendDecision } = useDash()
  const [q, setQ] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [paused, setPaused] = useState(false)
  // 视图档:速览(一眼看动作,藏 LLM 卡)/ 详查(展开原因参数)/ 溯源(含 LLM 调用与 token)
  const [mode, setMode] = useState<'glance' | 'detail' | 'trace'>('glance')

  // Scope to the current host only.
  const hostItems = useMemo(() => eventsForHost(state, id), [state, id])

  // Freeze the displayed list while paused so it doesn't jump as events arrive.
  const frozen = useRef<EventItem[]>(hostItems)
  if (!paused) frozen.current = hostItems
  const source = paused ? frozen.current : hostItems

  const pending = useMemo(
    () => hostItems.filter((it) => it.kind === 'tool' && it.status === 'analyzed'),
    [hostItems],
  )
  const topPending = pending[0]
  usePendingNotify(pending.length, topPending && topPending.kind === 'tool' ? topPending.toolCallId : undefined)
  useEffect(() => { requestNotifyPermission() }, [])

  // Hotkeys: A approve / D deny the most-recent pending ask.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')) return
      if (!topPending || topPending.kind !== 'tool') return
      const k = e.key.toLowerCase()
      if (k === 'a') { e.preventDefault(); sendDecision(topPending.toolCallId, topPending.hostId, 'allow') }
      else if (k === 'd') { e.preventDefault(); sendDecision(topPending.toolCallId, topPending.hostId, 'refuse') }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [topPending, sendDecision])

  const list = useMemo(() => {
    const s = q.trim().toLowerCase()
    let xs = source.filter((it) => matches(it, s))
    // 速览/详查:藏掉 LLM API 卡(技术遥测),只看动作;溯源才显示全部
    if (mode !== 'trace') xs = xs.filter((it) => it.kind === 'tool')
    if (filter === 'ghost') xs = xs.filter((it) => it.kind === 'tool' && it.violation?.kind === 'ghost_capability')
    else if (filter === 'obligation') xs = xs.filter((it) => it.kind === 'tool' && it.violation?.kind === 'obligation_violation')
    else if (filter === 'exfil') xs = xs.filter((it) => it.kind === 'tool' && it.decidedBy === 'dataflow')
    else if (filter === 'honeytoken') xs = xs.filter((it) => it.kind === 'tool' && (it.violation?.kind === 'honeytoken' || it.decidedBy === 'honeytoken'))
    else if (filter === 'pending') xs = xs.filter((it) => it.kind === 'tool' && it.status === 'analyzed')
    else if (filter === 'allowed') xs = xs.filter((it) => it.kind === 'tool' && it.status === 'resolved' && it.decision === 'allow')
    // Pin awaiting-decision cards to the top, otherwise newest-first by seq.
    return [...xs].sort((a, b) => {
      const pa = a.kind === 'tool' && a.status === 'analyzed' ? 1 : 0
      const pb = b.kind === 'tool' && b.status === 'analyzed' ? 1 : 0
      return pb - pa || b.createdAt - a.createdAt
    })
  }, [source, q, filter, mode])
  // 复用设计系统的 inputCls(蓝色焦点边),覆盖为工具栏紧凑尺寸
  const inputCls = `${inputClsBase} w-56 py-1.5 text-[12px]`

  return (
    <div data-testid="page-event-stream">
      {/* Pending-ask bar */}
      {pending.length > 0 && (
        <div className="mb-4 flex items-center justify-between gap-4 border border-samber/50 bg-samber/10 px-4 py-2.5">
          <div className="flex items-center gap-2.5">
            <span className="h-2 w-2 rounded-full bg-samber animate-dot-pulse" />
            <span className="text-[12px] font-bold text-samber tnum">{pending.length} 待人工复核</span>
            <span className="text-[11px] font-light text-mid">
              按 <kbd className="border border-line bg-surf2 px-1 font-mono text-[10px] text-ink">A</kbd> 批准 ·{' '}
              <kbd className="border border-line bg-surf2 px-1 font-mono text-[10px] text-ink">D</kbd> 拒绝最新一条
            </span>
          </div>
          <button onClick={() => setFilter('pending')} className="shrink-0 border border-samber/50 px-2.5 py-1 text-[10px] font-bold uppercase tracking-label text-samber transition hover:bg-samber/15">只看待处理</button>
        </div>
      )}

      {/* Toolbar */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5">
          {FILTERS.map((f) => (
            <button
              key={f.v}
              onClick={() => setFilter(f.v)}
              className={`border px-2.5 py-1 text-[11px] font-semibold uppercase tracking-label transition ${
                filter === f.v ? 'border-mid bg-surf3 text-ink' : 'border-line bg-surf1 text-mid hover:text-ink'
              }`}
            >
              {f.label}
              {f.v === 'pending' && pending.length > 0 ? ` ${pending.length}` : ''}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          {/* 视图档:速览 / 详查 / 溯源 */}
          <div className="flex overflow-hidden rounded-pill border border-line">
            {([['glance', '速览'], ['detail', '详查'], ['trace', '溯源']] as const).map(([m, label]) => (
              <button
                key={m}
                onClick={() => setMode(m)}
                className={`px-3 py-1.5 text-[12px] font-semibold transition ${mode === m ? 'bg-accent text-white' : 'bg-white text-mid hover:text-ink'}`}
              >
                {label}
              </button>
            ))}
          </div>
          <Link
            to="timeline"
            className="text-[12px] font-semibold text-accent transition hover:text-accent-focus"
          >
            在时间轴中查看 ↗
          </Link>
          <input className={inputCls} placeholder="搜索 工具 / 主机 / 模型…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="搜索事件" />
          <button
            onClick={() => setPaused((p) => !p)}
            className={`border px-3 py-1.5 text-[11px] font-bold uppercase tracking-label transition ${
              paused ? 'border-samber/50 bg-samber/10 text-samber' : 'border-line bg-surf1 text-mid hover:text-ink'
            }`}
          >
            {paused ? '▶ 已暂停' : '⏸ 暂停滚动'}
          </button>
        </div>
      </div>

      {/* List */}
      {hostItems.length === 0 ? (
        <div className="flex flex-col items-center py-32 text-center">
          <span className="mb-7 block h-[2px] w-16 bg-accent" />
          <p className="font-mono text-[12px] font-bold uppercase tracking-[0.3em] text-ink">
            <span className="mr-1 inline-block h-2 w-2 rounded-full bg-sgreen animate-dot-pulse align-middle" /> Awaiting Events
          </p>
          <p className="mt-2.5 font-mono text-[11px] uppercase tracking-[0.2em] text-low">监听集群工具调用与 LLM API…</p>
        </div>
      ) : list.length === 0 ? (
        <div className="border border-line bg-surf1 p-10 text-center text-[12px] font-light text-low">无匹配事件</div>
      ) : (
        <div>
          {list.map((it) =>
            it.kind === 'tool' ? (
              <ToolCallCard
                key={'t' + it.toolCallId + it.createdAt}
                ev={it}
                compact={mode === 'glance'}
                onDecision={(d) => sendDecision(it.toolCallId, it.hostId, d)}
              />
            ) : (
              <ApiCallCard key={'a' + it.runId + it.createdAt} ev={it} />
            ),
          )}
        </div>
      )}
    </div>
  )
}
