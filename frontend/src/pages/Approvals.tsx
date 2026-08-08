import { AnimatePresence, motion } from 'motion/react'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import Icon from '../components/Icon'
import PageHeader from '../components/PageHeader'
import { getReviews, getRuntimeEvents, resolveReview } from '../lib/api'
import { useAuth } from '../lib/auth-context'
import { useDash } from '../lib/dash-context'
import type { EventItem, ToolEvent } from '../lib/store'
import type { ReviewItem, ReviewPriority } from '../lib/types'
import { toast } from '../lib/toast-store'
import { APPROVAL_TICK_MS } from '../lib/time-budget'

type Filters = { time: string; group: string; host: string; risk: string; source: string; query: string }

const EMPTY_FILTERS: Filters = { time: '1h', group: '', host: '', risk: '', source: '', query: '' }
const RANGE_MS: Record<string, number> = { '1h': 60 * 60 * 1000, '24h': 24 * 60 * 60 * 1000, '7d': 7 * 24 * 60 * 60 * 1000 }
const severityRank: Record<string, number> = { critical: 4, high: 3, medium: 2, low: 1 }
const severityText: Record<string, string> = { critical: '严重', high: '高危', medium: '中危', low: '低危' }
const priorityRank: Record<ReviewPriority, number> = { none: 0, routine: 1, urgent: 2, critical: 3 }
const priorityText: Record<ReviewPriority, string> = {
  none: '无需复核', routine: '24h 内复核', urgent: '1h 内复核', critical: '即时 on-call',
}

function ago(ms: number) {
  return new Date(Date.now() - ms).toISOString()
}

const DEMO_ITEMS: EventItem[] = [
  {
    kind: 'tool', toolCallId: 'tc-001', hostId: 'host-prod-01', hostName: 'host-prod-01', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'kubectl delete pod --all', cwd: '/workspace', user: 'ops_admin' }, sessionId: 'sess-20250606-153516-8d5f', runId: 'run-001',
    timestamp: ago(128000), createdAt: 108, status: 'resolved', agentId: 'ops_admin', intent: '清理环境',
    decision: 'allow', decidedBy: 'watcher', analysis: { decision: 'allow', severity: 'medium', confidence: .92, reasoning: '删除与声明的清理意图一致，无敏感数据流。', watcherDecision: 'watcher', reviewPriority: 'urgent' }, reviewPriority: 'urgent',
  },
  {
    kind: 'tool', toolCallId: 'tc-002', hostId: 'host-prod-02', hostName: 'host-prod-02', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'chmod 777 /etc/passwd', cwd: '/home/deploy', user: 'app_deploy' }, sessionId: 'sess-02', timestamp: ago(107000), createdAt: 107,
    status: 'resolved', agentId: 'app_deploy', decision: 'deny', decidedBy: 'rules', analysis: { decision: 'deny', severity: 'high', confidence: .98, reasoning: '敏感账户文件权限变更。', watcherDecision: 'rule' },
  },
  {
    kind: 'tool', toolCallId: 'tc-003', hostId: 'host-test-01', hostName: 'host-test-01', toolName: 'read', toolKind: 'read',
    params: { path: '/etc/shadow', user: 'qa_user' }, sessionId: 'sess-03', timestamp: ago(185000), createdAt: 106,
    status: 'resolved', agentId: 'qa_user', decision: 'deny', decidedBy: 'rules', analysis: { decision: 'deny', severity: 'high', confidence: .99, reasoning: '敏感凭据文件受保护。' },
  },
  {
    kind: 'tool', toolCallId: 'tc-004', hostId: 'host-prod-01', hostName: 'host-prod-01', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'ls -l /var/log', cwd: '/home/ops', user: 'ops_admin' }, sessionId: 'sess-04', timestamp: ago(205000), createdAt: 105,
    status: 'resolved', decision: 'allow', decidedBy: 'watcher', agentId: 'ops_admin', analysis: { decision: 'allow', severity: 'low', confidence: .99, reviewPriority: 'none' }, reviewPriority: 'none',
  },
  {
    kind: 'tool', toolCallId: 'tc-005', hostId: 'host-web-03', hostName: 'host-web-03', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'systemctl restart nginx', cwd: '/', user: 'web_ops' }, sessionId: 'sess-05', timestamp: ago(230000), createdAt: 104,
    status: 'resolved', decision: 'allow', decidedBy: 'watcher', agentId: 'web_ops', analysis: { decision: 'allow', severity: 'medium', confidence: .91, reviewPriority: 'routine' }, reviewPriority: 'routine',
  },
  {
    kind: 'tool', toolCallId: 'tc-006', hostId: 'host-test-02', hostName: 'host-test-02', toolName: 'read', toolKind: 'read',
    params: { path: '/home/user/README.md', user: 'qa_user' }, sessionId: 'sess-06', timestamp: ago(260000), createdAt: 103,
    status: 'resolved', decision: 'allow', decidedBy: 'rules', agentId: 'qa_user', analysis: { decision: 'allow', severity: 'low', confidence: .99 },
  },
  {
    kind: 'tool', toolCallId: 'tc-007', hostId: 'host-prod-03', hostName: 'host-prod-03', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'df -h', cwd: '/', user: 'monitor' }, sessionId: 'sess-07', timestamp: ago(305000), createdAt: 102,
    status: 'resolved', decision: 'allow', decidedBy: 'rules', agentId: 'monitor', analysis: { decision: 'allow', severity: 'low', confidence: .99 },
  },
  {
    kind: 'api', runId: 'run-api-08', hostId: 'host-web-02', hostName: 'host-web-02', sessionId: 'sess-08', provider: 'deepseek', model: 'DeepSeek V4',
    prompt: '检查当前服务配置并给出修复建议', timestamp: ago(350000), createdAt: 101, outcome: 'completed', durationMs: 842,
  },
]

