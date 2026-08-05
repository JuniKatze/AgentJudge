import { AnimatePresence, motion } from 'motion/react'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import Icon from '../components/Icon'
import PageHeader from '../components/PageHeader'
import { extendApproval, getRuntimeEvents } from '../lib/api'
import { useAuth } from '../lib/auth-context'
import { useDash } from '../lib/dash-context'
import type { EventItem, ToolEvent } from '../lib/store'
import { toast } from '../lib/toast-store'

type Filters = { time: string; group: string; host: string; risk: string; source: string; query: string }

const EMPTY_FILTERS: Filters = { time: '1h', group: '', host: '', risk: '', source: '', query: '' }
const RANGE_MS: Record<string, number> = { '1h': 60 * 60 * 1000, '24h': 24 * 60 * 60 * 1000, '7d': 7 * 24 * 60 * 60 * 1000 }
const severityRank: Record<string, number> = { critical: 4, high: 3, medium: 2, low: 1 }
const severityText: Record<string, string> = { critical: '严重', high: '高危', medium: '中危', low: '低危' }

function ago(ms: number) {
  return new Date(Date.now() - ms).toISOString()
}

const DEMO_ITEMS: EventItem[] = [
  {
    kind: 'tool', toolCallId: 'tc-001', hostId: 'host-prod-01', hostName: 'host-prod-01', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'rm -rf /tmp/*', cwd: '/root', user: 'ops_admin' }, sessionId: 'sess-20250606-153516-8d5f', runId: 'run-001',
    timestamp: ago(128000), createdAt: 108, status: 'analyzed', agentId: 'ops_admin', intent: '清理临时目录',
    analysis: { decision: 'ask', severity: 'high', confidence: .92, reasoning: '删除命令可能导致系统文件不可恢复。', watcherDecision: 'watcher' },
  },
  {
    kind: 'tool', toolCallId: 'tc-002', hostId: 'host-prod-02', hostName: 'host-prod-02', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'chmod 777 /etc/passwd', cwd: '/home/deploy', user: 'app_deploy' }, sessionId: 'sess-02', timestamp: ago(107000), createdAt: 107,
    status: 'analyzed', agentId: 'app_deploy', analysis: { decision: 'ask', severity: 'medium', confidence: .87, reasoning: '敏感账户文件权限变更。' },
  },
  {
    kind: 'tool', toolCallId: 'tc-003', hostId: 'host-test-01', hostName: 'host-test-01', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'kubectl delete pod --all', cwd: '/workspace', user: 'dev_user' }, sessionId: 'sess-03', timestamp: ago(185000), createdAt: 106,
    status: 'analyzed', agentId: 'dev_user', analysis: { decision: 'ask', severity: 'high', confidence: .95, reasoning: '批量删除工作负载。' },
  },
  {
    kind: 'tool', toolCallId: 'tc-004', hostId: 'host-prod-01', hostName: 'host-prod-01', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'ls -l /var/log', cwd: '/home/ops', user: 'ops_admin' }, sessionId: 'sess-04', timestamp: ago(205000), createdAt: 105,
    status: 'resolved', decision: 'allow', decidedBy: 'rules', agentId: 'ops_admin', analysis: { decision: 'allow', severity: 'low', confidence: .99 },
  },
  {
    kind: 'tool', toolCallId: 'tc-005', hostId: 'host-web-03', hostName: 'host-web-03', toolName: 'exec', toolKind: 'exec',
    params: { cmdline: 'systemctl restart nginx', cwd: '/', user: 'web_ops' }, sessionId: 'sess-05', timestamp: ago(230000), createdAt: 104,
    status: 'resolved', decision: 'allow', decidedBy: 'policy', agentId: 'web_ops', analysis: { decision: 'allow', severity: 'medium', confidence: .91 },
  },
  {
    kind: 'tool', toolCallId: 'tc-006', hostId: 'host-test-02', hostName: 'host-test-02', toolName: 'read', toolKind: 'read',
    params: { path: '/etc/shadow', user: 'qa_user' }, sessionId: 'sess-06', timestamp: ago(260000), createdAt: 103,
    status: 'resolved', decision: 'deny', decidedBy: 'rules', agentId: 'qa_user', analysis: { decision: 'deny', severity: 'high', confidence: .98, reasoning: '敏感凭据文件受保护。' },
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
  if (item.decidedBy === 'backend_timeout') return '审批超时保护'
  if (item.decidedBy === 'approval_window') return '人工审批窗口保护'
  if (item.decidedBy === 'operator_logout') return '管理员退出保护'
  if (item.decidedBy === 'audit') return '审计故障保护'
  if (item.analysis?.signals?.includes('watcher_disabled') || item.decidedBy === 'policy') return '默认策略'
  if (item.decidedBy && !['watcher'].includes(item.decidedBy)) return '人工审批'
  if (item.status !== 'resolved' && item.analysis?.decision === 'ask') return '人工复核'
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
  if (item.status === 'analyzed') return item.analysis?.decision === 'ask' ? '待审批' : '研判完成'
  return item.decision === 'allow' ? '已放行' : '已阻断'
}

