import { useMemo, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AnimatePresence, motion } from 'motion/react'
import PageHeader from '../components/PageHeader'
import Icon from '../components/Icon'
import {
  getAlerts,
  getAuditBlocks,
  getAuditSession,
  getAuditSessions,
  getAuditVerify,
  auditExportUrl,
  getEval,
  getRuleHits,
  getRules,
  getStats,
  getTimeseries,
} from '../lib/api'
import type { AuditCall, AuditSessionSummary } from '../lib/types'
import { useAuth } from '../lib/auth-context'

type View = 'sessions' | 'overview'
type OutcomeFilter = 'all' | 'blocked' | 'manual' | 'allowed'

const SEVERITY_LABEL: Record<string, string> = {
  critical: '严重', high: '高危', medium: '中危', low: '低危', unknown: '未知',
}

const SYSTEM_DECIDERS: Record<string, string> = {
  rules: '确定性规则',
  watcher: 'Watcher',
  policy: '默认策略',
  scanner: '安全扫描器',
  dataflow: '数据流策略',
  dlp: '数据流策略',
  contract: 'Skill 契约',
  audit: '审计故障保护',
  pointer_timeout: 'Pointer 超时保护',
  backend_timeout: '后端超时保护',
  approval_window: '旧人工窗口保护（历史记录）',
  operator_logout: '旧人工会话退出保护（历史记录）',
  honeytoken: '诱捕规则',
  pipeline_error: '监管故障保护',
  shadow: '影子规则',
  unknown: '未知来源',
}

function dateTime(value?: string) {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '—' : parsed.toLocaleString('zh-CN', { hour12: false })
}

function sourceLabel(value?: string | null) {
  if (!value) return '未知来源'
  return SYSTEM_DECIDERS[value] || `其他来源 · ${value}`
}

function actionLabel(action?: string) {
  if (action === 'deny' || action === 'refuse') return '已阻断'
  if (action === 'allow') return '已放行'
  return action || '未知'
}

function MetricStrip({ items }: { items: Array<{ label: string; value: ReactNode; tone?: 'danger' | 'success' }> }) {
  return (
    <div className="grid grid-cols-2 border-y border-border md:grid-cols-4">
      {items.map((item, index) => (
        <div key={item.label} className={`px-4 py-4 ${index % 2 ? 'border-l border-border' : ''} ${index > 1 ? 'border-t border-border md:border-t-0' : ''} md:border-l md:first:border-l-0`}>
          <div className={`font-mono text-2xl font-semibold leading-none tabular-nums ${item.tone === 'danger' ? 'text-danger' : item.tone === 'success' ? 'text-success' : 'text-text'}`}>{item.value}</div>
          <div className="mt-2 text-[11px] text-text-muted">{item.label}</div>
        </div>
      ))}
    </div>
  )
}

function SessionRow({ session, active, onClick }: { session: AuditSessionSummary; active: boolean; onClick: () => void }) {
  const hasRisk = session.denied > 0
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`grid w-full gap-3 px-3 py-4 text-left transition-colors md:grid-cols-[minmax(150px,1fr)_64px_90px_130px_18px] md:items-center ${active ? 'bg-primary-pale' : 'hover:bg-surface-0'}`}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className={`h-2 w-2 shrink-0 rounded-full ${hasRisk ? 'bg-danger' : 'bg-success'}`} />
          <span className="truncate text-sm font-semibold text-text">{session.host_name || '未命名主机'}</span>
        </div>
        <div className="mt-1 truncate pl-4 font-mono text-[10px] text-text-muted">{session.session_id}</div>
      </div>
      <div>
        <div className="text-[10px] text-text-muted md:hidden">调用</div>
        <span className="font-mono text-xs text-text">{session.tool_total}</span>
      </div>
      <div>
        <div className="text-[10px] text-text-muted md:hidden">结果</div>
        <span className={`text-xs font-semibold ${hasRisk ? 'text-danger' : 'text-success'}`}>{hasRisk ? `${session.denied} 次阻断` : '全部放行'}</span>
      </div>
      <div className="text-xs text-text-secondary">{dateTime(session.ended_at || session.started_at)}</div>
      <Icon name="chevron-right" size={14} className={`hidden text-text-muted transition-transform md:block ${active ? 'translate-x-0.5 text-primary' : ''}`} />
    </button>
  )
}

