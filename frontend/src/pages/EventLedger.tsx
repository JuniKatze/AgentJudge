import { AnimatePresence, motion } from 'motion/react'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import Icon from '../components/Icon'
import PageHeader from '../components/PageHeader'
import QueryError from '../components/QueryError'
import { getRuntimeEvents, resolveReview, type EventLedgerSnapshot } from '../lib/api'
import { useAuth } from '../lib/auth-context'
import { useDash } from '../lib/dash-context'
import type { EventItem, ToolEvent } from '../lib/store'
import type { ReviewItem, ReviewPriority } from '../lib/types'
import { APPROVAL_TICK_MS } from '../lib/time-budget'
import { toast } from '../lib/toast-store'
import { useDialogFocus } from '../lib/dialog'

type View = 'all' | 'pending' | 'resolved'
type Filters = {
  time: string
  group: string
  host: string
  risk: string
  decision: string
  review: string
  source: string
  query: string
}

const EMPTY_FILTERS: Filters = {
  time: '1h', group: '', host: '', risk: '', decision: '', review: '', source: '', query: '',
}
const RANGE_MS: Record<string, number> = {
  '1h': 60 * 60 * 1000,
  '24h': 24 * 60 * 60 * 1000,
  '7d': 7 * 24 * 60 * 60 * 1000,
}
const SEVERITY_TEXT: Record<string, string> = { critical: '严重', high: '高危', medium: '中危', low: '低危' }
const PRIORITY_TEXT: Record<ReviewPriority, string> = {
  none: '无需复核', routine: '24h 内复核', urgent: '1h 内复核', critical: '即时复核',
}
const RESOLUTION_TEXT: Record<string, string> = {
  confirmed: '确认系统判断',
  rejected: '不认同，应该更严格',
  false_positive: '误报，系统判断过严',
  suggest_rule: '建议沉淀为规则',
}

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}

function eventKey(item: EventItem) {
  return item.kind === 'tool' ? `tool-${item.toolCallId}` : `api-${item.hostId}-${item.runId}`
}

function severity(item: EventItem) {
  if (item.kind === 'api') return item.hiddenAlert ? 'high' : 'low'
  return item.analysis?.severity || (item.violation ? 'high' : 'low')
}

function command(item: EventItem) {
  if (item.kind === 'api') return `${item.provider} / ${item.model}`
  const args = object(item.params)
  return String(args.cmdline || args.command || args.path || item.toolName)
}

function group(item: EventItem) {
  return item.groupName || item.groupId || '未分组'
}

function actor(item: EventItem) {
  return item.kind === 'tool' ? item.agentId || item.principal || '未知用户' : item.principal || '未知用户'
}

function source(item: EventItem) {
  if (item.kind === 'api') return '模型观察'
  if (item.decidedBy === 'contract' || item.analysis?.watcherDecision === 'contract' || item.violation) return 'Skill 契约'
  if (item.decidedBy === 'dataflow' || item.analysis?.watcherDecision === 'dataflow') return '数据流策略'
  if (['rules', 'scanner'].includes(item.decidedBy || '') || item.analysis?.watcherDecision === 'rule') return '确定性规则'
  if (['pointer_timeout', 'backend_timeout', 'audit'].includes(item.decidedBy || '')) return '安全回退'
  if (item.decidedBy === 'watcher' || item.analysis?.watcherDecision === 'watcher') return 'Watcher'
  return '默认策略'
}

function formatTime(value: string) {
  const parsed = Date.parse(value)
  if (!Number.isFinite(parsed)) return '—'
  return new Date(parsed).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}

function priorityLabel(priority?: string) {
  return PRIORITY_TEXT[(priority as ReviewPriority) || 'none'] || '—'
}

function reviewState(item: EventItem, review?: ReviewItem) {
  if (item.kind === 'api') return 'not_applicable'
  return review?.state || 'none'
}

function Risk({ level }: { level: string }) {
  const dot = level === 'critical' || level === 'high' ? 'bg-danger' : level === 'medium' ? 'bg-warning' : 'bg-success'
  return <span className="inline-flex items-center gap-1.5"><span className={`h-1.5 w-1.5 rounded-full ${dot}`} />{SEVERITY_TEXT[level] || level}</span>
}

function DecisionBadge({ item }: { item: EventItem }) {
  if (item.kind === 'api') return <span className="text-text-muted">观察</span>
  if (item.status !== 'resolved') return <StateBadge tone="warning">研判中</StateBadge>
  return item.decision === 'allow'
    ? <StateBadge tone="success">放行</StateBadge>
    : <StateBadge tone="danger">阻断</StateBadge>
}

