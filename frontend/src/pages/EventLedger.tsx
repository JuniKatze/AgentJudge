import { AnimatePresence, motion } from 'motion/react'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import Icon from '../components/Icon'
import PageHeader from '../components/PageHeader'
import QueryError from '../components/QueryError'
import { cancelApproval, getRuntimeEvents, resolveReview } from '../lib/api'
import { useAuth } from '../lib/auth-context'
import { useDash } from '../lib/dash-context'
import type { EventItem } from '../lib/store'
import type { LedgerSnapshot as EventLedgerSnapshot, LedgerReview as ReviewItem } from '../lib/api-generated'
import { APPROVAL_TICK_MS } from '../lib/time-budget'
import { toast } from '../lib/toast-store'
import { eventKey, formatTime, group, reviewState, severity, command, source, actor } from '../components/ledger/shared'
import { DecisionBadge, ReviewBadge, Risk } from '../components/ledger/badges'
import { Metric } from '../components/ledger/metric'
import { FilterSelect } from '../components/ledger/filters'
import { Th, Td, Pagination } from '../components/ledger/table'
import { SyncPanel } from '../components/ledger/sync-panel'
import { Inspector } from '../components/ledger/inspector'
import { ReviewDialog } from '../components/ledger/review-dialog'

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
    ].forEach((item) => {
      // LedgerEvent 是后端生成的契约类型，EventItem 是页面的合并视图模型
      //（字段为 LedgerEvent 的超集）；运行期 JSON 形状一致，此处仅做收窄。
      const row = item as EventItem
      byKey.set(eventKey(row), row)
    })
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
  const selectedBackendConnected = selected
    ? state.statuses[selected.hostId] === 'connected'
      || (selected.kind === 'tool' && selected.progress?.lastHeartbeatAt
        ? now - Date.parse(selected.progress.lastHeartbeatAt) < 15_000
        : false)
    : connected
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

  const cancelRunningApproval = async (item: Extract<EventItem, { kind: 'tool' }>) => {
    try {
      await cancelApproval(item.hostId, item.toolCallId)
      toast('Watcher 研判已取消，本次工具调用已拒绝', 'ok')
    } catch (error) {
      toast(error instanceof Error ? error.message : '取消失败', 'error')
    }
  }

  const loadMore = async () => {
    if (!lastPage?.next_cursor || loadingMore) return
    setLoadingMore(true)
    try {
      const next = await getRuntimeEvents(filters.time, 200, lastPage.next_cursor)
      setExtraPages((pages) => [...pages, next])
    } catch (error) {
      const message = error instanceof Error ? error.message : ''
      // keyset 游标过期(页面停留/切走标签页超过后端宽限期):重建首屏快照,
      // 提示重试,而不是让陈旧英文错误卡住"加载更早记录"。
      if (/cursor/.test(message)) {
        setExtraPages([])
        await refetchEvents()
        toast('数据已更新，请再点一次「加载更多」查看更早事件', 'ok')
      } else {
        toast(message || '较早事件加载失败', 'error')
      }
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
            <span>已显示部分记录，该时间段内还有更早事件。点击「加载更多」继续查看，顶部统计数字会随加载更新。</span>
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
                {label}<span className="ml-1.5 rounded bg-bg-subtle px-1.5 py-0.5 font-mono text-[12px] text-text-muted">{count}</span>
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
            <label className="col-span-2 block min-w-0"><span className="mb-1 block text-[12px] text-text-muted">关键词</span><input value={draft.query} onChange={(event) => setDraft({ ...draft, query: event.target.value })} className="h-8 w-full rounded-md border border-border bg-card px-2.5 text-xs outline-none focus:border-primary" placeholder="命令 / 工具 / 会话" /></label>
            <div className="col-span-2 flex items-end justify-end gap-2"><button type="button" onClick={reset} className="h-8 rounded-md border border-border bg-card px-4 text-xs text-text-secondary hover:border-primary hover:text-primary">重置</button><button type="button" onClick={() => setFilters(draft)} className="h-8 rounded-md bg-primary px-4 text-xs font-medium text-white hover:bg-primary-hover">筛选</button></div>
          </div>
        </div>

        <section className="mt-4" aria-label="事件记录">
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full min-w-[980px] border-collapse text-left text-[13px]">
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
        {inspectorOpen && <motion.aside initial={{ x: 24, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 24, opacity: 0 }} transition={{ duration: .16 }} className="fixed bottom-0 right-0 top-[52px] z-30 w-[336px] overflow-y-auto border-l border-border bg-card shadow-xl xl:sticky xl:top-0 xl:z-auto xl:h-[calc(100vh-52px)] xl:self-start xl:shadow-none"><Inspector item={selected} review={selectedReview} canResolve={canResolve} backendConnected={selectedBackendConnected} now={now} onReview={openReview} onCancel={(item) => { void cancelRunningApproval(item) }} onClose={() => setInspectorOpen(false)} /></motion.aside>}
      </AnimatePresence>

      {reviewFor && <ReviewDialog review={reviewFor} resolution={resolution} note={note} resolving={resolving} onResolution={setResolution} onNote={setNote} onClose={() => setReviewFor(null)} onSubmit={() => void submitReview()} />}
    </div>
  )
}