function DecisionChip({ label, value, tone = 'neutral' }: { label: string; value: string; tone?: 'neutral' | 'danger' | 'success' | 'primary' }) {
  const style = tone === 'danger'
    ? 'border-danger/25 bg-danger-light text-danger'
    : tone === 'success'
      ? 'border-success/25 bg-success-light text-success'
      : tone === 'primary'
        ? 'border-primary/25 bg-primary-pale text-primary'
        : 'border-border bg-card text-text-secondary'
  return (
    <span className={`inline-flex min-w-0 items-center gap-1.5 rounded border px-2 py-1 text-[10px] ${style}`}>
      <span className="text-current opacity-65">{label}</span>
      <strong className="truncate font-semibold">{value}</strong>
    </span>
  )
}

function CallRecord({ call, index }: { call: AuditCall; index: number }) {
  const denied = call.final_action === 'deny' || call.final_action === 'refuse'
  const allowed = call.final_action === 'allow'
  const severity = call.severity || 'unknown'
  return (
    <article className="border-t border-border py-4 first:border-t-0">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-[10px] text-text-muted">{index + 1}</span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <code className="truncate text-xs font-semibold text-text">{call.tool_name}</code>
            <span className={`rounded px-2 py-1 text-[10px] font-semibold ${denied ? 'bg-danger-light text-danger' : allowed ? 'bg-success-light text-success' : 'bg-warning-light text-warning'}`}>{actionLabel(call.final_action)}</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-text-muted">
            <span>{dateTime(call.ts)}</span>
            <span title="本次调用的风险判定，不是系统阈值">风险 {SEVERITY_LABEL[severity] || severity}</span>
            {call.confidence != null && <span>置信度 {Math.round(call.confidence * 100)}%</span>}
          </div>
          {call.args && <pre className="mt-3 max-h-24 overflow-auto whitespace-pre-wrap break-all rounded border border-border bg-card px-3 py-2 font-mono text-[10px] leading-5 text-text-secondary">{call.args}</pre>}

          <div className="mt-3 flex flex-wrap items-center gap-1.5" aria-label="裁决链">
            {call.rule_hit
              ? <DecisionChip label="规则" value={call.rule_hit} tone="danger" />
              : <DecisionChip label="规则" value="未命中" />}
            <Icon name="chevron-right" size={10} className="text-text-muted" />
            <DecisionChip label="Watcher" value={call.watcher_decision || '未参与'} tone={call.watcher_decision ? 'primary' : 'neutral'} />
            <Icon name="chevron-right" size={10} className="text-text-muted" />
            <DecisionChip label="最终" value={actionLabel(call.final_action)} tone={denied ? 'danger' : allowed ? 'success' : 'neutral'} />
          </div>

          <dl className="mt-3 grid gap-2 text-[11px]">
            <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">裁决方</dt><dd className="text-text-secondary">{sourceLabel(call.decided_by)}</dd></div>
            <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">裁决理由</dt><dd className="leading-5 text-text-secondary">{call.final_reason || '未记录'}</dd></div>
          </dl>
          {(call.watcher_reason || call.watcher_reasoning) && (
            <details className="mt-3">
              <summary className="cursor-pointer text-[11px] font-medium text-primary">查看 Watcher 分析</summary>
              <div className="mt-2 border-l-2 border-primary/20 pl-3 text-[11px] leading-5 text-text-secondary">{call.watcher_reasoning || call.watcher_reason}</div>
            </details>
          )}
        </div>
      </div>
    </article>
  )
}