const DEMO_REVIEWS: ReviewItem[] = [
  {
    id: 1, tool_call_id: 'tc-001', host_id: 'host-prod-01', session_id: 'sess-20250606-153516-8d5f',
    priority: 'urgent', state: 'pending', decision: 'allow', reason: '批量删除与声明意图一致，但存在跨会话漂移信号。',
    severity: 'medium', confidence: 0.55, created_at: ago(128000), due_at: ago(-3600_000),
    agent_trace: [
      { iteration: 1, role: 'think', content: '需要核实数据流与历史轨迹。' },
      { iteration: 1, role: 'tool_call', content: 'check_dataflow, get_session_context' },
      { iteration: 1, role: 'tool_result', content: 'check_dataflow', detail: '未命中敏感数据流' },
      { iteration: 2, role: 'verdict', content: 'allow', detail: { confidence: 0.55, review_priority: 'urgent' } },
    ],
    precontext: { rules_ask_hits: [], session_allow: false },
  },
]

function eventKey(item: EventItem) {
  return item.kind === 'tool' ? `tool-${item.toolCallId}` : `api-${item.hostId}-${item.runId}`
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}

function severity(item: EventItem) {
  if (item.kind === 'api') return item.hiddenAlert ? 'high' : 'low'
  return item.analysis?.severity || (item.violation ? 'high' : 'low')
}

function command(item: EventItem) {
  if (item.kind === 'api') return `${item.provider} / ${item.model}`
  const args = record(item.params)
  return String(args.cmdline || args.command || args.path || item.toolName)
}

function hostGroup(item: EventItem) {
  return item.groupName || item.groupId || '未分组'
}

function actor(item: EventItem) {
  if (item.kind === 'tool') return item.agentId || item.principal || '未知用户'
  return item.principal || '未知用户'
}

function source(item: EventItem) {
  if (item.kind === 'api') return '观察事件'
  if (item.decidedBy === 'contract' || item.analysis?.watcherDecision === 'contract' || item.violation?.kind === 'ghost_capability' || item.violation?.kind === 'obligation_violation') return 'Skill 契约'
  if (item.decidedBy === 'dataflow' || item.analysis?.watcherDecision === 'dataflow') return '数据流策略'
  if (item.decidedBy === 'rules' || item.decidedBy === 'scanner' || item.analysis?.watcherDecision === 'rule' || item.analysis?.signals?.includes('deterministic_rule')) return '确定性规则'
  if (item.decidedBy === 'pointer_timeout') return '超时策略'
  if (item.decidedBy === 'backend_timeout') return '自动研判超时保护'
  if (item.decidedBy === 'approval_window') return '人工窗口（兼容）'
  if (item.decidedBy === 'operator_logout') return '管理员退出保护'
  if (item.decidedBy === 'audit') return '审计故障保护'
  if (item.analysis?.signals?.includes('watcher_disabled') || item.decidedBy === 'policy') return '默认策略'
  if (item.decidedBy && !['watcher'].includes(item.decidedBy)) return '人工（兼容）'
  if (item.status !== 'resolved' && item.analysis?.decision === 'ask') return '复核（不应出现）'
  if (item.decidedBy === 'watcher' || item.analysis?.watcherDecision) return 'Watcher'
  return '监管策略'
}

function status(item: EventItem) {
  if (item.kind === 'api') {
    if (item.outcome === 'completed' || item.outcome === 'success') return '已完成'
    if (item.outcome && !['running', 'processing', 'started'].includes(item.outcome)) return '失败'
    return '处理中'
  }
  if (item.status === 'pending') return '研判中'
  if (item.status === 'analyzed') return '研判完成'
  return item.decision === 'allow' ? '已放行' : '已阻断'
}

function fmtTime(timestamp: string) {
  return new Date(timestamp).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}