function awaitsOperator(item: EventItem): item is ToolEvent {
  return item.kind === 'tool'
    && item.status === 'analyzed'
    && item.analysis?.decision === 'ask'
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

function remainingTime(deadlineAt?: string, now = Date.now()) {
  if (!deadlineAt) return ''
  const deadline = Date.parse(deadlineAt)
  if (!Number.isFinite(deadline)) return ''
  const total = Math.max(0, Math.ceil((deadline - now) / 1000))
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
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

export default function Approvals() {
  const { state, connected, sendDecision } = useDash()
  const { user } = useAuth()
  const demoMode = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('demo') === '1'
  const canApprove = !user?.role || user.role === 'admin' || user.role === 'approver'
  const canApproveThis = (item: ToolEvent) => canApprove && (
    !user?.role || user.role === 'admin'
    || (item.approverIds && item.approverIds.length > 0
      ? item.approverIds.map(String).includes(String(user.userId))
      : (!item.approvers || item.approvers.length === 0 || item.approvers.includes(user.username)))
  )
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS)
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [refreshMs, setRefreshMs] = useState(5000)
  const [pageSize, setPageSize] = useState(20)
  const [streamPage, setStreamPage] = useState(1)
  const [now, setNow] = useState(Date.now())
  const [deciding, setDeciding] = useState<Set<string>>(() => new Set())
  const [activeSection, setActiveSection] = useState<'pending' | 'stream'>('pending')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [selectedKey, setSelectedKey] = useState('')
  const [inspectorOpen, setInspectorOpen] = useState(() => typeof window === 'undefined' || window.innerWidth >= 1280)
  const [reasonFor, setReasonFor] = useState<ToolEvent | null>(null)
  const [reasonText, setReasonText] = useState('')
  const [allowSession, setAllowSession] = useState(false)

  const { data: persistedItems = [], isError: historyError, refetch } = useQuery({
    queryKey: ['runtime-events', filters.time],
    queryFn: () => getRuntimeEvents(filters.time),
    enabled: !demoMode,
    refetchInterval: autoRefresh ? refreshMs : false,
  })

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])

  const sourceItems = useMemo(() => {
    if (demoMode && state.items.length === 0) return DEMO_ITEMS
    const byKey = new Map<string, EventItem>()
    persistedItems.forEach((item) => byKey.set(eventKey(item), item))
    // Runtime events win over their persisted counterpart: they contain the
    // newest pending/resolution state while an audit write is still settling.
    // 版本防护:持久化投影(approval_states 权威状态)更新时——例如本页离线期间
    // 审批在他端被裁决——不让本地较旧的运行时卡片盖回去。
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

  const pending = useMemo(() => filtered
    .filter(awaitsOperator)
    .sort((a, b) => (severityRank[severity(b)] || 0) - (severityRank[severity(a)] || 0) || a.createdAt - b.createdAt), [filtered])
  const pendingHigh = pending.filter((item) => item.analysis?.askLevel === 'high')
  const pendingLow = pending.filter((item) => item.analysis?.askLevel !== 'high')
  const stream = useMemo(() => [...filtered].sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp) || b.createdAt - a.createdAt), [filtered])
  const pageCount = Math.max(1, Math.ceil(stream.length / pageSize))
  const pageStart = (streamPage - 1) * pageSize
  const visibleStream = useMemo(() => stream.slice(pageStart, pageStart + pageSize), [stream, pageStart, pageSize])
  const highCount = filtered.filter((item) => severityRank[severity(item)] >= 3).length

  useEffect(() => setStreamPage(1), [filters, pageSize])

  useEffect(() => {
    if (streamPage > pageCount) setStreamPage(pageCount)
  }, [pageCount, streamPage])

  useEffect(() => {
    const selectedItem = filtered.find((item) => eventKey(item) === selectedKey)
    const selectedIsPending = selectedItem?.kind === 'tool' && selectedItem.status !== 'resolved'
    if (!selectedIsPending && visibleStream.length && !visibleStream.some((item) => eventKey(item) === selectedKey)) {
      setSelectedKey(eventKey(visibleStream[0]))
    }
  }, [filtered, selectedKey, visibleStream])

  useEffect(() => {
    const first = pending[0] || stream[0]
    if ((!selectedKey || !filtered.some((item) => eventKey(item) === selectedKey)) && first) setSelectedKey(eventKey(first))
    if (!first && selectedKey) setSelectedKey('')
  }, [filtered, pending, stream, selectedKey])

  useEffect(() => {
    const pendingIds = new Set(pending.map((item) => item.toolCallId))
    setDeciding((current) => {
      const next = new Set([...current].filter((id) => pendingIds.has(id)))
      return next.size === current.size ? current : next
    })
  }, [pending])

  const selected = filtered.find((item) => eventKey(item) === selectedKey) || pending[0] || stream[0]
  const select = (item: EventItem) => {
    const key = eventKey(item)
    if (inspectorOpen && selectedKey === key) {
      setInspectorOpen(false)
      return
    }
    setSelectedKey(key)
    setInspectorOpen(true)
  }
  const hostIsConnected = (item: ToolEvent) => state.statuses[item.hostId] === 'connected'
  const decide = (item: ToolEvent, decision: 'allow' | 'refuse', reason = '', sessionAllow = false) => {
    if (!connected) {
      toast('实时通道未连接，无法提交审批', 'error')
      return
    }
    if (!hostIsConnected(item)) {
      toast('目标主机未连接，无法提交审批', 'error')
      return
    }
    if (!awaitsOperator(item) || deciding.has(item.toolCallId)) return
    setDeciding((current) => new Set(current).add(item.toolCallId))
    sendDecision(item.toolCallId, decision, reason, sessionAllow)
    toast(`已提交${decision === 'allow' ? '允许' : '拒绝'}，等待宿主 Agent 确认`, 'info')
  }

  const requestDecision = (item: ToolEvent, decision: 'allow' | 'refuse') => {
    if (decision === 'allow') {
      setReasonText('')
      setAllowSession(false)
      setReasonFor(item)
      return
    }
    decide(item, 'refuse', '')
  }

  const submitAllowWithReason = () => {
    if (!reasonFor || !reasonText.trim()) return
    decide(reasonFor, 'allow', reasonText.trim(), allowSession)
    setReasonFor(null)
  }

  const selectedCanApprove = selected?.kind === 'tool' ? canApproveThis(selected) : false

  const extend = async (item: ToolEvent) => {
    try {
      await extendApproval(item.toolCallId, 30)
      toast('已延长人工窗口 30 秒', 'ok')
    } catch (error) {
      toast(error instanceof Error ? error.message : '延长失败', 'error')
    }
  }

  const reset = () => { setDraft(EMPTY_FILTERS); setFilters(EMPTY_FILTERS) }
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })

  return (
    <div className="flex min-h-full bg-card" data-testid="page-approvals">
      <div className="min-w-0 flex-1 p-5 md:p-7">
        <PageHeader title="实时事务审批">
          审批高风险调用，并查看多 Agent 实时事件。
        </PageHeader>
        <div className="grid grid-cols-3 border-y border-border">
          <Metric label="待审批" value={pending.length} accent />
          <Metric label="范围内事件" value={demoMode ? 128 : filtered.length} />
          <Metric label="范围内高危" value={demoMode ? 7 : highCount} danger />
        </div>
        <p className="mt-2 text-xs text-text-secondary">待审批调用保持在固定工作区；下方事件流只按时间排列，不因新风险事件跳动。</p>

        <div className="mt-5 flex flex-col items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
          <div className="grid w-full grid-cols-2 rounded-md border border-border bg-bg-subtle p-0.5 text-xs sm:w-[260px]">
            <button type="button" onClick={() => { setActiveSection('pending'); scrollTo('pending-area') }} className={`rounded-[4px] px-3 py-2 font-medium ${activeSection === 'pending' ? 'bg-primary text-white' : 'text-text-secondary hover:bg-card hover:text-primary'}`}>待审批（{pending.length}）</button>
            <button type="button" onClick={() => { setActiveSection('stream'); scrollTo('stream-area') }} className={`rounded-[4px] px-3 py-2 font-medium ${activeSection === 'stream' ? 'bg-primary text-white' : 'text-text-secondary hover:bg-card hover:text-primary'}`}>实时事件流</button>
          </div>
          <div className="flex items-center gap-2 text-xs text-text-secondary">
            <div className="relative"><button type="button" onClick={() => setSettingsOpen((value) => !value)} title="查看实时通道和历史数据同步状态" className={`flex h-8 items-center gap-2 rounded-md border bg-card px-3 hover:border-primary ${historyError || !connected ? 'border-danger/40 text-danger' : 'border-border text-text-secondary'}`} aria-expanded={settingsOpen}><span className={`h-1.5 w-1.5 rounded-full ${historyError || !connected ? 'bg-danger' : 'bg-success'}`} />{historyError || !connected ? '数据同步异常' : '数据同步正常'}<Icon name="settings" size={13} /></button>{settingsOpen && <div className="absolute right-0 top-9 z-20 w-56 rounded-md border border-border bg-card p-3 text-xs shadow-lg"><div className="mb-3 font-medium text-text">数据同步</div><div className="space-y-2 border-b border-border pb-3 text-text-secondary"><div className="flex items-center justify-between"><span>实时事件通道</span><span className={connected ? 'text-success' : 'text-danger'}>{connected ? '已连接' : '重连中'}</span></div><div className="flex items-center justify-between"><span>历史审批记录</span><span className={historyError ? 'text-danger' : 'text-success'}>{historyError ? '同步失败' : '已同步'}</span></div></div><div className="mt-3 flex items-center justify-between"><span className="text-text-secondary">自动同步历史</span><button type="button" onClick={() => setAutoRefresh((value) => !value)} className={`relative h-5 w-9 rounded-full transition-colors ${autoRefresh ? 'bg-primary' : 'bg-border-strong'}`} aria-pressed={autoRefresh}><span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${autoRefresh ? 'left-[18px]' : 'left-0.5'}`} /></button></div><label className="mt-3 block"><span className="mb-1.5 block text-text-secondary">同步频率</span><select value={refreshMs} disabled={!autoRefresh} onChange={(event) => setRefreshMs(Number(event.target.value))} className="field h-8 min-h-0 py-1 disabled:cursor-not-allowed disabled:opacity-50"><option value={5000}>5 秒</option><option value={10000}>10 秒</option><option value={30000}>30 秒</option></select></label><button type="button" onClick={() => void refetch()} className="mt-3 w-full rounded-md border border-border px-2 py-1.5 text-primary hover:border-primary">立即同步</button></div>}</div>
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

        <div className="mt-3 overflow-x-auto rounded-[4px] border border-primary/35 bg-primary-pale px-3 py-2 text-[11px]">
          <div className="flex min-w-[540px] items-center justify-between gap-4 whitespace-nowrap">
            <div className="flex items-center gap-3 text-text-secondary"><span>规则生效范围：</span><b className="text-primary">全局规则</b><span>→</span><b className="text-primary">主机组规则</b><span>→</span><b className="text-primary">本次裁决</b></div>
            <button type="button" disabled={!selected} onClick={() => setInspectorOpen(true)} className="text-primary hover:underline disabled:cursor-not-allowed disabled:text-text-muted disabled:no-underline">查看当前事件规则</button>
          </div>
        </div>

        <section id="pending-area" className="mt-3 scroll-mt-3" aria-labelledby="pending-title">
          <div className="mb-2 flex items-center gap-2"><h2 id="pending-title" className="text-[15px] font-semibold">待审批</h2><span className="rounded bg-primary-pale px-1.5 py-0.5 font-mono text-[10px] text-primary">{pending.length}</span><span className="text-xs text-text-muted">固定工作区 · 高优先级优先</span></div>
          {pendingHigh.length > 0 && (
            <div className="mb-2">
              <div className="mb-1 flex items-center gap-2 text-[11px] font-semibold text-danger"><span className="h-1.5 w-1.5 rounded-full bg-danger" />高优先级（需立即处理）<span className="font-mono text-text-muted">{pendingHigh.length}</span></div>
              <div className="overflow-x-auto rounded-md border border-danger/25">
                <table className="w-full min-w-[820px] border-collapse text-left text-[11px]">
                  <thead className="bg-bg-subtle text-text-secondary"><tr><Th>风险等级</Th><Th>命令 / 工具</Th><Th>主机</Th><Th>主机组</Th><Th>发起人</Th><Th>策略来源</Th><Th>剩余时间</Th><Th>请求时间</Th><Th>操作</Th></tr></thead>
                  <tbody>
                    {pendingHigh.map((item) => <PendingRows key={item.toolCallId} item={item} now={now} canApprove={canApproveThis(item)} decisionDisabled={!canApproveThis(item) || !connected || !hostIsConnected(item) || deciding.has(item.toolCallId)} deciding={deciding.has(item.toolCallId)} selected={selected && eventKey(selected) === eventKey(item)} onSelect={() => select(item)} onDecision={(decision) => requestDecision(item, decision)} onExtend={() => void extend(item)} />)}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          {pendingLow.length > 0 && (
            <div className="mb-2">
              <div className="mb-1 flex items-center gap-2 text-[11px] font-semibold text-text-secondary"><span className="h-1.5 w-1.5 rounded-full bg-warning" />低优先级（可稍后）<span className="font-mono text-text-muted">{pendingLow.length}</span></div>
              <div className="overflow-x-auto rounded-md border border-border">
                <table className="w-full min-w-[820px] border-collapse text-left text-[11px]">
                  <thead className="bg-bg-subtle text-text-secondary"><tr><Th>风险等级</Th><Th>命令 / 工具</Th><Th>主机</Th><Th>主机组</Th><Th>发起人</Th><Th>策略来源</Th><Th>剩余时间</Th><Th>请求时间</Th><Th>操作</Th></tr></thead>
                  <tbody>
                    {pendingLow.map((item) => <PendingRows key={item.toolCallId} item={item} now={now} canApprove={canApproveThis(item)} decisionDisabled={!canApproveThis(item) || !connected || !hostIsConnected(item) || deciding.has(item.toolCallId)} deciding={deciding.has(item.toolCallId)} selected={selected && eventKey(selected) === eventKey(item)} onSelect={() => select(item)} onDecision={(decision) => requestDecision(item, decision)} onExtend={() => void extend(item)} />)}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          {!pending.length && <div className="rounded-md border border-border px-4 py-10 text-center text-xs text-text-muted">当前没有等待处理的调用</div>}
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
            <Inspector item={selected} connected={connected} canApprove={selectedCanApprove} decisionEnabled={selected?.kind === 'tool' ? hostIsConnected(selected) : false} deciding={selected?.kind === 'tool' && deciding.has(selected.toolCallId)} onClose={() => setInspectorOpen(false)} onDecision={(decision) => selected?.kind === 'tool' && requestDecision(selected, decision)} onExtend={() => selected?.kind === 'tool' && void extend(selected)} />
          </motion.aside>
        )}
      </AnimatePresence>

      {reasonFor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4" onClick={() => setReasonFor(null)}>
          <div className="w-full max-w-sm rounded-lg border border-border bg-surface-1 p-5 shadow-xl" onClick={(event) => event.stopPropagation()}>
            <h3 className="text-sm font-semibold text-text">放行理由（必填）</h3>
            <p className="mt-1 break-all font-mono text-[11px] text-text-muted">{reasonFor.toolCallId}</p>
            <textarea autoFocus value={reasonText} onChange={(event) => setReasonText(event.target.value)} rows={3} className="field mt-3" placeholder="说明为什么允许这次操作，将写入审计" />
            <label className="mt-3 flex items-center gap-2 text-[11px] text-text-secondary">
              <input type="checkbox" checked={allowSession} onChange={(event) => setAllowSession(event.target.checked)} />
              同时允许本会话相同操作（需系统开启会话免审）
            </label>
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" onClick={() => setReasonFor(null)} className="rounded-md border border-border px-3 py-2 text-xs text-text-secondary">取消</button>
              <button type="button" disabled={!reasonText.trim()} onClick={submitAllowWithReason} className="rounded-md bg-primary px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">确认放行</button>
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

function PendingRows({ item, now, selected, canApprove, decisionDisabled, deciding, onSelect, onDecision, onExtend }: { item: ToolEvent; now: number; selected: boolean; canApprove: boolean; decisionDisabled: boolean; deciding: boolean; onSelect: () => void; onDecision: (decision: 'allow' | 'refuse') => void; onExtend: () => void }) {
  const args = record(item.params)
  return <tr onClick={onSelect} className={`cursor-pointer border-t border-border hover:bg-bg-subtle ${selected ? 'bg-primary-pale outline outline-1 -outline-offset-1 outline-primary' : 'bg-card'}`}>
    <Td><div className="flex items-center gap-1.5"><Risk level={severity(item)} />{item.reviewedBy && <span title="已预审，等待第二人确认" className="rounded bg-primary-pale px-1 py-0.5 text-[9px] font-semibold text-primary">已预审</span>}{item.escalated && <span title="审批 SLA 到期已升级" className="rounded bg-warning-light px-1 py-0.5 text-[9px] font-semibold text-signal-amber">升级</span>}</div></Td><Td mono>{command(item)}</Td><Td>{item.hostName || item.hostId || '—'}</Td><Td>{hostGroup(item)}</Td><Td>{item.agentId || item.principal || String(args.user || '未知用户')}</Td><Td>{source(item)}</Td><Td><span className={severityRank[severity(item)] >= 3 ? 'font-semibold tabular-nums text-danger' : 'font-semibold tabular-nums text-warning'}>{remainingTime(item.operatorDeadlineAt, now) || '待回传'}</span></Td><Td>{fmtTime(item.timestamp)}</Td>
    <Td><span className="inline-flex items-center gap-2">
      {canApprove ? <><button type="button" disabled={decisionDisabled} onClick={(event) => { event.stopPropagation(); onDecision('allow') }} className="rounded-[4px] bg-primary px-2.5 py-1 text-white disabled:cursor-not-allowed disabled:opacity-50">{deciding ? '提交中' : '允许'}</button><button type="button" disabled={decisionDisabled} onClick={(event) => { event.stopPropagation(); onDecision('refuse') }} className="rounded-[4px] border border-border px-2.5 py-1 text-text-secondary disabled:cursor-not-allowed disabled:opacity-50">拒绝</button></> : <span className="text-[10px] text-text-muted">只读</span>}
      <button type="button" onClick={(event) => { event.stopPropagation(); onExtend() }} className="rounded-[4px] border border-border px-2 py-1 text-[11px] text-text-secondary hover:border-primary hover:text-primary" title="延长人工窗口 30 秒">延长</button>
    </span></Td>
  </tr>
}

function watcherVerdict(item: ToolEvent) {
  if (item.analysis?.signals?.includes('watcher_disabled')) return '未启用'
  if (item.analysis?.signals?.includes('watcher_timeout') || item.analysis?.signals?.includes('watcher_deadline_budget')) return '未完成研判，已转人工'
  if (['rule', 'contract', 'dataflow'].includes(item.analysis?.watcherDecision || '')) return '未执行（前置策略已裁决）'
  if (item.analysis?.decision === 'deny') return '建议阻断'
  if (item.analysis?.decision === 'allow') return '建议放行'
  if (item.analysis?.decision === 'ask') return '需要人工判断'
  return '无 Watcher 结论'
}

function priorityLabel(priority?: string) {
  const labels: Record<string, string> = {
    none: '无需复核', routine: '24h 内复核', urgent: '1h 内复核', critical: '即时 on-call',
  }
  return labels[priority || ''] || '—'
}

function deciderName(item: ToolEvent) {
  const names: Record<string, string> = { rules: '确定性规则', contract: 'Skill 契约', dataflow: '数据流策略', watcher: 'Watcher', policy: '默认策略', pointer_timeout: 'Pointer 超时保护', backend_timeout: '审批超时保护', approval_window: '人工审批窗口保护', operator_logout: '管理员退出保护', audit: '审计故障保护', scanner: '安全扫描器', operator: '人工操作员', 'local-dashboard': '人工操作员', 'dashboard-token': '人工操作员' }
  return names[item.decidedBy || ''] || item.decidedBy || '—'
}

function Inspector({ item, connected, canApprove, decisionEnabled, deciding = false, onClose, onDecision, onExtend }: { item?: EventItem; connected: boolean; canApprove: boolean; decisionEnabled: boolean; deciding?: boolean; onClose: () => void; onDecision: (decision: 'allow' | 'refuse') => void; onExtend: () => void }) {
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
    {item.kind === 'tool' && awaitsOperator(item) && <div className="mb-4 flex items-center justify-between rounded-md border border-primary/25 bg-primary-pale px-3 py-2.5"><div><div className="text-[11px] font-medium text-primary">人工审批窗口</div><div className="mt-0.5 text-[10px] text-text-secondary">超时后将自动阻断</div></div><span className="font-mono text-base font-semibold tabular-nums text-primary">{remainingTime(item.operatorDeadlineAt)}</span></div>}
      {item.kind === 'tool' && item.escalated && <div className="mb-4 rounded-md border border-signal-amber/30 bg-warning-light px-3 py-2 text-[11px] text-signal-amber">审批 SLA 到期，已升级并再次通知处理人。</div>}
      {item.kind === 'tool' && item.reviewedBy && <div className="mb-4 rounded-md border border-primary/25 bg-primary-pale px-3 py-2 text-[11px] text-primary">高危事件已由 {item.reviewedBy} 预审，需要第二位审批人确认。</div>}
      <DetailRows rows={[
        ['事件类型', item.kind === 'tool' ? `工具调用 · ${item.toolName}` : '模型调用'], ['时间', new Date(item.timestamp).toLocaleString('zh-CN')], ['主机', item.hostName || item.hostId || '—'], ['主机组', hostGroup(item)],
        ['发起人', item.kind === 'tool' ? item.agentId || item.principal || String(args.user || '未知用户') : item.principal || '未知用户'], ['命令 / 工具', command(item)], ['工作目录 / 路径', item.kind === 'tool' ? String(args.cwd || args.path || '—') : '—'],
        ['会话 ID', item.sessionId || '—'], ['事件 ID', item.kind === 'tool' ? item.toolCallId : item.runId],
      ]} />
    </div>
    {item.kind === 'tool' && <InspectorSection title="匹配规则"><DetailRows rows={[[ '规则', ruleId || '未命中确定性规则' ], ['规则来源', item.rule?.source || (item.violation ? 'Skill 契约' : '—')], ['规则版本', item.rule?.version != null ? String(item.rule.version) : '—'], ['匹配策略', source(item)], ['严重性', severityText[level] || level]]} /></InspectorSection>}
    {item.kind === 'tool' && <InspectorSection title="Watcher 结论"><DetailRows rows={[[ '判定', watcherVerdict(item) ], ['理由', item.analysis?.reasoning || item.analysis?.reason || (item.analysis?.signals?.includes('watcher_disabled') ? 'Watcher 未配置，本次进入默认人工复核流程' : '—')], ['置信度', item.analysis?.confidence != null ? `${Math.round(item.analysis.confidence * 100)}%` : '—'], ['复核优先级', priorityLabel(item.analysis?.reviewPriority)]]} /></InspectorSection>}
    {item.kind === 'tool' && item.status === 'resolved' && <InspectorSection title="裁决结果"><DetailRows rows={[[ '结果', status(item) ], ['裁决方', deciderName(item) ], ['理由', item.decisionReason || '—'], ['复核优先级', priorityLabel(item.reviewPriority || item.analysis?.reviewPriority)], ['Pointer 应用', item.deliveryApplied === true ? '已确认应用' : item.deliveryAcknowledged === true ? '已确认未应用' : item.deliveryAcknowledged === false ? '未收到确认' : '—'], ['交付说明', item.deliveryReason || '—'], ['耗时', durationText(item)]]} /></InspectorSection>}
    {item.kind === 'api' && <InspectorSection title="模型运行"><DetailRows rows={[[ '运行结果', status(item) ], ['意图', item.intent || '—'], ['耗时', durationText(item) ], ['Token', item.usage?.total != null ? String(item.usage.total) : '—']]} /></InspectorSection>}
    {item.kind === 'tool' && <InspectorSection title="审计上下文"><DetailRows rows={[[ '系统配置', versions.system ? `v${versions.system}` : '—' ], ['主机组配置', versions.group ? `${hostGroup(item)} · v${versions.group}` : '—' ], ['生效规则', item.ruleVersions?.length ? <div key="effective-rules" className="flex flex-wrap gap-1">{item.ruleVersions.map((value) => { const ruleVersion = splitRuleVersion(value); return <span key={value} className="rounded bg-bg-subtle px-1.5 py-0.5 font-mono text-[10px] text-text-secondary">#{ruleVersion.id}{ruleVersion.version ? ` · v${ruleVersion.version}` : ''}</span> })}</div> : '无生效规则' ], ['会话关联', item.sessionReliable === true ? '可靠' : item.sessionReliable === false ? '回退关联' : item.sessionSource || '—' ]]}/></InspectorSection>}
    {awaitsOperator(item) && <div className="sticky bottom-0 flex gap-2 border-t border-border bg-card p-4">
      {canApprove ? <><button type="button" disabled={!connected || !decisionEnabled || deciding} onClick={() => onDecision('allow')} className="flex-1 rounded-md bg-primary px-3 py-2.5 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-50">{deciding ? '提交中' : '允许'}</button><button type="button" disabled={!connected || !decisionEnabled || deciding} onClick={() => onDecision('refuse')} className="flex-1 rounded-md border border-border px-3 py-2.5 text-sm text-text-secondary disabled:cursor-not-allowed disabled:opacity-50">拒绝</button></> : <div className="flex flex-1 items-center justify-center rounded-md border border-border px-3 py-2.5 text-xs text-text-muted">当前角色只读</div>}
      <button type="button" onClick={onExtend} className="rounded-md border border-border px-3 py-2.5 text-sm text-text-secondary hover:border-primary hover:text-primary">延长</button>
      <div className="relative"><button type="button" onClick={() => setMoreOpen((value) => !value)} className="rounded-md border border-border px-3 py-2.5 text-sm text-text-secondary">更多</button>{moreOpen && <div className="absolute bottom-11 right-0 w-36 rounded-md border border-border bg-card p-1 text-xs shadow-lg">{item.sessionId && <a href={`/audit/sessions/${encodeURIComponent(item.sessionId)}`} className="block rounded px-3 py-2 text-text-secondary hover:bg-primary-pale hover:text-primary">查看会话</a>}<button type="button" onClick={() => { void navigator.clipboard?.writeText(item.toolCallId); toast('事件 ID 已复制', 'ok') }} className="block w-full rounded px-3 py-2 text-left text-text-secondary hover:bg-primary-pale hover:text-primary">复制事件 ID</button></div>}</div>
    </div>}
  </div>
}

function InspectorSection({ title, children }: { title: string; children: React.ReactNode }) { return <section className="border-t border-border px-4 py-4"><h3 className="mb-3 text-[13px] font-semibold">{title}</h3>{children}</section> }
function DetailRows({ rows }: { rows: Array<[string, React.ReactNode]> }) { return <dl className="grid grid-cols-[68px_minmax(0,1fr)] gap-x-3 gap-y-2 text-[11px]"><>{rows.map(([label, value]) => <div className="contents" key={label}><dt className="text-text-muted">{label}</dt><dd className="min-w-0 break-words text-text-secondary">{value}</dd></div>)}</></dl> }