function ReviewBadge({ item, review }: { item: EventItem; review?: ReviewItem }) {
  const state = reviewState(item, review)
  if (state === 'pending') return <StateBadge tone="warning">待复核</StateBadge>
  if (state === 'resolved') return <StateBadge tone="success">已复核</StateBadge>
  if (state === 'none') return <StateBadge tone="neutral">无需复核</StateBadge>
  return <span className="text-text-muted">—</span>
}

function StateBadge({ tone, children }: { tone: 'success' | 'danger' | 'warning' | 'neutral'; children: React.ReactNode }) {
  const classes = {
    success: 'bg-success-light text-success',
    danger: 'bg-danger-light text-danger',
    warning: 'bg-warning-light text-signal-amber',
    neutral: 'bg-bg-subtle text-text-muted',
  }
  return <span className={`inline-flex rounded px-1.5 py-0.5 text-[10px] font-semibold ${classes[tone]}`}>{children}</span>
}

export default function EventLedger() {
  const { state, connected, protocolError } = useDash()
  const { user } = useAuth()
  const reviewParam = useMemo(() => typeof window === 'undefined' ? '' : new URLSearchParams(window.location.search).get('review') || '', [])
  const canResolve = !user?.role || user.role === 'admin' || user.role === 'auditor'
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS)
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS)
  const [view, setView] = useState<View>(reviewParam ? 'pending' : 'all')
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [refreshMs, setRefreshMs] = useState(5000)
  const [syncOpen, setSyncOpen] = useState(false)
  const [pageSize, setPageSize] = useState(20)
  const [page, setPage] = useState(1)
  const [selectedKey, setSelectedKey] = useState(reviewParam ? `tool-${reviewParam}` : '')
  const [inspectorOpen, setInspectorOpen] = useState(() => typeof window === 'undefined' || window.innerWidth >= 1280)
  const [reviewFor, setReviewFor] = useState<ReviewItem | null>(null)
  const [resolution, setResolution] = useState<'confirmed' | 'rejected' | 'false_positive' | 'suggest_rule'>('confirmed')
  const [note, setNote] = useState('')
  const [resolving, setResolving] = useState(false)
  const [extraPages, setExtraPages] = useState<EventLedgerSnapshot[]>([])
  const [loadingMore, setLoadingMore] = useState(false)
  const [now, setNow] = useState(Date.now())

  const { data: ledgerData, isLoading: eventsLoading, isError: eventsError, refetch: refetchEvents } = useQuery({
    queryKey: ['runtime-events', filters.time],
    queryFn: () => getRuntimeEvents(filters.time),
    // Older pages belong to the cursor's repeatable snapshot. Mixing them with
    // a refreshed first page would produce an internally inconsistent ledger.
    refetchInterval: autoRefresh && extraPages.length === 0 ? refreshMs : false,
  })
  const reviews = useMemo(
    () => [...(ledgerData?.reviews || []), ...extraPages.flatMap((page) => page.reviews)],
    [ledgerData, extraPages],
  )
  const lastPage = extraPages.at(-1) || ledgerData

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), APPROVAL_TICK_MS)
    return () => window.clearInterval(timer)
  }, [])

  const allEvents = useMemo(() => {
    const byKey = new Map<string, EventItem>()
    ;[
      ...(ledgerData?.events || []),
      ...extraPages.flatMap((page) => page.events),
    ].forEach((item) => byKey.set(eventKey(item), item))
    if (extraPages.length === 0) {
      state.items.forEach((item) => {
        const previous = byKey.get(eventKey(item))
        if (previous?.kind === 'tool' && item.kind === 'tool' && previous.version !== undefined && (item.version === undefined || previous.version > item.version)) return
        byKey.set(eventKey(item), item)
      })
    }
    return [...byKey.values()]
  }, [ledgerData, extraPages, state.items])

  const reviewById = useMemo(() => new Map(reviews.map((item) => [item.tool_call_id, item])), [reviews])
  const rangeEnd = extraPages.length > 0 && ledgerData?.snapshot_until
    ? Date.parse(ledgerData.snapshot_until)
    : now
  const inRange = useMemo(() => allEvents.filter((item) => {
    const timestamp = Date.parse(item.timestamp)
    return Number.isFinite(timestamp) && timestamp <= rangeEnd && timestamp >= rangeEnd - (RANGE_MS[filters.time] || RANGE_MS['1h'])
  }), [allEvents, filters.time, rangeEnd])
  const hosts = useMemo(() => [...new Set(inRange.map((item) => item.hostName || item.hostId).filter(Boolean))], [inRange])
  const groups = useMemo(() => [...new Set(inRange.map(group))], [inRange])
  const sources = useMemo(() => [...new Set(inRange.map(source))], [inRange])

  const matched = useMemo(() => inRange.filter((item) => {
    if (filters.host && (item.hostName || item.hostId) !== filters.host) return false
    if (filters.group && group(item) !== filters.group) return false
    if (filters.risk && severity(item) !== filters.risk) return false
    if (filters.source && source(item) !== filters.source) return false
    if (filters.decision && (item.kind !== 'tool' || item.decision !== filters.decision)) return false
    if (filters.review) {
      const related = item.kind === 'tool' ? reviewById.get(item.toolCallId) : undefined
      if (reviewState(item, related) !== filters.review) return false
    }
    if (filters.query) {
      const haystack = `${command(item)} ${item.hostName || ''} ${group(item)} ${actor(item)} ${item.sessionId || ''} ${item.kind === 'tool' ? item.toolCallId : item.runId}`.toLowerCase()
      if (!haystack.includes(filters.query.toLowerCase())) return false
    }
    return true
  }), [inRange, filters, reviewById])

  const rows = useMemo(() => matched.filter((item) => {
    if (view === 'all') return true
    if (item.kind !== 'tool') return false
    return reviewById.get(item.toolCallId)?.state === view
  }).sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp) || b.createdAt - a.createdAt), [matched, view, reviewById])

  const inRangeToolIds = new Set(inRange.filter((item) => item.kind === 'tool').map((item) => item.toolCallId))
  const scopedReviews = reviews.filter((item) => inRangeToolIds.has(item.tool_call_id))
  const pendingCount = scopedReviews.filter((item) => item.state === 'pending').length
  const resolvedCount = scopedReviews.filter((item) => item.state === 'resolved').length
  const blockedCount = inRange.filter((item) => item.kind === 'tool' && item.decision === 'deny').length
  const modelCount = inRange.filter((item) => item.kind === 'api').length
  const pageCount = Math.max(1, Math.ceil(rows.length / pageSize))
  const start = (page - 1) * pageSize
  const visible = rows.slice(start, start + pageSize)
  const selected = rows.find((item) => eventKey(item) === selectedKey) || rows[0]
  const selectedReview = selected?.kind === 'tool' ? reviewById.get(selected.toolCallId) : undefined
  const syncError = eventsError || !connected || protocolError

  useEffect(() => setPage(1), [filters, pageSize, view])
  useEffect(() => { if (page > pageCount) setPage(pageCount) }, [page, pageCount])
  useEffect(() => setExtraPages([]), [filters.time])

  const select = (item: EventItem) => {
    setSelectedKey(eventKey(item))
    setInspectorOpen(true)
  }

  const openReview = (item: ReviewItem) => {
    setReviewFor(item)
    setResolution('confirmed')
    setNote('')
  }

  const submitReview = async () => {
    if (!reviewFor || resolving) return
    setResolving(true)
    try {
      await resolveReview(reviewFor.tool_call_id, resolution, note.trim())
      setExtraPages([])
      await refetchEvents()
      setReviewFor(null)
      toast('复核已记录，事件仍保留在台账中', 'ok')
    } catch (error) {
      toast(error instanceof Error ? error.message : '复核记录失败', 'error')
    } finally {
      setResolving(false)
    }
  }

  const refreshLedger = async () => {
    setExtraPages([])
    await refetchEvents()
  }

  const loadMore = async () => {
    if (!lastPage?.next_cursor || loadingMore) return
    setLoadingMore(true)
    try {
      const next = await getRuntimeEvents(filters.time, 200, lastPage.next_cursor)
      setExtraPages((pages) => [...pages, next])
    } catch (error) {
      toast(error instanceof Error ? error.message : '较早事件加载失败', 'error')
    } finally {
      setLoadingMore(false)
    }
  }

  const reset = () => {
    setDraft(EMPTY_FILTERS)
    setFilters(EMPTY_FILTERS)
    setView('all')
  }

  return (
    <div className="flex min-h-full bg-card" data-testid="page-event-ledger">
      <main className="min-w-0 flex-1 p-5 md:p-7">
        <PageHeader title="事件台账">
          按时间记录自动裁决与模型观察事件；人工复核只补充审计结论，不改变已经执行的裁决事实。
        </PageHeader>
        {eventsError && <QueryError message="历史事件加载失败；表格中可能只有当前浏览器收到的实时事件。" retry={() => { void refreshLedger() }} />}

        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border sm:grid-cols-5">
          <Metric label="范围内事件" value={Math.max(ledgerData?.available ?? 0, inRange.length)} tone="primary" />
          <Metric label="待复核" value={pendingCount} tone="warning" />
          <Metric label="已复核" value={resolvedCount} tone="success" />
          <Metric label="自动阻断" value={blockedCount} tone="danger" />
          <Metric label="模型观察" value={modelCount} />
        </div>

        {lastPage?.truncated && (
          <div role="status" className="mt-3 flex items-center justify-between gap-3 rounded-md border border-warning/30 bg-warning-light px-3 py-2 text-xs text-signal-amber">
            <span>当前显示已载入记录，仍有更早事件。总览数字会随加载继续更新。</span>
            <button type="button" onClick={() => void loadMore()} disabled={loadingMore} className="shrink-0 font-semibold text-primary hover:underline disabled:opacity-50">
              {loadingMore ? '加载中…' : '加载更多'}
            </button>
          </div>
        )}

        <div className="mt-5 flex flex-col gap-3 border-b border-border sm:flex-row sm:items-end sm:justify-between">
          <div className="flex items-center gap-1">
            {([
              ['all', '全部', inRange.length],
              ['pending', '待复核', pendingCount],
              ['resolved', '已复核', resolvedCount],
            ] as const).map(([id, label, count]) => (
              <button key={id} type="button" onClick={() => setView(id)} className={`relative px-4 py-2.5 text-xs font-semibold ${view === id ? 'text-primary' : 'text-text-secondary hover:text-text'}`}>
                {label}<span className="ml-1.5 rounded bg-bg-subtle px-1.5 py-0.5 font-mono text-[9px] text-text-muted">{count}</span>
                {view === id && <span className="absolute inset-x-3 bottom-[-1px] h-0.5 bg-primary" />}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2 pb-2 text-xs">
            <div className="relative">
              <button type="button" onClick={() => setSyncOpen((value) => !value)} className={`flex h-8 items-center gap-2 rounded-md border bg-card px-3 ${syncError ? 'border-danger/40 text-danger' : 'border-border text-text-secondary hover:border-primary'}`} aria-expanded={syncOpen}>
                <span className={`h-1.5 w-1.5 rounded-full ${syncError ? 'bg-danger' : 'bg-success'}`} />
                {syncError ? '同步异常' : '实时同步正常'}<Icon name="settings" size={13} />
              </button>
              {syncOpen && <SyncPanel connected={connected} protocolError={protocolError} ledgerError={eventsError} autoRefresh={autoRefresh} refreshMs={refreshMs} paginationPaused={extraPages.length > 0} onAutoRefresh={setAutoRefresh} onRefreshMs={setRefreshMs} onRefresh={() => { void refreshLedger() }} />}
            </div>
            {!inspectorOpen && <button type="button" onClick={() => setInspectorOpen(true)} className="h-8 rounded-md border border-border px-3 text-primary hover:border-primary">事件详情</button>}
          </div>
        </div>

        <div className="mt-4 rounded-md border border-border bg-bg-subtle p-2.5">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            <FilterSelect label="时间范围" value={draft.time} onChange={(value) => setDraft({ ...draft, time: value })} allowAll={false} options={[[ '1h', '近 1 小时'], ['24h', '近 24 小时'], ['7d', '近 7 天']]} />
            <FilterSelect label="主机组" value={draft.group} onChange={(value) => setDraft({ ...draft, group: value })} options={groups.map((value) => [value, value])} />
            <FilterSelect label="主机" value={draft.host} onChange={(value) => setDraft({ ...draft, host: value })} options={hosts.map((value) => [value, value])} />
            <FilterSelect label="风险等级" value={draft.risk} onChange={(value) => setDraft({ ...draft, risk: value })} options={[[ 'critical', '严重'], ['high', '高危'], ['medium', '中危'], ['low', '低危']]} />
            <FilterSelect label="自动裁决" value={draft.decision} onChange={(value) => setDraft({ ...draft, decision: value })} options={[[ 'allow', '放行'], ['deny', '阻断']]} />
            <FilterSelect label="复核状态" value={draft.review} onChange={(value) => setDraft({ ...draft, review: value })} options={[[ 'pending', '待复核'], ['resolved', '已复核'], ['none', '无需复核']]} />
            <FilterSelect label="事件来源" value={draft.source} onChange={(value) => setDraft({ ...draft, source: value })} options={sources.map((value) => [value, value])} />
            <label className="col-span-2 block min-w-0"><span className="mb-1 block text-[10px] text-text-muted">关键词</span><input value={draft.query} onChange={(event) => setDraft({ ...draft, query: event.target.value })} className="h-8 w-full rounded-md border border-border bg-card px-2.5 text-xs outline-none focus:border-primary" placeholder="命令 / 工具 / 会话" /></label>
            <div className="col-span-2 flex items-end justify-end gap-2"><button type="button" onClick={reset} className="h-8 rounded-md border border-border bg-card px-4 text-xs text-text-secondary hover:border-primary hover:text-primary">重置</button><button type="button" onClick={() => setFilters(draft)} className="h-8 rounded-md bg-primary px-4 text-xs font-medium text-white hover:bg-primary-hover">筛选</button></div>
          </div>
        </div>

        <section className="mt-4" aria-label="事件记录">
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full min-w-[980px] border-collapse text-left text-[11px]">
              <thead className="bg-bg-subtle text-text-secondary"><tr><Th>时间</Th><Th>严重度</Th><Th>自动裁决</Th><Th>复核状态</Th><Th>会话</Th><Th>主机</Th><Th>命令 / 工具</Th><Th>事件来源</Th></tr></thead>
              <tbody>
                {visible.map((item) => {
                  const related = item.kind === 'tool' ? reviewById.get(item.toolCallId) : undefined
                  return <tr key={eventKey(item)} tabIndex={0} aria-selected={selected != null && eventKey(selected) === eventKey(item)} onClick={() => select(item)} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(item) } }} className={`cursor-pointer border-t border-border transition-colors hover:bg-bg-subtle focus:outline focus:outline-2 focus:-outline-offset-2 focus:outline-primary ${selected && eventKey(selected) === eventKey(item) ? 'bg-primary-pale outline outline-1 -outline-offset-1 outline-primary/60' : 'bg-card'}`}>
                    <Td>{formatTime(item.timestamp)}</Td><Td><Risk level={severity(item)} /></Td><Td><DecisionBadge item={item} /></Td><Td><ReviewBadge item={item} review={related} /></Td><Td mono>{item.sessionId || '—'}</Td><Td>{item.hostName || item.hostId || '—'}</Td><Td mono>{command(item)}</Td><Td>{source(item)}</Td>
                  </tr>
                })}
                {eventsLoading && <tr><td colSpan={8} className="px-4 py-14 text-center text-xs text-text-muted">正在加载事件台账…</td></tr>}
                {!eventsLoading && !rows.length && <tr><td colSpan={8} className="px-4 py-14 text-center text-xs text-text-muted">没有符合当前条件的事件；调整时间范围或清除筛选条件后重试</td></tr>}
              </tbody>
            </table>
          </div>
          <Pagination total={rows.length} page={page} pageCount={pageCount} pageSize={pageSize} onPage={setPage} onPageSize={setPageSize} />
        </section>
      </main>

      <AnimatePresence>
        {inspectorOpen && <motion.aside initial={{ x: 24, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 24, opacity: 0 }} transition={{ duration: .16 }} className="fixed bottom-0 right-0 top-[52px] z-30 w-[336px] overflow-y-auto border-l border-border bg-card shadow-xl xl:sticky xl:top-0 xl:z-auto xl:h-[calc(100vh-52px)] xl:self-start xl:shadow-none"><Inspector item={selected} review={selectedReview} canResolve={canResolve} onReview={openReview} onClose={() => setInspectorOpen(false)} /></motion.aside>}
      </AnimatePresence>

      {reviewFor && <ReviewDialog review={reviewFor} resolution={resolution} note={note} resolving={resolving} onResolution={setResolution} onNote={setNote} onClose={() => setReviewFor(null)} onSubmit={() => void submitReview()} />}
    </div>
  )
}