function SessionInspector({ sessionId, onClose }: { sessionId: string | null; onClose: () => void }) {
  const { user } = useAuth()
  const { data, isLoading, isError } = useQuery({
    queryKey: ['audit-session', sessionId],
    queryFn: () => getAuditSession(sessionId || ''),
    enabled: Boolean(sessionId),
  })

  if (!sessionId) return null

  const panelClass = 'fixed bottom-0 right-0 top-[52px] z-30 w-[min(420px,calc(100vw-68px))] overflow-y-auto border-l border-border bg-card shadow-xl xl:sticky xl:top-0 xl:z-auto xl:h-[calc(100vh-52px)] xl:w-[420px] xl:shrink-0 xl:self-start xl:shadow-none'

  if (isLoading) return <motion.aside initial={{ x: 24, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 24, opacity: 0 }} transition={{ duration: .16 }} className={`${panelClass} p-6 text-xs text-text-muted`}>正在加载会话详情…</motion.aside>
  if (isError || !data) return <motion.aside initial={{ x: 24, opacity: 0 }} animate={{ x: 0, opacity: 1 }} exit={{ x: 24, opacity: 0 }} transition={{ duration: .16 }} className={`${panelClass} p-6 text-xs text-danger`}><div>会话详情加载失败，请重新选择。</div><button type="button" onClick={onClose} className="mt-4 text-primary">收起</button></motion.aside>

  const session = data.session
  return (
    <motion.aside
      initial={{ x: 24, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      exit={{ x: 24, opacity: 0 }}
      transition={{ duration: .16 }}
      className={panelClass}
      role="complementary"
      aria-label="会话详情"
    >
      <header className="sticky top-0 z-10 border-b border-border bg-card px-5 py-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-text">{session.host_name || '会话详情'}</h2>
            <div className="mt-1 truncate font-mono text-[10px] text-text-muted">{session.session_id}</div>
          </div>
          <button type="button" onClick={onClose} className="flex h-7 w-7 shrink-0 items-center justify-center rounded text-text-muted hover:bg-card hover:text-text" aria-label="收起会话详情"><Icon name="close" size={13} /></button>
        </div>
      </header>

      <div className="px-5 py-4">
        <div className="grid grid-cols-3 divide-x divide-border border-y border-border py-3 text-center">
          <div><div className="font-mono text-lg font-semibold text-text">{session.tool_total}</div><div className="mt-1 text-[10px] text-text-muted">调用</div></div>
          <div><div className="font-mono text-lg font-semibold text-danger">{session.denied}</div><div className="mt-1 text-[10px] text-text-muted">阻断</div></div>
          <div><div className="font-mono text-lg font-semibold text-warning">{session.escalated}</div><div className="mt-1 text-[10px] text-text-muted">非自动裁决</div></div>
        </div>

        <dl className="mt-4 grid gap-2 text-[11px]">
          <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">发起人</dt><dd className="text-text-secondary">{session.agent_id || '未知用户'}</dd></div>
          <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">开始时间</dt><dd className="text-text-secondary">{dateTime(session.started_at)}</dd></div>
          <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">结束时间</dt><dd className="text-text-secondary">{dateTime(session.ended_at)}</dd></div>
        </dl>

        <div className="mt-4 rounded-md border border-border bg-bg-subtle px-3 py-2 text-[10px] leading-5 text-text-muted">
          记录中的风险等级是该次调用的判定结果，不是全局阈值。
          {user?.role !== 'auditor' && <Link to="/system/protection" className="ml-1 font-medium text-primary hover:underline">调整自动放行上限</Link>}
        </div>

        {session.system_prompt && (
          <details className="mt-4 border-t border-border pt-4">
            <summary className="cursor-pointer text-[11px] font-medium text-primary">查看系统提示词</summary>
            <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded border border-border bg-card p-3 font-mono text-[10px] leading-5 text-text-secondary">{session.system_prompt}</pre>
          </details>
        )}

        <div className="mt-5 border-b border-border pb-2 text-[11px] font-semibold text-text">裁决记录 · {data.calls.length}</div>
        {data.calls.length
          ? data.calls.map((call, index) => <CallRecord key={call.id} call={call} index={index} />)
          : <div className="py-10 text-center text-xs text-text-muted">该会话没有工具裁决记录</div>}
      </div>
    </motion.aside>
  )
}

function SessionsView({ active, onChoose }: { active: string | null; onChoose: (id: string) => void }) {
  const [query, setQuery] = useState('')
  const [outcome, setOutcome] = useState<OutcomeFilter>('all')
  const { data: sessions = [], isLoading, isError, refetch } = useQuery({
    queryKey: ['audit-sessions'],
    queryFn: () => getAuditSessions(100),
    staleTime: 30_000,
  })
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return sessions.filter((session) => {
      const matchesText = !needle || [session.session_id, session.host_name, session.agent_id].some((value) => String(value || '').toLowerCase().includes(needle))
      const matchesOutcome = outcome === 'all'
        || (outcome === 'blocked' && session.denied > 0)
        || (outcome === 'manual' && session.escalated > 0)
        || (outcome === 'allowed' && session.tool_total > 0 && session.denied === 0)
      return matchesText && matchesOutcome
    })
  }, [sessions, query, outcome])

  const totals = useMemo(() => sessions.reduce((result, session) => ({
    calls: result.calls + session.tool_total,
    denied: result.denied + session.denied,
    escalated: result.escalated + session.escalated,
  }), { calls: 0, denied: 0, escalated: 0 }), [sessions])

  return (
    <>
      <MetricStrip items={[
        { label: '最近会话', value: sessions.length },
        { label: '工具调用', value: totals.calls },
        { label: '已阻断', value: totals.denied, tone: 'danger' },
        { label: '非自动裁决', value: totals.escalated },
      ]} />

      <div className="my-5 flex flex-wrap items-center gap-3 border-y border-border py-3">
        <label className="relative min-w-[240px] flex-1">
          <input value={query} onChange={(event) => setQuery(event.target.value)} className="field h-9 min-h-9 text-xs" placeholder="搜索会话 ID、主机或发起人" />
        </label>
        <select value={outcome} onChange={(event) => setOutcome(event.target.value as OutcomeFilter)} className="field h-9 min-h-9 w-auto text-xs">
          <option value="all">全部结果</option>
          <option value="blocked">包含阻断</option>
          <option value="manual">包含非自动裁决</option>
          <option value="allowed">全部放行</option>
        </select>
        <span className="font-mono text-[11px] text-text-muted">{filtered.length} / {sessions.length}</span>
      </div>

      <section className="min-w-0">
        <div className="hidden grid-cols-[minmax(150px,1fr)_64px_90px_130px_18px] gap-3 border-b border-border px-3 pb-2 text-[10px] text-text-muted md:grid">
          <span>会话 / 主机</span><span>调用</span><span>结果</span><span>最近活动</span><span />
        </div>
        <div className="divide-y divide-border border-b border-border">
          {filtered.map((session) => <SessionRow key={session.session_id} session={session} active={active === session.session_id} onClick={() => onChoose(session.session_id)} />)}
        </div>
        {isLoading && <div className="py-14 text-center text-xs text-text-muted">正在加载审计会话…</div>}
        {isError && <div className="py-14 text-center"><div className="text-sm font-semibold text-danger">会话记录加载失败</div><button type="button" onClick={() => void refetch()} className="mt-2 text-xs font-medium text-primary">重新加载</button></div>}
        {!isLoading && !isError && !filtered.length && <div className="py-14 text-center"><div className="text-sm font-semibold text-text">没有符合条件的会话</div><div className="mt-1 text-xs text-text-muted">调整搜索词或结果筛选后重试。</div></div>}
      </section>

    </>
  )
}

