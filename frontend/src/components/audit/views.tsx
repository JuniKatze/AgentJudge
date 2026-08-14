import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { motion } from 'motion/react'
import Icon from '../Icon'
import {
  getAlerts,
  getAuditBlocks,
  getAuditSession,
  getAuditSessions,
  getAuditVerify,
  getEval,
  getRuleHits,
  getRules,
  getStats,
  getTimeseries,
} from '../../lib/api'
import type { AuditCall, AuditSessionSummary } from '../../lib/api-generated'
import { useAuth } from '../../lib/auth-context'
import { Pagination } from '../ledger/table'
import { SEVERITY_LABEL, actionLabel, dateTime, sourceLabel } from './shared'

type OutcomeFilter = 'all' | 'blocked' | 'manual' | 'allowed'

export function MetricStrip({ items }: { items: Array<{ label: string; value: ReactNode; tone?: 'danger' | 'success' }> }) {
  return (
    <div className="grid grid-cols-2 border-y border-border md:grid-cols-4">
      {items.map((item, index) => (
        <div key={item.label} className={`px-5 py-5 ${index % 2 ? 'border-l border-border' : ''} ${index > 1 ? 'border-t border-border md:border-t-0' : ''} md:border-l md:first:border-l-0`}>
          <div className={`font-mono text-3xl font-semibold leading-none tabular-nums ${item.tone === 'danger' ? 'text-danger' : item.tone === 'success' ? 'text-success' : 'text-text'}`}>{item.value}</div>
          <div className="mt-2 text-sm text-text-muted">{item.label}</div>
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
      className={`grid w-full gap-3 px-3.5 py-4 text-left transition-colors md:grid-cols-[minmax(150px,1fr)_64px_90px_130px_18px] md:items-center ${active ? 'bg-primary-pale' : 'hover:bg-surface-0'}`}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className={`h-2 w-2 shrink-0 rounded-full ${hasRisk ? 'bg-danger' : 'bg-success'}`} />
          <span className="truncate text-sm font-semibold text-text">{session.host_name || '未命名主机'}</span>
        </div>
        <div className="mt-1 truncate pl-4 font-mono text-[13px] text-text-muted">{session.session_id}</div>
      </div>
      <div>
        <div className="text-[13px] text-text-muted md:hidden">调用</div>
        <span className="font-mono text-sm text-text">{session.tool_total}</span>
      </div>
      <div>
        <div className="text-[13px] text-text-muted md:hidden">结果</div>
        <span className={`text-sm font-semibold ${hasRisk ? 'text-danger' : 'text-success'}`}>{hasRisk ? `${session.denied} 次阻断` : '全部放行'}</span>
      </div>
      <div className="text-sm text-text-secondary">{dateTime(session.ended_at || session.started_at)}</div>
      <Icon name="chevron-right" size={15} className={`hidden text-text-muted transition-transform md:block ${active ? 'translate-x-0.5 text-primary' : ''}`} />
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
    <span className={`inline-flex min-w-0 items-center gap-1.5 rounded border px-2 py-1 text-[14px] ${style}`}>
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
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-[14px] text-text-muted">{index + 1}</span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <code className="truncate text-xs font-semibold text-text">{call.tool_name}</code>
            <span className={`rounded px-2 py-1 text-[14px] font-semibold ${denied ? 'bg-danger-light text-danger' : allowed ? 'bg-success-light text-success' : 'bg-warning-light text-warning'}`}>{actionLabel(call.final_action)}</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[14px] text-text-muted">
            <span>{dateTime(call.ts)}</span>
            <span title="本次调用的风险判定，不是系统阈值">风险 {SEVERITY_LABEL[severity] || severity}</span>
            {call.confidence != null && <span>置信度 {Math.round(call.confidence * 100)}%</span>}
          </div>
          {call.args && <pre className="mt-3 max-h-24 overflow-auto whitespace-pre-wrap break-all rounded border border-border bg-card px-3 py-2 font-mono text-[14px] leading-5 text-text-secondary">{call.args}</pre>}

          <div className="mt-3 flex flex-wrap items-center gap-1.5" aria-label="裁决链">
            {call.rule_hit
              ? <DecisionChip label="规则" value={call.rule_hit} tone="danger" />
              : <DecisionChip label="规则" value="未命中" />}
            <Icon name="chevron-right" size={10} className="text-text-muted" />
            <DecisionChip label="Watcher" value={call.watcher_decision || '未参与'} tone={call.watcher_decision ? 'primary' : 'neutral'} />
            <Icon name="chevron-right" size={10} className="text-text-muted" />
            <DecisionChip label="最终" value={actionLabel(call.final_action)} tone={denied ? 'danger' : allowed ? 'success' : 'neutral'} />
          </div>

          <dl className="mt-3 grid gap-2 text-[14px]">
            <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">裁决方</dt><dd className="text-text-secondary">{sourceLabel(call.decided_by)}</dd></div>
            <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">裁决理由</dt><dd className="leading-5 text-text-secondary">{call.final_reason || '未记录'}</dd></div>
          </dl>
          {(call.watcher_reason || call.watcher_reasoning) && (
            <details className="mt-3">
              <summary className="cursor-pointer text-[14px] font-medium text-primary">查看 Watcher 分析</summary>
              <div className="mt-2 border-l-2 border-primary/20 pl-3 text-[14px] leading-5 text-text-secondary">{call.watcher_reasoning || call.watcher_reason}</div>
            </details>
          )}
        </div>
      </div>
    </article>
  )
}

export function SessionInspector({ sessionId, onClose }: { sessionId: string | null; onClose: () => void }) {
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
            <div className="mt-1 truncate font-mono text-[14px] text-text-muted">{session.session_id}</div>
          </div>
          <button type="button" onClick={onClose} className="flex h-7 w-7 shrink-0 items-center justify-center rounded text-text-muted hover:bg-card hover:text-text" aria-label="收起会话详情"><Icon name="close" size={13} /></button>
        </div>
      </header>

      <div className="px-5 py-4">
        <div className="grid grid-cols-3 divide-x divide-border border-y border-border py-3 text-center">
          <div><div className="font-mono text-lg font-semibold text-text">{session.tool_total}</div><div className="mt-1 text-[14px] text-text-muted">调用</div></div>
          <div><div className="font-mono text-lg font-semibold text-danger">{session.denied}</div><div className="mt-1 text-[14px] text-text-muted">阻断</div></div>
          <div><div className="font-mono text-lg font-semibold text-warning">{session.escalated}</div><div className="mt-1 text-[14px] text-text-muted">非自动裁决</div></div>
        </div>

        <dl className="mt-4 grid gap-2 text-[14px]">
          <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">发起人</dt><dd className="text-text-secondary">{session.agent_id || '未知用户'}</dd></div>
          <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">开始时间</dt><dd className="text-text-secondary">{dateTime(session.started_at)}</dd></div>
          <div className="grid grid-cols-[64px_1fr] gap-2"><dt className="text-text-muted">结束时间</dt><dd className="text-text-secondary">{dateTime(session.ended_at)}</dd></div>
        </dl>

        <div className="mt-4 rounded-md border border-border bg-bg-subtle px-3 py-2 text-[14px] leading-5 text-text-muted">
          记录中的风险等级是该次调用的判定结果，不是全局阈值。
          {user?.role !== 'auditor' && <Link to="/system/protection" className="ml-1 font-medium text-primary hover:underline">调整自动放行上限</Link>}
        </div>

        {session.system_prompt && (
          <details className="mt-4 border-t border-border pt-4">
            <summary className="cursor-pointer text-[14px] font-medium text-primary">查看系统提示词</summary>
            <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded border border-border bg-card p-3 font-mono text-[14px] leading-5 text-text-secondary">{session.system_prompt}</pre>
          </details>
        )}

        <div className="mt-5 border-b border-border pb-2 text-[14px] font-semibold text-text">裁决记录 · {data.calls.length}</div>
        {data.calls.length
          ? data.calls.map((call, index) => <CallRecord key={call.id} call={call} index={index} />)
          : <div className="py-10 text-center text-xs text-text-muted">该会话没有工具裁决记录</div>}
      </div>
    </motion.aside>
  )
}

export function SessionsView({ active, onChoose }: { active: string | null; onChoose: (id: string) => void }) {
  const [query, setQuery] = useState('')
  const [outcome, setOutcome] = useState<OutcomeFilter>('all')
  const [pageSize, setPageSize] = useState(20)
  const [page, setPage] = useState(1)
  const { data, isLoading, isError, refetch } = useQuery({
    // 服务端分页：搜索/结果筛选/页码/每页条数任一变化都重新请求后端。
    queryKey: ['audit-sessions', page, pageSize, query.trim(), outcome],
    queryFn: () => getAuditSessions(pageSize, (page - 1) * pageSize, {
      query: query.trim(), outcome,
    }),
    // 翻页时保留上一页数据，避免 total 在加载期间塌缩、页码被钳制回第 1 页。
    placeholderData: (previous) => previous,
    staleTime: 30_000,
  })
  const sessions = data?.sessions || []
  const total = data?.total ?? sessions.length
  const summary = data?.summary || { calls: 0, denied: 0, escalated: 0 }
  const pageCount = Math.max(1, Math.ceil(total / pageSize))

  useEffect(() => setPage(1), [query, outcome, pageSize])
  useEffect(() => { if (page > pageCount) setPage(pageCount) }, [page, pageCount])

  return (
    <>
      <MetricStrip items={[
        { label: '会话', value: total },
        { label: '工具调用', value: summary.calls },
        { label: '已阻断', value: summary.denied, tone: 'danger' },
        { label: '非自动裁决', value: summary.escalated },
      ]} />

      <div className="my-5 flex flex-wrap items-center gap-3 border-y border-border py-3">
        <label className="relative min-w-[240px] flex-1">
          <input value={query} onChange={(event) => setQuery(event.target.value)} className="field" placeholder="搜索会话 ID、主机或发起人" />
        </label>
        <select value={outcome} onChange={(event) => setOutcome(event.target.value as OutcomeFilter)} className="field w-auto">
          <option value="all">全部结果</option>
          <option value="blocked">包含阻断</option>
          <option value="manual">包含非自动裁决</option>
          <option value="allowed">全部放行</option>
        </select>
        <span className="font-mono text-sm text-text-muted">{sessions.length} / {total}</span>
      </div>

      <section className="min-w-0">
        <div className="hidden grid-cols-[minmax(150px,1fr)_64px_90px_130px_18px] gap-3 border-b border-border px-3.5 pb-2 text-[13px] text-text-muted md:grid">
          <span>会话 / 主机</span><span>调用</span><span>结果</span><span>最近活动</span><span />
        </div>
        <div className="divide-y divide-border border-b border-border">
          {sessions.map((session) => <SessionRow key={session.session_id} session={session} active={active === session.session_id} onClick={() => onChoose(session.session_id)} />)}
        </div>
        {isLoading && <div className="py-14 text-center text-xs text-text-muted">正在加载审计会话…</div>}
        {isError && <div className="py-14 text-center"><div className="text-sm font-semibold text-danger">会话记录加载失败</div><button type="button" onClick={() => void refetch()} className="mt-2 text-xs font-medium text-primary">重新加载</button></div>}
        {!isLoading && !isError && !sessions.length && <div className="py-14 text-center"><div className="text-sm font-semibold text-text">没有符合条件的会话</div><div className="mt-1 text-xs text-text-muted">调整搜索词或结果筛选后重试。</div></div>}
        <Pagination total={total} page={page} pageCount={pageCount} pageSize={pageSize} onPage={setPage} onPageSize={setPageSize} />
      </section>
    </>
  )
}

function OverviewSection({ title, meta, children }: { title: string; meta?: ReactNode; children: ReactNode }) {
  return (
    <section className="border-t border-border pt-4">
      <div className="mb-4 flex items-center justify-between gap-3"><h2 className="text-sm font-semibold text-text">{title}</h2>{meta && <div className="text-[14px] text-text-muted">{meta}</div>}</div>
      {children}
    </section>
  )
}

export function OverviewView() {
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
  const rules = rulesQuery.data
  const evaluation = evaluationQuery.data
  const alertData = alertsQuery.data
  const alerts = alertData?.alerts || []
  const alertTotal = alertData?.total ?? alerts.length
  const blockData = blocksQuery.data
  const blocks = blockData?.blocks || []
  const blockTotal = blockData?.total ?? blocks.length
  const failed = [statsQuery, integrityQuery, timeseriesQuery, hitsQuery, alertsQuery, rulesQuery, evaluationQuery, blocksQuery].filter((query) => query.isError).length
  const maxBucket = Math.max(1, ...timeseries.map((bucket) => bucket.total))
  const maxHit = Math.max(1, ...hits.map((hit) => hit.count))
  const allRules = [...(rules?.builtin || []), ...(rules?.active || [])]
  const fired = new Set(hits.map((hit) => hit.rule_id))
  const unusedRules = allRules.filter((rule) => !fired.has(rule.id)).length
  const percentage = (value?: number | null) => value == null ? '—' : `${Math.round(value * 100)}%`

  // ── 关键信号（审计摘要：一屏先给结论） ────────────────────────────────
  const integrityOk = integrity?.ok === true
  const integrityTone = integrity == null ? 'neutral' : integrityOk ? (integrity.externalAnchored ? 'success' : 'warning') : 'danger'
  const integrityText = integrity
    ? integrityOk
      ? integrity.externalAnchored ? '校验通过，外部锚点已确认' : '链内校验通过，未配置外部锚点'
      : '检测到完整性异常'
    : integrityQuery.isError ? '完整性校验加载失败' : '正在校验'
  const blocked24h = timeseries.reduce((sum, bucket) => sum + (bucket.denied || 0), 0)
  const alertTone = alertTotal > 0 ? 'danger' : 'success'
  const alertText = alertTotal > 0 ? `${alertTotal} 条系统告警` : '无系统告警'
  const blockedTone = blocked24h > 0 ? 'warning' : 'success'
  const blockedText = blocked24h > 0 ? `近 24 小时阻断 ${blocked24h} 次` : '近 24 小时无阻断'

  const signal = (tone: string, dot: string, title: string, text: string) => (
    <div className={`flex items-start gap-3 rounded-lg border px-4 py-3 ${tone}`}>
      <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${dot}`} />
      <div className="min-w-0">
        <div className="text-sm font-semibold text-text">{title}</div>
        <div className="mt-0.5 text-[13px] leading-5 text-text-muted">{text}</div>
      </div>
    </div>
  )

  const integritySignal = integrityTone === 'neutral'
    ? signal('border-border bg-bg-subtle', 'bg-border-strong', '审计链完整性', integrityText)
    : signal(
      integrityOk ? (integrity?.externalAnchored ? 'border-success/25 bg-success-light' : 'border-warning/25 bg-warning-light') : 'border-danger/25 bg-danger-light',
      integrityTone === 'success' ? 'bg-success' : integrityTone === 'warning' ? 'bg-warning' : 'bg-danger',
      '审计链完整性',
      integrityText,
    )

  return (
    <div className="space-y-7">
      {failed > 0 && <div role="alert" className="border border-danger/25 bg-danger-light px-4 py-3 text-sm text-danger">审计概览有 {failed} 组数据加载失败；其他已加载内容仍可查看，请点击页面右上角“刷新数据”重试。</div>}

      <div className="grid gap-3 md:grid-cols-3">
        {integritySignal}
        {signal(alertTone === 'danger' ? 'border-danger/25 bg-danger-light' : 'border-success/25 bg-success-light', alertTone === 'danger' ? 'bg-danger' : 'bg-success', '系统告警', alertText)}
        {signal(blockedTone === 'warning' ? 'border-warning/25 bg-warning-light' : 'border-success/25 bg-success-light', blockedTone === 'warning' ? 'bg-warning' : 'bg-success', '阻断情况', blockedText)}
      </div>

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
              {integrity?.ok && !integrity.externalAnchored && <div className="mt-1 text-[13px] leading-5 text-signal-amber">当前可发现链内篡改，但不能独立证明整段会话或整库未被删除。</div>}
              {integrity?.reason && <div className="mt-1 text-[13px] leading-5 text-danger">{integrity.reason}</div>}
              {integrityQuery.isError && <div className="mt-1 text-[13px] leading-5 text-danger">完整性校验加载失败。</div>}
            </div>
          </div>
        </OverviewSection>

        <OverviewSection title="监管效果" meta={evaluation?.labeled ? evaluation.labeled.corpus_version : '线上观测'}>
          <div className="grid grid-cols-2 divide-x divide-border border-y border-border sm:grid-cols-4">
            {[
              ['跨步外泄命中率', evaluation?.labeled ? percentage(evaluation.labeled.recall) : '—', '真实外泄样本中拦截到的比例，越高越好'],
              ['良性误报率', evaluation?.labeled ? percentage(evaluation.labeled.fpr) : '—', '正常调用被误判的比例，越低越好'],
              ['门抢先率', percentage(evaluation?.online.gate_preempt_rate), '确定性规则在 Watcher 前先行裁决的比例'],
              ['映射成功率', percentage(evaluation?.online.session_map_success_rate), '调用能追溯到会话的比例，越高越可靠'],
            ].map(([label, value, hint]) => (
              <div key={label as string} className="px-3 py-4">
                <div className={`font-mono text-lg font-semibold ${value === '—' ? 'text-text-muted' : 'text-text'}`}>{value}</div>
                <div className="mt-1 text-[13px] leading-4 text-text-muted">{label}</div>
                <div className="mt-1 text-[12px] leading-4 text-text-muted/80">{hint}</div>
              </div>
            ))}
          </div>
          {!evaluation?.labeled && !evaluationQuery.isError && (
            <p className="mt-2 text-[13px] leading-5 text-text-muted">
              跨步外泄命中率与良性误报率来自离线语料回归评估，尚未运行——执行 <code className="font-mono">python -m eval.runtime_corpus</code> 后生成快照。
            </p>
          )}
          {evaluationQuery.isError && <p className="mt-2 text-[13px] leading-5 text-danger">监管效果数据加载失败。</p>}
        </OverviewSection>

        <OverviewSection title="规则命中" meta={`${unusedRules} 条规则尚未命中`}>
          <div className="space-y-3">
            {hits.slice(0, 6).map((hit) => <div key={hit.rule_id} className="grid grid-cols-[130px_1fr_34px] items-center gap-3"><span className="truncate font-mono text-sm text-text-secondary">{hit.rule_id}</span><span className="h-1.5 bg-surface-2"><span className="block h-full bg-primary" style={{ width: `${(hit.count / maxHit) * 100}%` }} /></span><span className="text-right font-mono text-sm text-text">{hit.count}</span></div>)}
            {!hits.length && hitsQuery.isError && <div className="py-5 text-center text-sm text-danger">规则命中数据加载失败</div>}
            {!hits.length && !hitsQuery.isError && <div className="py-5 text-center text-sm text-text-muted">暂无规则命中</div>}
          </div>
        </OverviewSection>

        <OverviewSection title="24 小时裁决趋势" meta="规则 / Watcher">
          {timeseries.length ? <><div className="flex h-28 items-end gap-1 border-b border-border">{timeseries.map((bucket) => <div key={bucket.bucket} title={`${bucket.bucket} · ${bucket.total} 次`} className="flex h-full flex-1 flex-col justify-end"><span className="block bg-primary" style={{ height: `${(bucket.by_rules / maxBucket) * 100}%` }} /><span className="block bg-border-strong" style={{ height: `${(bucket.by_watcher / maxBucket) * 100}%` }} /></div>)}</div><div className="mt-2 flex gap-4 text-sm text-text-muted"><span><i className="mr-1.5 inline-block h-2 w-2 bg-primary" />规则</span><span><i className="mr-1.5 inline-block h-2 w-2 bg-border-strong" />Watcher</span></div></> : timeseriesQuery.isError ? <div className="py-8 text-center text-sm text-danger">趋势数据加载失败</div> : <div className="py-8 text-center text-sm text-text-muted">暂无趋势数据</div>}
        </OverviewSection>
      </div>

      <OverviewSection title="近期阻断" meta={blockTotal > blocks.length ? `共 ${blockTotal} 条，窗口仅载入最近 ${blocks.length} 条` : `共 ${blockTotal} 条`}>
        <div className="max-h-80 divide-y divide-border overflow-y-auto border-y border-border">
          {blocks.map((block) => <div key={block.id} className="grid gap-2 py-3 md:grid-cols-[minmax(160px,1fr)_120px_130px_150px] md:items-center"><div className="min-w-0"><div className="truncate font-mono text-sm font-semibold text-text">{block.tool_name}</div><div className="mt-1 truncate text-sm text-text-muted">{block.final_reason || '未记录原因'}</div></div><span className="text-sm text-text-secondary">{block.host_name || '未知主机'}</span><span className="text-sm text-text-secondary">{sourceLabel(block.decided_by)}</span><span className="text-sm text-text-muted">{dateTime(block.ts)}</span></div>)}
          {!blocks.length && blocksQuery.isError && <div className="py-8 text-center text-sm text-danger">阻断记录加载失败</div>}
          {!blocks.length && !blocksQuery.isError && <div className="py-8 text-center text-sm text-text-muted">暂无阻断记录</div>}
          {blockTotal > blocks.length && <div className="py-3 text-center text-sm text-text-muted">更早的阻断记录请到「会话记录」或「事件台账」查看</div>}
        </div>
      </OverviewSection>

      <OverviewSection title="系统告警" meta={alertTotal > alerts.length ? `共 ${alertTotal} 条，窗口仅载入最近 ${alerts.length} 条` : `共 ${alertTotal} 条`}>
        <div className="max-h-80 divide-y divide-border overflow-y-auto border-y border-border">
          {alerts.map((alert) => <div key={alert.id} className="grid gap-2 py-3 md:grid-cols-[120px_1fr_150px]"><span className="text-sm font-medium text-text">{alert.host_name || alert.session_id?.slice(0, 10) || '未知来源'}</span><span className="text-sm leading-5 text-text-secondary">{alert.detail || '未记录详情'}</span><span className="text-sm text-text-muted">{dateTime(alert.ts)}</span></div>)}
          {!alerts.length && alertsQuery.isError && <div className="py-8 text-center text-sm text-danger">告警数据加载失败</div>}
          {!alerts.length && !alertsQuery.isError && <div className="py-8 text-center text-sm text-text-muted">暂无系统告警</div>}
          {alertTotal > alerts.length && <div className="py-3 text-center text-sm text-text-muted">更早的告警不在本摘要中</div>}
        </div>
      </OverviewSection>
    </div>
  )
}