function Metric({ label, value, tone = 'default' }: { label: string; value: number; tone?: 'default' | 'primary' | 'warning' | 'success' | 'danger' }) {
  const color = { default: 'text-text', primary: 'text-primary', warning: 'text-warning', success: 'text-success', danger: 'text-danger' }[tone]
  return <div className="bg-card px-4 py-4 last:col-span-2 sm:last:col-span-1"><div className={`font-mono text-2xl font-semibold leading-none tabular-nums ${color}`}>{value}</div><div className="mt-2 text-[11px] text-text-muted">{label}</div></div>
}

function FilterSelect({ label, value, onChange, options, allowAll = true }: { label: string; value: string; onChange: (value: string) => void; options: string[][]; allowAll?: boolean }) {
  return <label className="block min-w-0"><span className="mb-1 block text-[10px] text-text-muted">{label}</span><select value={value} onChange={(event) => onChange(event.target.value)} className="h-8 w-full rounded-md border border-border bg-card px-2 text-xs outline-none focus:border-primary">{allowAll && <option value="">全部</option>}{options.map(([id, text]) => <option key={id} value={id}>{text}</option>)}</select></label>
}

function Th({ children }: { children: React.ReactNode }) { return <th className="whitespace-nowrap px-3 py-2.5 font-medium">{children}</th> }
function Td({ children, mono }: { children: React.ReactNode; mono?: boolean }) { return <td className={`max-w-[190px] truncate whitespace-nowrap px-3 py-2.5 text-text-secondary ${mono ? 'font-mono text-[10px] text-text' : ''}`}>{children}</td> }