function OverviewSection({ title, meta, children }: { title: string; meta?: ReactNode; children: ReactNode }) {
  return (
    <section className="border-t border-border pt-4">
      <div className="mb-4 flex items-center justify-between gap-3"><h2 className="text-sm font-semibold text-text">{title}</h2>{meta && <div className="text-[11px] text-text-muted">{meta}</div>}</div>
      {children}
    </section>
  )
}

function OverviewView() {
  const statsQuery = useQuery({ queryKey: ['stats'], queryFn: () => getStats(), staleTime: 30_000 })
  const integrityQuery = useQuery({ queryKey: ['audit-verify'], queryFn: getAuditVerify, staleTime: 60_000 })
  const timeseriesQuery = useQuery({ queryKey: ['timeseries'], queryFn: () => getTimeseries(), staleTime: 30_000 })
  const hitsQuery = useQuery({ queryKey: ['rule-hits'], queryFn: () => getRuleHits(), staleTime: 30_000 })
  const alertsQuery = useQuery({ queryKey: ['alerts'], queryFn: () => getAlerts(), staleTime: 30_000 })
  const rulesQuery = useQuery({ queryKey: ['rules'], queryFn: () => getRules(), staleTime: 30_000 })
  const evaluationQuery = useQuery({ queryKey: ['eval'], queryFn: () => getEval(), staleTime: 30_000 })
  const blocksQuery = useQuery({ queryKey: ['audit-blocks'], queryFn: () => getAuditBlocks(20), staleTime: 30_000 })
  const stats = statsQuery.data
  const integrity = integrityQuery.data
  const timeseries = timeseriesQuery.data || []
  const hits = hitsQuery.data || []
  const alerts = alertsQuery.data || []
  const rules = rulesQuery.data
  const evaluation = evaluationQuery.data
  const blocks = blocksQuery.data || []
  const failed = [statsQuery, integrityQuery, timeseriesQuery, hitsQuery, alertsQuery, rulesQuery, evaluationQuery, blocksQuery].filter((query) => query.isError).length
  const maxBucket = Math.max(1, ...timeseries.map((bucket) => bucket.total))
  const maxHit = Math.max(1, ...hits.map((hit) => hit.count))
  const allRules = [...(rules?.builtin || []), ...(rules?.active || [])]
  const fired = new Set(hits.map((hit) => hit.rule_id))
  const unusedRules = allRules.filter((rule) => !fired.has(rule.id)).length
  const percentage = (value?: number | null) => value == null ? '—' : `${Math.round(value * 100)}%`

  return (
    <div className="space-y-7">
      {failed > 0 && <div role="alert" className="border border-danger/25 bg-danger-light px-4 py-3 text-xs text-danger">审计概览有 {failed} 组数据加载失败；其他已加载内容仍可查看，请点击页面右上角“刷新数据”重试。</div>}
      <MetricStrip items={[
        { label: '工具调用', value: stats?.total ?? '—' },
        { label: '已阻断', value: stats?.denied ?? '—', tone: 'danger' },
        { label: '会话', value: stats?.sessions ?? '—' },
        { label: '拦截率', value: stats ? `${(stats.interceptionRate * 100).toFixed(1)}%` : '—' },
      ]} />

      <div className="grid gap-7 xl:grid-cols-2">
        <OverviewSection title="审计链完整性" meta={integrity ? `已验证 ${integrity.verified} / ${integrity.total}` : '正在校验'}>
          <div className={`flex items-start gap-3 border px-4 py-4 ${integrity?.ok ? integrity.externalAnchored ? 'border-success/25 bg-success-light' : 'border-warning/25 bg-warning-light' : 'border-danger/25 bg-danger-light'}`}>
            <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${integrity?.ok ? integrity.externalAnchored ? 'bg-success' : 'bg-warning' : 'bg-danger'}`} />
            <div>
              <div className={`text-sm font-semibold ${integrity?.ok ? integrity.externalAnchored ? 'text-success' : 'text-signal-amber' : 'text-danger'}`}>
                {integrity?.ok ? integrity.externalAnchored ? '审计链与外部锚点校验通过' : '链内校验通过，未配置外部锚点' : integrity ? '检测到完整性异常' : '正在校验'}
              </div>
              {integrity?.ok && !integrity.externalAnchored && <div className="mt-1 text-xs leading-5 text-signal-amber">当前可发现链内篡改，但不能独立证明整段会话或整库未被删除。</div>}
              {integrity?.reason && <div className="mt-1 text-xs leading-5 text-danger">{integrity.reason}</div>}
            </div>
          </div>
        </OverviewSection>

        <OverviewSection title="规则命中" meta={`${unusedRules} 条规则尚未命中`}>
          <div className="space-y-3">
            {hits.slice(0, 6).map((hit) => <div key={hit.rule_id} className="grid grid-cols-[130px_1fr_34px] items-center gap-3"><span className="truncate font-mono text-[11px] text-text-secondary">{hit.rule_id}</span><span className="h-1.5 bg-surface-2"><span className="block h-full bg-primary" style={{ width: `${(hit.count / maxHit) * 100}%` }} /></span><span className="text-right font-mono text-[11px] text-text">{hit.count}</span></div>)}
            {!hits.length && <div className="py-5 text-center text-xs text-text-muted">暂无规则命中</div>}
          </div>
        </OverviewSection>

        <OverviewSection title="24 小时裁决趋势" meta="规则 / Watcher">
          {timeseries.length ? <><div className="flex h-28 items-end gap-1 border-b border-border">{timeseries.map((bucket) => <div key={bucket.bucket} title={`${bucket.bucket} · ${bucket.total} 次`} className="flex h-full flex-1 flex-col justify-end"><span className="block bg-primary" style={{ height: `${(bucket.by_rules / maxBucket) * 100}%` }} /><span className="block bg-border-strong" style={{ height: `${(bucket.by_watcher / maxBucket) * 100}%` }} /></div>)}</div><div className="mt-2 flex gap-4 text-[10px] text-text-muted"><span><i className="mr-1.5 inline-block h-2 w-2 bg-primary" />规则</span><span><i className="mr-1.5 inline-block h-2 w-2 bg-border-strong" />Watcher</span></div></> : <div className="py-8 text-center text-xs text-text-muted">暂无趋势数据</div>}
        </OverviewSection>

        <OverviewSection title="监管效果" meta={evaluation?.labeled ? evaluation.labeled.corpus_version : '线上观测'}>
          <div className="grid grid-cols-2 divide-x divide-border border-y border-border sm:grid-cols-4">
            {[
              ['跨步外泄命中率', percentage(evaluation?.labeled?.recall)],
              ['良性误报率', percentage(evaluation?.labeled?.fpr)],
              ['门抢先率', percentage(evaluation?.online.gate_preempt_rate)],
              ['映射成功率', percentage(evaluation?.online.session_map_success_rate)],
            ].map(([label, value]) => <div key={label} className="px-3 py-4"><div className="font-mono text-lg font-semibold text-text">{value}</div><div className="mt-1 text-[10px] leading-4 text-text-muted">{label}</div></div>)}
          </div>
        </OverviewSection>
      </div>

      <OverviewSection title="近期阻断" meta={`${blocks.length} 条`}>
        <div className="divide-y divide-border border-y border-border">
          {blocks.slice(0, 12).map((block) => <div key={block.id} className="grid gap-2 py-3 md:grid-cols-[minmax(160px,1fr)_120px_130px_150px] md:items-center"><div className="min-w-0"><div className="truncate font-mono text-xs font-semibold text-text">{block.tool_name}</div><div className="mt-1 truncate text-[10px] text-text-muted">{block.final_reason || '未记录原因'}</div></div><span className="text-xs text-text-secondary">{block.host_name || '未知主机'}</span><span className="text-[11px] text-text-secondary">{sourceLabel(block.decided_by)}</span><span className="text-[11px] text-text-muted">{dateTime(block.ts)}</span></div>)}
          {!blocks.length && <div className="py-8 text-center text-xs text-text-muted">暂无阻断记录</div>}
        </div>
      </OverviewSection>

      <OverviewSection title="间接注入告警" meta={`${alerts.length} 条`}>
        <div className="divide-y divide-border border-y border-border">
          {alerts.slice(0, 8).map((alert) => <div key={alert.id} className="grid gap-2 py-3 md:grid-cols-[120px_1fr_150px]"><span className="text-xs font-medium text-text">{alert.host_name || alert.session_id?.slice(0, 10) || '未知来源'}</span><span className="text-xs leading-5 text-text-secondary">{alert.detail || '未记录详情'}</span><span className="text-[11px] text-text-muted">{dateTime(alert.ts)}</span></div>)}
          {!alerts.length && <div className="py-8 text-center text-xs text-text-muted">没有间接注入告警</div>}
        </div>
      </OverviewSection>
    </div>
  )
}

export default function Audit() {
  const queryClient = useQueryClient()
  const [view, setView] = useState<View>('sessions')
  const { sessionId } = useParams()
  const navigate = useNavigate()
  const active = view === 'sessions' ? sessionId || null : null

  const chooseSession = (id: string) => {
    navigate(active === id ? '/sessions' : `/sessions/${encodeURIComponent(id)}`)
  }

  const changeView = (next: View) => {
    setView(next)
    if (next === 'overview' && sessionId) navigate('/sessions')
  }

  return (
    <div className="flex min-h-full bg-card" data-testid="page-audit">
      <div className="min-w-0 flex-1 p-5 md:p-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <PageHeader title="会话审计">查找历史会话，还原每次工具调用的完整裁决。</PageHeader>
          <div className="flex shrink-0 items-center gap-2 pb-1.5">
            <button type="button" onClick={() => void queryClient.invalidateQueries()} className="rounded-md border border-border bg-card px-3 py-1.5 text-xs text-primary transition-colors hover:border-primary">刷新数据</button>
            <a href={auditExportUrl('json', '24h')} download className="rounded-md border border-border bg-card px-3 py-1.5 text-xs text-text-secondary transition-colors hover:border-accent hover:text-accent">导出 JSON</a>
            <a href={auditExportUrl('html', '24h')} download className="rounded-md border border-border bg-card px-3 py-1.5 text-xs text-text-secondary transition-colors hover:border-accent hover:text-accent">导出 HTML 报告</a>
          </div>
        </div>

        <div className="mb-6 flex items-center gap-1 border-b border-border">
          {([
            ['sessions', '会话记录'],
            ['overview', '审计概览'],
          ] as Array<[View, string]>).map(([id, label]) => (
            <button key={id} type="button" onClick={() => changeView(id)} className={`relative px-4 py-2.5 text-xs font-semibold transition-colors ${view === id ? 'text-primary' : 'text-text-secondary hover:text-text'}`}>
              {label}
              {view === id && <span className="absolute inset-x-3 bottom-[-1px] h-0.5 bg-primary" />}
            </button>
          ))}
        </div>

        {view === 'sessions' ? <SessionsView active={active} onChoose={chooseSession} /> : <OverviewView />}
      </div>

      <AnimatePresence mode="wait">
        {active && <SessionInspector key={active} sessionId={active} onClose={() => navigate('/sessions')} />}
      </AnimatePresence>
    </div>
  )
}