function waitTime(timestamp: string, now = Date.now()) {
  const total = Math.max(0, Math.floor((now - new Date(timestamp).getTime()) / 1000))
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

function durationText(item: EventItem, now = Date.now()) {
  if (item.durationMs != null) {
    return item.durationMs < 1000 ? `${item.durationMs}ms` : `${(item.durationMs / 1000).toFixed(1)}s`
  }
  if (item.kind === 'tool' && item.status !== 'resolved') return waitTime(item.timestamp, now)
  return '—'
}

function deadlineText(dueAt?: string, now = Date.now()) {
  if (!dueAt) return '—'
  const deadline = Date.parse(dueAt)
  if (!Number.isFinite(deadline)) return '—'
  const total = Math.max(0, Math.ceil((deadline - now) / 1000))
  const hh = String(Math.floor(total / 3600)).padStart(2, '0')
  const mm = String(Math.floor((total % 3600) / 60)).padStart(2, '0')
  return `${hh}:${mm}`
}

function splitVersion(value?: string) {
  const parts = String(value || '').split(':')
  return { system: parts[0] || '', group: parts[1] || '' }
}

function splitRuleVersion(value: string) {
  const separator = value.lastIndexOf(':')
  return separator < 0
    ? { id: value, version: '' }
    : { id: value.slice(0, separator), version: value.slice(separator + 1) }
}

function riskDot(level: string) {
  return level === 'high' || level === 'critical' ? 'bg-danger' : level === 'medium' ? 'bg-warning' : 'bg-success'
}

function priorityLabel(priority?: string) {
  return priorityText[(priority as ReviewPriority) || 'none'] || '—'
}

function priorityClass(priority?: string) {
  if (priority === 'critical') return 'bg-danger-light text-danger'
  if (priority === 'urgent') return 'bg-warning-light text-signal-amber'
  if (priority === 'routine') return 'bg-bg-subtle text-text-secondary'
  return 'bg-success-light text-success'
}

export default function Approvals() {
  const { state, connected } = useDash()
  const { user } = useAuth()
  const demoMode = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('demo') === '1'
  const canResolve = !user?.role || user.role === 'admin' || user.role === 'auditor'
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS)
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [refreshMs, setRefreshMs] = useState(5000)
  const [pageSize, setPageSize] = useState(20)
  const [streamPage, setStreamPage] = useState(1)
  const [now, setNow] = useState(Date.now())
  const [activeSection, setActiveSection] = useState<'reviews' | 'stream'>('reviews')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [selectedKey, setSelectedKey] = useState('')
  const [inspectorOpen, setInspectorOpen] = useState(() => typeof window === 'undefined' || window.innerWidth >= 1280)
  const [reviewFor, setReviewFor] = useState<ReviewItem | null>(null)
  const [reviewResolution, setReviewResolution] = useState<'confirmed' | 'rejected' | 'false_positive' | 'suggest_rule'>('confirmed')
  const [reviewNote, setReviewNote] = useState('')
  const [resolving, setResolving] = useState(false)
  const [highlightReview, setHighlightReview] = useState<string | null>(null)
  const reviewParam = useMemo(
    () => typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('review'),
    [],
  )

  const { data: persistedItems = [], isError: historyError, refetch } = useQuery({
    queryKey: ['runtime-events', filters.time],
    queryFn: () => getRuntimeEvents(filters.time),
    enabled: !demoMode,
    refetchInterval: autoRefresh ? refreshMs : false,
  })

  const { data: reviewData, refetch: refetchReviews } = useQuery({
    queryKey: ['reviews'],
    queryFn: () => getReviews('', 200),
    enabled: !demoMode,
    refetchInterval: autoRefresh ? refreshMs : false,
  })
  const reviews = useMemo(
    () => (demoMode ? DEMO_REVIEWS : (reviewData?.reviews ?? [])),
    [demoMode, reviewData],
  )

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), APPROVAL_TICK_MS)
    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => {
    if (!reviewParam) return
    const el = document.getElementById(`review-${reviewParam}`)
    if (el) {
      setActiveSection('reviews')
      setHighlightReview(reviewParam)
      el.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }
  }, [reviews, reviewParam])

  const sourceItems = useMemo(() => {
    if (demoMode && state.items.length === 0) return DEMO_ITEMS
    const byKey = new Map<string, EventItem>()
    persistedItems.forEach((item) => byKey.set(eventKey(item), item))
    state.items.forEach((item) => {
      const persisted = byKey.get(eventKey(item))
      if (
        persisted && persisted.kind === 'tool' && item.kind === 'tool' &&
        persisted.version !== undefined &&
        (item.version === undefined || persisted.version > item.version)
      ) {
        return
      }
      byKey.set(eventKey(item), item)
    })
    return [...byKey.values()]
  }, [demoMode, persistedItems, state.items])

  const timeScopedItems = useMemo(() => sourceItems.filter((item) => {
    const itemTime = Date.parse(item.timestamp)
    return Number.isFinite(itemTime) && itemTime >= now - (RANGE_MS[filters.time] || RANGE_MS['1h'])
  }), [sourceItems, filters.time, now])

  const hosts = useMemo(() => [...new Set(timeScopedItems.map((item) => item.hostName || item.hostId).filter(Boolean))], [timeScopedItems])
  const groups = useMemo(() => [...new Set(timeScopedItems.map(hostGroup))], [timeScopedItems])
  const sources = useMemo(() => [...new Set(timeScopedItems.map(source))], [timeScopedItems])

  const filtered = useMemo(() => timeScopedItems.filter((item) => {
    if (filters.host && (item.hostName || item.hostId) !== filters.host) return false
    if (filters.group && hostGroup(item) !== filters.group) return false
    if (filters.risk && severity(item) !== filters.risk) return false
    if (filters.source && source(item) !== filters.source) return false
    if (filters.query) {
      const haystack = `${command(item)} ${item.hostName || ''} ${hostGroup(item)} ${actor(item)} ${source(item)} ${item.kind === 'tool' ? `${item.sessionId || ''} ${item.toolCallId}` : `${item.runId} ${item.sessionId || ''}`}`.toLowerCase()
      if (!haystack.includes(filters.query.toLowerCase())) return false
    }
    return true
  }), [timeScopedItems, filters])

  const stream = useMemo(() => [...filtered].sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp) || b.createdAt - a.createdAt), [filtered])
  const sortedReviews = useMemo(() => [...reviews].sort(
    (a, b) => (priorityRank[b.priority] || 0) - (priorityRank[a.priority] || 0) || Date.parse(a.due_at) - Date.parse(b.due_at),
  ), [reviews])
  const pageCount = Math.max(1, Math.ceil(stream.length / pageSize))
  const pageStart = (streamPage - 1) * pageSize
  const visibleStream = useMemo(() => stream.slice(pageStart, pageStart + pageSize), [stream, pageStart, pageSize])
  const highCount = filtered.filter((item) => severityRank[severity(item)] >= 3).length

  useEffect(() => setStreamPage(1), [filters, pageSize])
  useEffect(() => {
    if (streamPage > pageCount) setStreamPage(pageCount)
  }, [pageCount, streamPage])

  const selected = filtered.find((item) => eventKey(item) === selectedKey) || stream[0]
  const select = (item: EventItem) => {
    const key = eventKey(item)
    if (inspectorOpen && selectedKey === key) {
      setInspectorOpen(false)
      return
    }
    setSelectedKey(key)
    setInspectorOpen(true)
  }

  const openResolve = (item: ReviewItem) => {
    setReviewFor(item)
    setReviewResolution('confirmed')
    setReviewNote('')
  }

  const submitResolve = async () => {
    if (!reviewFor) return
    setResolving(true)
    try {
      await resolveReview(reviewFor.tool_call_id, reviewResolution, reviewNote.trim())
      toast('复核处置已提交', 'ok')
      setReviewFor(null)
      void refetchReviews()
    } catch (error) {
      toast(error instanceof Error ? error.message : '处置失败', 'error')
    } finally {
      setResolving(false)
    }
  }

  const reset = () => { setDraft(EMPTY_FILTERS); setFilters(EMPTY_FILTERS) }
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })

  return (
    <div className="flex min-h-full bg-card" data-testid="page-approvals">
      <div className="min-w-0 flex-1 p-5 md:p-7">
        <PageHeader title="自动裁决与复核">
          Watcher Agent 自动裁决工具调用；需要复核的调用进入审计队列，由安全审计员按目标复核时限处置。
        </PageHeader>
        <div className="grid grid-cols-3 border-y border-border">
          <Metric label="待复核" value={demoMode ? 1 : sortedReviews.length} accent />
          <Metric label="范围内事件" value={demoMode ? 128 : filtered.length} />
          <Metric label="范围内高危" value={demoMode ? 7 : highCount} danger />
        </div>
        <p className="mt-2 text-xs text-text-secondary">复核队列按优先级与目标复核截止时间排序；下方事件流只按时间排列，不因新事件跳动。</p>

        <div className="mt-5 flex flex-col items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
          <div className="grid w-full grid-cols-2 rounded-md border border-border bg-bg-subtle p-0.5 text-xs sm:w-[280px]">
            <button type="button" onClick={() => { setActiveSection('reviews'); scrollTo('reviews-area') }} className={`rounded-[4px] px-3 py-2 font-medium ${activeSection === 'reviews' ? 'bg-primary text-white' : 'text-text-secondary hover:bg-card hover:text-primary'}`}>复核队列（{sortedReviews.length}）</button>
            <button type="button" onClick={() => { setActiveSection('stream'); scrollTo('stream-area') }} className={`rounded-[4px] px-3 py-2 font-medium ${activeSection === 'stream' ? 'bg-primary text-white' : 'text-text-secondary hover:bg-card hover:text-primary'}`}>实时事件流</button>
          </div>
          <div className="flex items-center gap-2 text-xs text-text-secondary">
            <div className="relative"><button type="button" onClick={() => setSettingsOpen((value) => !value)} title="查看实时通道和历史数据同步状态" className={`flex h-8 items-center gap-2 rounded-md border bg-card px-3 hover:border-primary ${historyError || !connected ? 'border-danger/40 text-danger' : 'border-border text-text-secondary'}`} aria-expanded={settingsOpen}><span className={`h-1.5 w-1.5 rounded-full ${historyError || !connected ? 'bg-danger' : 'bg-success'}`} />{historyError || !connected ? '数据同步异常' : '数据同步正常'}<Icon name="settings" size={13} /></button>{settingsOpen && <div className="absolute right-0 top-9 z-20 w-56 rounded-md border border-border bg-card p-3 text-xs shadow-lg"><div className="mb-3 font-medium text-text">数据同步</div><div className="space-y-2 border-b border-border pb-3 text-text-secondary"><div className="flex items-center justify-between"><span>实时事件通道</span><span className={connected ? 'text-success' : 'text-danger'}>{connected ? '已连接' : '重连中'}</span></div><div className="flex items-center justify-between"><span>历史审批记录</span><span className={historyError ? 'text-danger' : 'text-success'}>{historyError ? '同步失败' : '已同步'}</span></div></div><div className="mt-3 flex items-center justify-between"><span className="text-text-secondary">自动同步</span><button type="button" onClick={() => setAutoRefresh((value) => !value)} className={`relative h-5 w-9 rounded-full transition-colors ${autoRefresh ? 'bg-primary' : 'bg-border-strong'}`} aria-pressed={autoRefresh}><span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${autoRefresh ? 'left-[18px]' : 'left-0.5'}`} /></button></div><label className="mt-3 block"><span className="mb-1.5 block text-text-secondary">同步频率</span><select value={refreshMs} disabled={!autoRefresh} onChange={(event) => setRefreshMs(Number(event.target.value))} className="field h-8 min-h-0 py-1 disabled:cursor-not-allowed disabled:opacity-50"><option value={5000}>5 秒</option><option value={10000}>10 秒</option><option value={30000}>30 秒</option></select></label><button type="button" onClick={() => { void refetch(); void refetchReviews() }} className="mt-3 w-full rounded-md border border-border px-2 py-1.5 text-primary hover:border-primary">立即同步</button></div>}</div>
            {!inspectorOpen && <button type="button" onClick={() => setInspectorOpen(true)} className="h-8 rounded-md border border-border px-3 text-primary">事件详情</button>}
          </div>
        </div>

        <div className="mt-3 overflow-x-auto rounded-md border border-border bg-bg-subtle p-2.5">
          <div className="grid min-w-[820px] grid-cols-[repeat(5,minmax(92px,1fr))_minmax(150px,1.4fr)_auto_auto] gap-2">
            <FilterSelect label="时间范围" value={draft.time} onChange={(value) => setDraft({ ...draft, time: value })} allowAll={false} options={[['1h', '近 1 小时'], ['24h', '近 24 小时'], ['7d', '近 7 天']]} />
            <FilterSelect label="主机组" value={draft.group} onChange={(value) => setDraft({ ...draft, group: value })} options={groups.map((value) => [value, value])} />
            <FilterSelect label="主机" value={draft.host} onChange={(value) => setDraft({ ...draft, host: value })} options={hosts.map((value) => [value, value])} />
            <FilterSelect label="风险等级" value={draft.risk} onChange={(value) => setDraft({ ...draft, risk: value })} options={[['critical', '严重'], ['high', '高危'], ['medium', '中危'], ['low', '低危']]} />
            <FilterSelect label="策略来源" value={draft.source} onChange={(value) => setDraft({ ...draft, source: value })} options={sources.map((value) => [value, value])} />
            <label className="block min-w-0"><span className="mb-1 block text-[10px] text-text-muted">关键词</span><input value={draft.query} onChange={(event) => setDraft({ ...draft, query: event.target.value })} className="h-8 w-full rounded-md border border-border bg-card px-2.5 text-xs outline-none focus:border-primary" placeholder="命令 / 工具 / 会话" /></label>
            <button type="button" onClick={reset} className="mt-[18px] h-8 rounded-md border border-border bg-card px-3 text-xs text-text-secondary hover:border-primary hover:text-primary">重置</button>
            <button type="button" onClick={() => setFilters(draft)} className="mt-[18px] h-8 rounded-md border border-primary bg-primary px-3 text-xs font-medium text-white hover:bg-primary-hover">筛选</button>
          </div>
        </div>

        <section id="reviews-area" className="mt-3 scroll-mt-3" aria-labelledby="reviews-title">
          <div className="mb-2 flex items-center gap-2"><h2 id="reviews-title" className="text-[15px] font-semibold">复核队列</h2><span className="rounded bg-primary-pale px-1.5 py-0.5 font-mono text-[10px] text-primary">{sortedReviews.length}</span><span className="text-xs text-text-muted">critical 即时 / urgent 1h / routine 24h</span></div>
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full min-w-[960px] border-collapse text-left text-[11px]">
              <thead className="bg-bg-subtle text-text-secondary"><tr><Th>优先级</Th><Th>目标复核</Th><Th>裁决</Th><Th>理由</Th><Th>严重度</Th><Th>主机</Th><Th>事件 ID</Th><Th>请求时间</Th><Th>操作</Th></tr></thead>
              <tbody>
                {sortedReviews.map((item) => (
                  <tr key={item.tool_call_id} id={`review-${item.tool_call_id}`} className={`border-t border-border bg-card hover:bg-bg-subtle ${highlightReview === item.tool_call_id ? 'bg-primary-pale/50' : ''}`}>
                    <Td><span className={`rounded px-1.5 py-0.5 font-medium ${priorityClass(item.priority)}`}>{priorityLabel(item.priority)}</span></Td>
                    <Td mono>{deadlineText(item.due_at, now)}</Td>
                    <Td><Result value={item.decision === 'allow' ? '已放行' : '已阻断'} /></Td>
                    <Td><span className="line-clamp-2 max-w-[260px] whitespace-normal text-text">{item.reason || '—'}</span></Td>
                    <Td><Risk level={item.severity} /></Td>
                    <Td>{item.host_id || '—'}</Td>
                    <Td mono>{item.tool_call_id}</Td>
                    <Td>{fmtTime(item.created_at)}</Td>
                    <Td>
                      {canResolve
                        ? <button type="button" onClick={() => openResolve(item)} className="rounded-[4px] border border-primary px-2.5 py-1 text-primary hover:bg-primary-pale">处置</button>
                        : <span className="text-[10px] text-text-muted">只读</span>}
                    </Td>
                  </tr>
                ))}
                {!sortedReviews.length && <tr><td colSpan={9} className="px-4 py-12 text-center text-xs text-text-muted">复核队列为空——当前没有需要人工复核的调用</td></tr>}
              </tbody>
            </table>
          </div>
        </section>

        <section id="stream-area" className="mt-5 scroll-mt-3" aria-labelledby="stream-title">
          <div className="mb-2 flex items-center gap-2"><h2 id="stream-title" className="text-[15px] font-semibold">实时事件流</h2><span className="text-xs text-text-muted">工具调用与模型事件，最新事件在前</span><span className="ml-auto font-mono text-[10px] text-text-muted">{stream.length} 条</span></div>
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full min-w-[820px] border-collapse text-left text-[11px]">
              <thead className="bg-bg-subtle text-text-secondary"><tr><Th>时间</Th><Th>风险等级</Th><Th>命令 / 工具</Th><Th>主机</Th><Th>主机组</Th><Th>发起人</Th><Th>策略来源</Th><Th>结果</Th><Th>耗时</Th></tr></thead>
              <tbody>
                {visibleStream.map((item) => (
                  <tr key={eventKey(item)} onClick={() => select(item)} className={`cursor-pointer border-t border-border transition-colors hover:bg-bg-subtle ${selected && eventKey(selected) === eventKey(item) ? 'bg-primary-pale outline outline-1 -outline-offset-1 outline-primary/60' : 'bg-card'}`}>
                    <Td>{fmtTime(item.timestamp)}</Td><Td><Risk level={severity(item)} /></Td><Td mono>{command(item)}</Td><Td>{item.hostName || item.hostId || '—'}</Td><Td>{hostGroup(item)}</Td><Td>{actor(item)}</Td><Td>{source(item)}</Td><Td><Result value={status(item)} /></Td><Td>{durationText(item, now)}</Td>
                  </tr>
                ))}
                {!stream.length && <tr><td colSpan={9} className="px-4 py-12 text-center text-xs text-text-muted">当前时间范围和筛选条件下没有事件</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="flex flex-col gap-2 py-3 text-[11px] text-text-secondary sm:flex-row sm:items-center sm:justify-between">
            <span>{stream.length ? `显示第 ${pageStart + 1}–${Math.min(pageStart + pageSize, stream.length)} 条，共 ${stream.length} 条` : '共 0 条'}</span>
            <div className="flex flex-wrap items-center gap-2">
              <label className="inline-flex items-center gap-1.5">每页<select value={pageSize} onChange={(event) => setPageSize(Number(event.target.value))} className="h-7 rounded-md border border-border bg-card px-2 outline-none focus:border-primary"><option value={20}>20 条</option><option value={50}>50 条</option><option value={100}>100 条</option></select></label>
              <button type="button" disabled={streamPage <= 1} onClick={() => setStreamPage((page) => page - 1)} className="h-7 rounded-md border border-border px-2.5 disabled:cursor-not-allowed disabled:opacity-40">上一页</button>
              <label className="inline-flex items-center gap-1.5"><select aria-label="选择页码" value={streamPage} onChange={(event) => setStreamPage(Number(event.target.value))} className="h-7 rounded-md border border-border bg-card px-2 outline-none focus:border-primary">{Array.from({ length: pageCount }, (_, index) => <option key={index + 1} value={index + 1}>第 {index + 1} 页</option>)}</select><span>/ {pageCount} 页</span></label>
              <button type="button" disabled={streamPage >= pageCount} onClick={() => setStreamPage((page) => page + 1)} className="h-7 rounded-md border border-border px-2.5 disabled:cursor-not-allowed disabled:opacity-40">下一页</button>
            </div>
          </div>
        </section>
      </div>

      <AnimatePresence>
        {inspectorOpen && (
          <motion.aside initial={{ x: 24, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 24, opacity: 0 }} transition={{ duration: .16 }} className="fixed bottom-0 right-0 top-[52px] z-30 w-[310px] overflow-y-auto border-l border-border bg-card shadow-xl xl:sticky xl:top-0 xl:z-auto xl:h-[calc(100vh-52px)] xl:self-start xl:shadow-none">
            <Inspector item={selected} onClose={() => setInspectorOpen(false)} />
          </motion.aside>
        )}
      </AnimatePresence>

      {reviewFor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4" onClick={() => setReviewFor(null)}>
          <div className="w-full max-w-md rounded-lg border border-border bg-surface-1 p-5 shadow-xl" onClick={(event) => event.stopPropagation()}>
            <h3 className="text-sm font-semibold text-text">复核处置</h3>
            <p className="mt-1 break-all font-mono text-[11px] text-text-muted">{reviewFor.tool_call_id} · {priorityLabel(reviewFor.priority)}</p>
            <div className="mt-2 rounded-md border border-border bg-bg-subtle px-3 py-2 text-[11px] text-text-secondary">
              <div>裁决：{reviewFor.decision === 'allow' ? '已放行' : '已阻断'} · 置信度 {Math.round(reviewFor.confidence * 100)}%</div>
              <div className="mt-1">{reviewFor.reason || '—'}</div>
            </div>
            {reviewFor.agent_trace?.length > 0 && (
              <div className="mt-2 rounded-md border border-border bg-bg-subtle px-3 py-2">
                <div className="mb-1 text-[10px] font-semibold text-text-muted">Watcher Agent 调查轨迹</div>
                <div className="max-h-32 space-y-1 overflow-y-auto text-[10px] text-text-secondary">
                  {reviewFor.agent_trace.map((step, index) => (
                    <div key={`${step.iteration}-${index}`} className="flex gap-2"><span className="w-14 shrink-0 text-text-muted">{step.role === 'tool_call' ? '调用工具' : step.role === 'tool_result' ? '工具结果' : step.role === 'verdict' ? '判决' : '思考'}</span><span className="min-w-0 break-words">{step.content}</span></div>
                  ))}
                </div>
              </div>
            )}
            <label className="mt-3 block text-[11px] text-text-secondary">
              <span className="mb-1 block">处置结论</span>
              <select value={reviewResolution} onChange={(event) => setReviewResolution(event.target.value as typeof reviewResolution)} className="field">
                <option value="confirmed">确认（与系统判断一致）</option>
                <option value="false_positive">误报（系统判断过严）</option>
                <option value="rejected">不认同（应更严格）</option>
                <option value="suggest_rule">建议沉淀为规则</option>
              </select>
            </label>
            <label className="mt-3 block text-[11px] text-text-secondary">
              <span className="mb-1 block">复核备注</span>
              <textarea rows={3} value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} className="field" placeholder="选填，写入审计" />
            </label>
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" onClick={() => setReviewFor(null)} className="rounded-md border border-border px-3 py-2 text-xs text-text-secondary">取消</button>
              <button type="button" disabled={resolving} onClick={() => void submitResolve()} className="rounded-md bg-primary px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">{resolving ? '提交中…' : '提交处置'}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function Metric({ label, value, accent, danger }: { label: string; value: number; accent?: boolean; danger?: boolean }) {
  return <div className="border-l border-border px-4 py-4 first:border-l-0"><div className={`font-mono text-2xl font-semibold leading-none tabular-nums ${danger ? 'text-danger' : accent ? 'text-primary' : 'text-text'}`}>{value}</div><div className="mt-2 text-[11px] text-text-muted">{label}</div></div>
}

function FilterSelect({ label, value, onChange, options, allowAll = true }: { label: string; value: string; onChange: (value: string) => void; options: string[][]; allowAll?: boolean }) {
  return <label className="block min-w-0"><span className="mb-1 block text-[10px] text-text-muted">{label}</span><select value={value} onChange={(event) => onChange(event.target.value)} className="h-8 w-full rounded-md border border-border bg-card px-2 text-xs outline-none focus:border-primary">{allowAll && <option value="">全部</option>}{options.map(([id, text]) => <option key={id} value={id}>{text}</option>)}</select></label>
}

function Th({ children }: { children: React.ReactNode }) { return <th className="whitespace-nowrap px-3 py-2.5 font-medium">{children}</th> }
function Td({ children, mono }: { children: React.ReactNode; mono?: boolean }) { return <td className={`max-w-[150px] truncate whitespace-nowrap px-3 py-2.5 text-text-secondary ${mono ? 'font-mono text-[10px] text-text' : ''}`}>{children}</td> }

function Risk({ level }: { level: string }) {
  return <span className="inline-flex items-center gap-1.5"><span className={`h-1.5 w-1.5 rounded-full ${riskDot(level)}`} />{severityText[level] || level}</span>
}

function Result({ value }: { value: string }) {
  const cls = value === '已放行' || value === '已完成' ? 'text-success' : value === '已阻断' || value === '失败' ? 'text-danger' : 'text-warning'
  return <span className={`inline-flex items-center gap-1.5 ${cls}`}><span className="h-1.5 w-1.5 rounded-full bg-current" />{value}</span>
}

function watcherVerdict(item: ToolEvent) {
  if (item.analysis?.signals?.includes('watcher_disabled')) return '未启用'
  if (item.analysis?.signals?.some((s) => ['watcher_timeout', 'watcher_deadline_budget', 'watcher_agent_failed', 'watcher_agent_timeout', 'watcher_llm_error'].includes(s))) return '安全回退拒绝'
  if (['rule', 'contract', 'dataflow'].includes(item.analysis?.watcherDecision || '')) return '未执行（前置策略已裁决）'
  if (item.analysis?.decision === 'deny') return '建议阻断'
  if (item.analysis?.decision === 'allow') return '建议放行'
  if (item.analysis?.decision === 'ask') return '不应出现'
  return '无 Watcher 结论'
}

function deciderName(item: ToolEvent) {
  const names: Record<string, string> = { rules: '确定性规则', contract: 'Skill 契约', dataflow: '数据流策略', watcher: 'Watcher Agent', policy: '默认策略', pointer_timeout: 'Pointer 超时保护', backend_timeout: '自动研判超时保护', approval_window: '人工窗口（兼容）', operator_logout: '管理员退出保护', audit: '审计故障保护', scanner: '安全扫描器', operator: '人工操作员（兼容）', 'local-dashboard': '人工操作员（兼容）', 'dashboard-token': '人工操作员（兼容）' }
  return names[item.decidedBy || ''] || item.decidedBy || '—'
}

function Inspector({ item, onClose }: { item?: EventItem; onClose: () => void }) {
  const [moreOpen, setMoreOpen] = useState(false)
  const itemKey = item ? eventKey(item) : ''
  useEffect(() => setMoreOpen(false), [itemKey])
  if (!item) return <div className="p-5"><div className="flex items-center justify-between"><h2 className="font-semibold">事件详情</h2><button type="button" onClick={onClose} className="text-primary">收起</button></div><p className="mt-10 text-center text-xs text-text-muted">选择事件查看详情</p></div>
  const args = item.kind === 'tool' ? record(item.params) : {}
  const level = severity(item)
  const versions = item.kind === 'tool' ? splitVersion(item.configVersion) : { system: '', group: '' }
  const riskClass = severityRank[level] >= 3 ? 'bg-danger-light text-danger' : level === 'medium' ? 'bg-warning-light text-warning' : 'bg-success-light text-success'
  const ruleId = item.kind === 'tool' ? item.violation?.rule || item.rule?.id || item.ruleHit || '' : ''
  return <div className="min-h-full pb-20">
    <div className="sticky top-0 z-10 flex h-14 items-center justify-between border-b border-border bg-card px-4"><h2 className="font-semibold">事件详情</h2><button type="button" onClick={onClose} className="text-xs text-primary">收起</button></div>
    <div className="px-4 py-3"><div className="mb-4 flex items-center gap-2"><span className={`rounded-[4px] px-2 py-1 text-xs font-medium ${riskClass}`}>{severityText[level] || level}</span><span className="text-xs text-text-secondary">{status(item)}</span></div>
      <DetailRows rows={[
        ['事件类型', item.kind === 'tool' ? `工具调用 · ${item.toolName}` : '模型调用'], ['时间', new Date(item.timestamp).toLocaleString('zh-CN')], ['主机', item.hostName || item.hostId || '—'], ['主机组', hostGroup(item)],
        ['发起人', item.kind === 'tool' ? item.agentId || item.principal || String(args.user || '未知用户') : item.principal || '未知用户'], ['命令 / 工具', command(item)], ['工作目录 / 路径', item.kind === 'tool' ? String(args.cwd || args.path || '—') : '—'],
        ['会话 ID', item.sessionId || '—'], ['事件 ID', item.kind === 'tool' ? item.toolCallId : item.runId],
      ]} />
    </div>
    {item.kind === 'tool' && <InspectorSection title="匹配规则"><DetailRows rows={[[ '规则', ruleId || '未命中确定性规则' ], ['规则来源', item.rule?.source || (item.violation ? 'Skill 契约' : '—')], ['规则版本', item.rule?.version != null ? String(item.rule.version) : '—'], ['匹配策略', source(item)], ['严重性', severityText[level] || level]]} /></InspectorSection>}
    {item.kind === 'tool' && <InspectorSection title="Watcher Agent 结论"><DetailRows rows={[[ '判定', watcherVerdict(item) ], ['理由', item.analysis?.reasoning || item.analysis?.reason || (item.analysis?.signals?.includes('watcher_disabled') ? 'Watcher 未配置，安全回退拒绝' : '—')], ['置信度', item.analysis?.confidence != null ? `${Math.round(item.analysis.confidence * 100)}%` : '—'], ['复核优先级', priorityLabel(item.analysis?.reviewPriority)]]} /></InspectorSection>}
    {item.kind === 'tool' && item.status === 'resolved' && <InspectorSection title="裁决结果"><DetailRows rows={[[ '结果', status(item) ], ['裁决方', deciderName(item) ], ['理由', item.decisionReason || '—'], ['复核优先级', priorityLabel(item.reviewPriority || item.analysis?.reviewPriority)], ['守卫命中数', item.guardHits != null ? String(item.guardHits) : '—'], ['Pointer 应用', item.deliveryApplied === true ? '已确认应用' : item.deliveryAcknowledged === true ? '已确认未应用' : item.deliveryAcknowledged === false ? '未收到确认' : '—'], ['交付说明', item.deliveryReason || '—'], ['耗时', durationText(item)]]} /></InspectorSection>}
    {item.kind === 'api' && <InspectorSection title="模型运行"><DetailRows rows={[[ '运行结果', status(item) ], ['意图', item.intent || '—'], ['耗时', durationText(item) ], ['Token', item.usage?.total != null ? String(item.usage.total) : '—']]} /></InspectorSection>}
    {item.kind === 'tool' && <InspectorSection title="审计上下文"><DetailRows rows={[[ '系统配置', versions.system ? `v${versions.system}` : '—' ], ['主机组配置', versions.group ? `${hostGroup(item)} · v${versions.group}` : '—' ], ['生效规则', item.ruleVersions?.length ? <div key="effective-rules" className="flex flex-wrap gap-1">{item.ruleVersions.map((value) => { const ruleVersion = splitRuleVersion(value); return <span key={value} className="rounded bg-bg-subtle px-1.5 py-0.5 font-mono text-[10px] text-text-secondary">#{ruleVersion.id}{ruleVersion.version ? ` · v${ruleVersion.version}` : ''}</span> })}</div> : '无生效规则' ], ['会话关联', item.sessionReliable === true ? '可靠' : item.sessionReliable === false ? '回退关联' : item.sessionSource || '—' ]]}/></InspectorSection>}
    <div className="sticky bottom-0 flex gap-2 border-t border-border bg-card p-4">
      <button type="button" onClick={() => setMoreOpen((value) => !value)} className="rounded-md border border-border px-3 py-2.5 text-sm text-text-secondary">更多</button>
      {moreOpen && <div className="absolute bottom-11 right-0 w-36 rounded-md border border-border bg-card p-1 text-xs shadow-lg">{item.sessionId && <a href={`/audit/sessions/${encodeURIComponent(item.sessionId)}`} className="block rounded px-3 py-2 text-text-secondary hover:bg-primary-pale hover:text-primary">查看会话</a>}<button type="button" onClick={() => { void navigator.clipboard?.writeText(item.kind === 'tool' ? item.toolCallId : item.runId); toast('事件 ID 已复制', 'ok') }} className="block w-full rounded px-3 py-2 text-left text-text-secondary hover:bg-primary-pale hover:text-primary">复制事件 ID</button></div>}
    </div>
  </div>
}

function InspectorSection({ title, children }: { title: string; children: React.ReactNode }) { return <section className="border-t border-border px-4 py-4"><h3 className="mb-3 text-[13px] font-semibold">{title}</h3>{children}</section> }
function DetailRows({ rows }: { rows: Array<[string, React.ReactNode]> }) { return <dl className="grid grid-cols-[68px_minmax(0,1fr)] gap-x-3 gap-y-2 text-[11px]"><>{rows.map(([label, value]) => <div className="contents" key={label}><dt className="text-text-muted">{label}</dt><dd className="min-w-0 break-words text-text-secondary">{value}</dd></div>)}</></dl> }