function Pagination({ total, page, pageCount, pageSize, onPage, onPageSize }: { total: number; page: number; pageCount: number; pageSize: number; onPage: (page: number) => void; onPageSize: (size: number) => void }) {
  const start = (page - 1) * pageSize
  return <div className="flex flex-col gap-2 py-3 text-[11px] text-text-secondary sm:flex-row sm:items-center sm:justify-between"><span>{total ? `显示第 ${start + 1}–${Math.min(start + pageSize, total)} 条，共 ${total} 条` : '共 0 条'}</span><div className="flex items-center gap-2"><label className="inline-flex items-center gap-1.5">每页<select value={pageSize} onChange={(event) => onPageSize(Number(event.target.value))} className="h-7 rounded-md border border-border bg-card px-2"><option value={20}>20 条</option><option value={50}>50 条</option><option value={100}>100 条</option></select></label><button type="button" disabled={page <= 1} onClick={() => onPage(page - 1)} className="h-7 rounded-md border border-border px-2.5 disabled:opacity-40">上一页</button><span>第 {page} / {pageCount} 页</span><button type="button" disabled={page >= pageCount} onClick={() => onPage(page + 1)} className="h-7 rounded-md border border-border px-2.5 disabled:opacity-40">下一页</button></div></div>
}

function SyncPanel({ connected, protocolError, ledgerError, autoRefresh, refreshMs, paginationPaused, onAutoRefresh, onRefreshMs, onRefresh }: { connected: boolean; protocolError: boolean; ledgerError: boolean; autoRefresh: boolean; refreshMs: number; paginationPaused: boolean; onAutoRefresh: (value: boolean) => void; onRefreshMs: (value: number) => void; onRefresh: () => void }) {
  return <div className="absolute right-0 top-9 z-20 w-60 rounded-md border border-border bg-card p-3 text-xs shadow-lg">
    <div className="mb-3 font-medium text-text">数据同步</div>
    <div className="space-y-2 border-b border-border pb-3 text-text-secondary">
      <SyncRow label={protocolError ? '实时消息协议' : '实时事件通道'} ok={connected && !protocolError} />
      <SyncRow label="统一审计快照" ok={!ledgerError} />
    </div>
    {paginationPaused && <p className="mt-3 rounded bg-bg-subtle px-2 py-1.5 text-[10px] leading-4 text-text-muted">正在查看同一历史快照，自动同步已暂停。立即同步会回到最新事件。</p>}
    <div className="mt-3 flex items-center justify-between"><span>自动同步</span><button type="button" onClick={() => onAutoRefresh(!autoRefresh)} className={`relative h-5 w-9 rounded-full transition-colors ${autoRefresh ? 'bg-primary' : 'bg-border-strong'}`} aria-pressed={autoRefresh}><span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${autoRefresh ? 'left-[18px]' : 'left-0.5'}`} /></button></div>
    <label className="mt-3 block"><span className="mb-1.5 block text-text-muted">同步频率</span><select value={refreshMs} disabled={!autoRefresh || paginationPaused} onChange={(event) => onRefreshMs(Number(event.target.value))} className="field h-8 min-h-0 py-1"><option value={5000}>5 秒</option><option value={10000}>10 秒</option><option value={30000}>30 秒</option></select></label>
    <button type="button" onClick={onRefresh} className="mt-3 w-full rounded-md border border-border px-2 py-1.5 text-primary hover:border-primary">立即同步</button>
  </div>
}

function SyncRow({ label, ok }: { label: string; ok: boolean }) {
  return <div className="flex items-center justify-between"><span>{label}</span><span className={ok ? 'text-success' : 'text-danger'}>{ok ? '正常' : '异常'}</span></div>
}

function Inspector({ item, review, canResolve, onReview, onClose }: { item?: EventItem; review?: ReviewItem; canResolve: boolean; onReview: (review: ReviewItem) => void; onClose: () => void }) {
  if (!item) return <div className="p-5"><div className="flex items-center justify-between"><h2 className="font-semibold">事件详情</h2><button type="button" onClick={onClose} className="text-primary">收起</button></div><p className="mt-10 text-center text-xs text-text-muted">选择事件查看详情</p></div>
  const args = item.kind === 'tool' ? object(item.params) : {}
  const level = severity(item)
  const ruleId = item.kind === 'tool' ? item.violation?.rule || item.rule?.id || item.ruleHit || '' : ''
  const isPendingReview = review?.state === 'pending'
  return <div className="min-h-full pb-20">
    <div className="sticky top-0 z-10 flex h-14 items-center justify-between border-b border-border bg-card px-4"><h2 className="font-semibold">事件详情</h2><button type="button" onClick={onClose} className="text-xs text-primary">收起</button></div>
    <div className="border-b border-border px-4 py-3"><div className="flex flex-wrap items-center gap-2"><Risk level={level} /><span className="h-4 w-px bg-border" /><DecisionBadge item={item} /><ReviewBadge item={item} review={review} /></div></div>
    <InspectorSection title="事件概览"><DetailRows rows={[[ '发生时间', formatTime(item.timestamp) ], ['事件类型', item.kind === 'tool' ? `工具调用 · ${item.toolName}` : '模型调用'], ['事件 ID', item.kind === 'tool' ? item.toolCallId : item.runId], ['会话 ID', item.sessionId || '—'], ['主机', item.hostName || item.hostId || '—'], ['主机组', group(item)], ['发起人', actor(item)], ['命令 / 工具', command(item)], ['工作目录', item.kind === 'tool' ? String(args.cwd || args.path || '—') : '—']]}/></InspectorSection>
    {item.kind === 'tool' && <InspectorSection title="自动决策链"><DecisionTimeline item={item} ruleId={ruleId} /></InspectorSection>}
    {item.kind === 'tool' && <InspectorSection title="证据与上下文"><DetailRows rows={[[ '判定理由', item.analysis?.reasoning || item.analysis?.reason || item.decisionReason || '未记录理由' ], ['置信度', item.analysis?.confidence != null ? `${Math.round(item.analysis.confidence * 100)}%` : '—'], ['裁决来源', source(item)], ['策略配置', item.configVersion || (item.rule?.version != null ? `${item.rule.id} · v${item.rule.version}` : '—')], ['处理耗时', item.durationMs != null ? `${item.durationMs} ms` : '—'], ['复核优先级', priorityLabel(item.reviewPriority || item.analysis?.reviewPriority)], ['会话关联', item.sessionReliable === true ? '可靠' : item.sessionReliable === false ? '回退关联' : item.sessionSource || '—'], ['Pointer 应用', item.deliveryApplied === true ? '已确认应用' : item.deliveryAcknowledged === true ? '已确认未应用' : item.deliveryAcknowledged === false ? '未收到确认' : '—']]}/></InspectorSection>}
    {review && <InspectorSection title={review.state === 'pending' ? '人工复核' : '复核记录'}><DetailRows rows={[[ '状态', review.state === 'pending' ? '待复核' : '已复核' ], ['目标时限', review.state === 'pending' ? priorityLabel(review.priority) : '已完成'], ['系统结论', review.decision === 'allow' ? '放行' : '阻断'], ['复核结论', review.resolution ? RESOLUTION_TEXT[review.resolution] || review.resolution : '—'], ['复核人', review.resolved_by || '—'], ['复核时间', review.resolved_at ? formatTime(review.resolved_at) : '—'], ['备注', review.note || '—']]}/></InspectorSection>}
    <InspectorSection title="关联记录"><div className="space-y-2 text-xs">{item.sessionId ? <Link to={`/sessions/${encodeURIComponent(item.sessionId)}`} className="flex items-center justify-between rounded-md border border-border px-3 py-2 text-text-secondary hover:border-primary hover:text-primary"><span>查看完整会话</span><Icon name="chevron-right" size={11} /></Link> : <p className="text-text-muted">该事件没有可靠的会话关联</p>}{ruleId && <Link to="/governance/rules" className="flex items-center justify-between rounded-md border border-border px-3 py-2 text-text-secondary hover:border-primary hover:text-primary"><span>查看匹配规则 · {ruleId}</span><Icon name="chevron-right" size={11} /></Link>}</div></InspectorSection>
    <div className="sticky bottom-0 flex gap-2 border-t border-border bg-card p-4">{isPendingReview && canResolve ? <button type="button" onClick={() => onReview(review)} className="flex-1 rounded-md bg-primary px-3 py-2.5 text-xs font-semibold text-white hover:bg-primary-hover">处理复核</button> : <button type="button" onClick={() => { void navigator.clipboard?.writeText(item.kind === 'tool' ? item.toolCallId : item.runId); toast('事件 ID 已复制', 'ok') }} className="flex-1 rounded-md border border-border px-3 py-2.5 text-xs text-text-secondary hover:border-primary hover:text-primary">复制事件 ID</button>}</div>
  </div>
}

function DecisionTimeline({ item, ruleId }: { item: ToolEvent; ruleId: string }) {
  const watcherSkipped = ['rules', 'contract', 'dataflow', 'scanner'].includes(item.decidedBy || '') || ['rule', 'contract', 'dataflow'].includes(item.analysis?.watcherDecision || '')
  const steps = [
    { label: '确定性检查', detail: ruleId ? `命中规则：${ruleId}` : '未命中可直接裁决的规则', tone: ruleId ? 'danger' : 'neutral' },
    { label: 'Watcher 判断', detail: watcherSkipped ? '前置策略已经裁决，未调用 Watcher' : item.analysis?.reasoning || item.analysis?.reason || '未记录 Watcher 结论', tone: watcherSkipped ? 'neutral' : 'primary' },
    { label: '执行裁决', detail: item.status !== 'resolved' ? '仍在研判' : item.decision === 'allow' ? '放行' : '阻断', tone: item.decision === 'allow' ? 'success' : item.status === 'resolved' ? 'danger' : 'warning' },
  ]
  const dot: Record<string, string> = { primary: 'bg-primary', success: 'bg-success', danger: 'bg-danger', warning: 'bg-warning', neutral: 'bg-border-strong' }
  return <ol>{steps.map((step, index) => <li key={step.label} className="relative grid grid-cols-[14px_1fr] gap-2 pb-4 last:pb-0">{index < steps.length - 1 && <span className="absolute bottom-0 left-[6px] top-3 w-px bg-border" />}<span className={`relative z-[1] mt-1 h-3 w-3 rounded-full border-2 border-card ${dot[step.tone]}`} /><div><div className="text-[11px] font-semibold text-text">{step.label}</div><div className="mt-1 text-[11px] leading-5 text-text-secondary">{step.detail}</div></div></li>)}</ol>
}

function InspectorSection({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="border-b border-border px-4 py-4"><h3 className="mb-3 text-[13px] font-semibold text-text">{title}</h3>{children}</section>
}

function DetailRows({ rows }: { rows: Array<[string, React.ReactNode]> }) {
  return <dl className="grid grid-cols-[70px_minmax(0,1fr)] gap-x-3 gap-y-2 text-[11px]">{rows.map(([label, value]) => <div className="contents" key={label}><dt className="text-text-muted">{label}</dt><dd className="min-w-0 break-words text-text-secondary">{value}</dd></div>)}</dl>
}

function ReviewDialog({ review, resolution, note, resolving, onResolution, onNote, onClose, onSubmit }: { review: ReviewItem; resolution: 'confirmed' | 'rejected' | 'false_positive' | 'suggest_rule'; note: string; resolving: boolean; onResolution: (value: 'confirmed' | 'rejected' | 'false_positive' | 'suggest_rule') => void; onNote: (value: string) => void; onClose: () => void; onSubmit: () => void }) {
  const dialogRef = useRef<HTMLDivElement>(null)
  useDialogFocus(dialogRef, true, onClose, resolving)
  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4" onClick={() => { if (!resolving) onClose() }}><div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="review-dialog-title" tabIndex={-1} className="w-full max-w-md rounded-lg border border-border bg-card p-5 shadow-xl" onClick={(event) => event.stopPropagation()}><h3 id="review-dialog-title" className="text-sm font-semibold text-text">记录复核结论</h3><p className="mt-1 break-all font-mono text-[11px] text-text-muted">{review.tool_call_id} · {priorityLabel(review.priority)}</p><div className="mt-3 rounded-md border border-border bg-bg-subtle px-3 py-2 text-[11px] leading-5 text-text-secondary"><div>自动裁决：{review.decision === 'allow' ? '放行' : '阻断'} · 置信度 {Math.round(review.confidence * 100)}%</div><div>{review.reason || '未记录理由'}</div></div>{review.agent_trace.length > 0 && <div className="mt-3 max-h-32 overflow-y-auto border-y border-border py-2 text-[10px] text-text-secondary">{review.agent_trace.map((step, index) => <div key={`${step.iteration}-${index}`} className="grid grid-cols-[60px_1fr] gap-2 py-1"><span className="text-text-muted">{step.role}</span><span>{step.content}</span></div>)}</div>}<label className="mt-3 block text-[11px] text-text-secondary"><span className="mb-1 block">复核结论</span><select autoFocus value={resolution} onChange={(event) => onResolution(event.target.value as typeof resolution)} className="field"><option value="confirmed">确认系统判断</option><option value="false_positive">误报，系统判断过严</option><option value="rejected">不认同，应该更严格</option><option value="suggest_rule">建议沉淀为规则</option></select></label><label className="mt-3 block text-[11px] text-text-secondary"><span className="mb-1 block">复核备注</span><textarea rows={3} value={note} maxLength={2000} onChange={(event) => onNote(event.target.value)} className="field" placeholder="选填，写入审计记录" /></label><div className="mt-4 flex justify-end gap-2"><button type="button" disabled={resolving} onClick={onClose} className="rounded-md border border-border px-3 py-2 text-xs text-text-secondary">取消</button><button type="button" disabled={resolving} onClick={onSubmit} className="rounded-md bg-primary px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">{resolving ? '记录中…' : '记录复核'}</button></div></div></div>
}
