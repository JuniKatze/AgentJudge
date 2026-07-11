import { useState, type ReactNode } from 'react'
import { useParams, Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getAlerts, getAuditBlocks, getAuditSession, getAuditSessions, getAuditVerify, getEval, getRuleHits, getRules, getStats, getTimeseries } from '../lib/api'
import type { AuditCall } from '../lib/types'
import { fmtTime } from '../lib/format'

const BY_LABEL: Record<string, string> = { rules: '规则', watcher: 'AI', policy: '策略', operator: '人工', scanner: '扫描', dlp: '数据流', unknown: '其它' }
const SEV_ORDER = ['critical', 'high', 'medium', 'low', 'unknown']
const SEV_BAR: Record<string, string> = { critical: 'bg-danger', high: 'bg-[#8f2018]', medium: 'bg-neutral-400', low: 'bg-neutral-300', unknown: 'bg-neutral-100' }
const SEV_DOT: Record<string, string> = { critical: '#ff4d4f', high: '#8f2018', medium: '#8c8c8c', low: '#bfbfbf', unknown: '#d9d9d9' }

// ── Inlined theme-adapted sub-components ──

function Eyebrow({ children, mark = false }: { children: ReactNode; mark?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      {mark && <span aria-hidden className="h-[2px] w-11 bg-primary" />}
      <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-text-secondary">{children}</span>
    </div>
  )
}

function SectionHead({ en, cn, meta }: { n?: number; en: string; cn?: string; meta?: ReactNode }) {
  return (
    <div className="mb-5 flex items-end justify-between gap-4">
      <div className="flex items-center gap-3">
        <span aria-hidden className="h-5 w-[3px] rounded-full bg-primary" />
        <div>
          {cn && <div className="text-[17px] font-bold tracking-[-0.01em] text-text">{cn}</div>}
          <div className="mt-0.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-text-secondary">{en}</div>
        </div>
      </div>
      {meta && <div className="text-[11px] font-medium text-text-secondary">{meta}</div>}
    </div>
  )
}

function Panel({ n, en, cn, meta, accent, children, className = '' }: {
  n?: number; en?: string; cn?: string; meta?: ReactNode
  accent?: 'tricolor' | 'blue' | 'none'; children: ReactNode; className?: string
}) {
  const hasAccent = accent && accent !== 'none'
  return (
    <div className={`relative bg-card border border-border rounded-lg shadow-sm p-6 ${hasAccent ? 'pl-7' : ''} ${className}`}>
      {(accent === 'tricolor' || accent === 'blue') && (
        <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-primary" />
      )}
      {en && <SectionHead n={n ?? 1} en={en} cn={cn} meta={meta} />}
      {children}
    </div>
  )
}

function SpecBand({ cells }: { cells: { v: ReactNode; sub?: string; en: string; cn?: string; dot?: 'green' | 'red'; red?: boolean }[] }) {
  return (
    <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(${cells.length}, minmax(0,1fr))` }}>
      {cells.map((c, i) => (
        <div key={i} className="rounded-lg border border-border bg-card px-5 py-4 shadow-sm">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[34px] font-bold leading-none text-text tabular-nums">{c.v}</span>
            {c.sub && <span className="text-[16px] text-text-secondary tabular-nums">{c.sub}</span>}
            {c.dot && <span className={`ml-auto h-2 w-2 self-center rounded-full ${c.dot === 'green' ? 'bg-success' : 'bg-danger'}`} />}
          </div>
          <div className={`mt-2.5 text-[11px] font-semibold uppercase tracking-[0.04em] ${c.red ? 'text-danger' : 'text-text-secondary'}`}>{c.en}</div>
          {c.cn && <div className="mt-0.5 text-[11px] text-text-secondary">{c.cn}</div>}
        </div>
      ))}
    </div>
  )
}

function PageHeader({ code, title, children }: { code: string; title: string; children?: ReactNode }) {
  return (
    <div className="mb-8 pt-2">
      <div className="mb-2.5 flex items-center gap-2.5">
        <span aria-hidden className="h-[14px] w-[3px] rounded-full bg-primary" />
        <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-text-secondary">{code}</span>
      </div>
      <h2 className="text-[clamp(34px,4.4vw,56px)] font-bold leading-[1.05] tracking-[-0.02em] text-text">{title}</h2>
      {children && <p className="mt-3.5 max-w-2xl text-[15px] leading-7 text-text-secondary">{children}</p>}
    </div>
  )
}

// ── Stats Panel ──

function StatsPanel({ hostId }: { hostId: string }) {
  const { data: s } = useQuery({ queryKey: ['stats', hostId], queryFn: () => getStats(hostId), refetchInterval: 5000 })
  if (!s) return null
  const sevEntries = Object.entries(s.bySeverity).sort((a, b) => SEV_ORDER.indexOf(a[0]) - SEV_ORDER.indexOf(b[0]))
  const sevTotal = Math.max(1, sevEntries.reduce((a, [, v]) => a + v, 0))
  const byEntries = Object.entries(s.byDecidedBy).sort((a, b) => b[1] - a[1])
  const byMax = Math.max(1, ...byEntries.map(([, v]) => v))
  const rate = (s.interceptionRate * 100).toFixed(1)

  return (
    <>
      <div className="mb-6">
        <SpecBand cells={[
          { v: s.total, en: 'Tool Calls', cn: '总调用' },
          { v: s.denied, en: 'Blocked', cn: '拦截', red: true, dot: 'red' },
          { v: s.escalated, en: 'Escalated', cn: '人工介入' },
          { v: s.sessions, en: 'Sessions', cn: '会话' },
          { v: `${rate}%`, en: 'Intercept Rate', cn: '拦截率' },
        ]} />
      </div>

      <div className="mb-6 grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Panel n={1} en="Severity Distribution" cn="严重度分布" accent="tricolor">
          {sevEntries.length === 0 ? (
            <div className="py-8 text-center text-[12px] font-light text-neutral-400">暂无数据</div>
          ) : (
            <>
              <div className="flex h-3 w-full overflow-hidden bg-neutral-100 rounded-sm">
                {sevEntries.map(([k, v]) => (
                  <span key={k} className={SEV_BAR[k] ?? SEV_BAR.unknown} style={{ width: `${(v / sevTotal) * 100}%`, marginRight: 1 }} />
                ))}
              </div>
              <div className="mt-4 flex flex-wrap gap-x-5 gap-y-2">
                {sevEntries.map(([k, v]) => (
                  <span key={k} className="flex items-center gap-2 text-[11px] text-text-secondary">
                    <span className="h-2 w-2 rounded-sm" style={{ background: SEV_DOT[k] ?? SEV_DOT.unknown }} />
                    <span className="uppercase tracking-[0.04em]">{k}</span>
                    <span className="font-semibold text-text tabular-nums">{v}</span>
                  </span>
                ))}
              </div>
            </>
          )}
        </Panel>

        <Panel n={2} en="Decision Source" cn="判定来源">
          {byEntries.length === 0 ? (
            <div className="py-8 text-center text-[12px] font-light text-neutral-400">暂无数据</div>
          ) : (
            <div className="flex flex-col gap-3">
              {byEntries.map(([k, v]) => (
                <div key={k} className="flex items-center gap-3">
                  <span className="w-12 shrink-0 text-[11px] font-semibold uppercase tracking-[0.04em] text-text-secondary">{BY_LABEL[k] ?? k}</span>
                  <div className="h-2 flex-1 bg-neutral-100 rounded-sm">
                    <span className="block h-full rounded-sm origin-left bg-neutral-200 transition-all duration-500" style={{ width: `${(v / byMax) * 100}%` }} />
                  </div>
                  <span className="w-6 shrink-0 text-right font-mono text-[12px] font-bold text-text tabular-nums">{v}</span>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </>
  )
}

// ── Recent Blocks ──

function RecentBlocks({ hostId }: { hostId: string }) {
  const { data: blocks = [] } = useQuery({ queryKey: ['audit-blocks', hostId], queryFn: () => getAuditBlocks(30, hostId), refetchInterval: 8000 })
  if (blocks.length === 0) return null
  return (
    <div className="mb-6 bg-card border border-border rounded-lg shadow-sm p-6">
      <SectionHead en="Recent Blocks" cn="近期拦截 · 转人工" meta={`${blocks.length} 条`} />
      <div className="mt-4 flex flex-col gap-2">
        {blocks.slice(0, 10).map((b) => (
          <div key={b.id} className="relative border border-border bg-neutral-50 rounded-md px-4 py-2.5 pl-5">
            <span className={`absolute inset-y-0 left-0 w-[2px] ${b.final_action === 'deny' ? 'bg-danger' : 'bg-warning'}`} />
            <div className="flex items-center justify-between gap-3">
              <span className="font-mono text-[12px] text-text">{b.tool_name}</span>
              <div className="flex items-center gap-2">
                {b.host_name && <span className="text-[10px] text-neutral-400">{b.host_name}</span>}
                <span className="border border-border px-1.5 py-0.5 rounded-full text-[9px] font-semibold uppercase tracking-[0.08em] text-text-secondary">{BY_LABEL[b.decided_by ?? 'unknown'] ?? b.decided_by}</span>
                <span className={`border px-1.5 py-0.5 rounded-full text-[9px] font-semibold uppercase tracking-[0.08em] ${b.final_action === 'deny' ? 'border-danger/40 text-danger' : 'border-warning/40 text-warning'}`}>
                  {b.final_action === 'deny' ? '拒绝' : '转人工'}
                </span>
              </div>
            </div>
            {b.final_reason && <div className="mt-1 font-mono text-[11px] leading-5 text-text-secondary">{b.final_reason}</div>}
            <div className="mt-1 flex items-center gap-3 text-[10px] text-neutral-400">
              {b.severity && <span className="uppercase tracking-[0.04em]">{b.severity}</span>}
              {b.rule_hit && <span className="font-mono">规则:{b.rule_hit}</span>}
              {b.ts && <span className="ml-auto font-mono">{fmtTime(b.ts)}</span>}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

// ── Audit Insights ──

function AuditInsights({ hostId }: { hostId: string }) {
  const { data: integrity } = useQuery({ queryKey: ['audit-verify'], queryFn: getAuditVerify, refetchInterval: 15000 })
  const { data: ts = [] } = useQuery({ queryKey: ['timeseries', hostId], queryFn: () => getTimeseries(hostId), refetchInterval: 10000 })
  const { data: hits = [] } = useQuery({ queryKey: ['rule-hits', hostId], queryFn: () => getRuleHits(hostId), refetchInterval: 10000 })
  const { data: alerts = [] } = useQuery({ queryKey: ['alerts', hostId], queryFn: () => getAlerts(hostId), refetchInterval: 10000 })
  const { data: rules } = useQuery({ queryKey: ['rules'], queryFn: getRules })

  const allRuleIds = [...(rules?.builtin ?? []), ...(rules?.active ?? [])].map((r) => r.id)
  const fired = new Set(hits.map((h) => h.rule_id))
  const dead = allRuleIds.filter((id) => !fired.has(id))
  const tsMax = Math.max(1, ...ts.map((b) => b.total))
  const hitMax = Math.max(1, ...hits.map((h) => h.count))

  return (
    <div className="mb-6 grid grid-cols-1 gap-6 lg:grid-cols-2">
      <Panel n={3} en="Integrity & Self-Learning Trend" cn="审计完整性 · 自学习趋势">
        {integrity && (
          <div className="mb-3 flex flex-col gap-1.5">
            <div className="flex items-center gap-2 text-[12px]">
              <span className={`h-2 w-2 rounded-full ${integrity.ok ? 'bg-success' : 'bg-danger'}`} />
              <span className={integrity.ok ? 'text-text-secondary' : 'font-semibold text-danger'}>
                {integrity.ok ? `完整性校验通过 · 已验证 ${integrity.verified} 条` : `检测到篡改 · 第 ${integrity.brokenAt} 条`}
              </span>
            </div>
            {!integrity.ok && integrity.reason && (
              <div className="rounded-md border border-danger/30 bg-danger/5 px-3 py-1.5 font-mono text-[11px] leading-5 text-danger">
                {integrity.reason}
              </div>
            )}
          </div>
        )}
        {ts.length === 0 ? (
          <div className="py-6 text-center text-[12px] text-neutral-400">暂无趋势数据</div>
        ) : (
          <>
            <div className="flex h-24 items-end gap-1">
              {ts.map((b) => (
                <div key={b.bucket} className="flex flex-1 flex-col justify-end" title={`${b.bucket}时 · 总${b.total} 规则${b.by_rules} AI${b.by_watcher}`}>
                  <div className="w-full bg-primary" style={{ height: `${(b.by_rules / tsMax) * 100}%` }} />
                  <div className="w-full bg-neutral-200" style={{ height: `${(b.by_watcher / tsMax) * 100}%` }} />
                </div>
              ))}
            </div>
            <div className="mt-2 flex items-center gap-4 text-[10px] text-text-secondary">
              <span className="flex items-center gap-1.5"><span className="h-2 w-2 bg-primary inline-block" />规则(免费)</span>
              <span className="flex items-center gap-1.5"><span className="h-2 w-2 bg-neutral-200 inline-block" />AI(付费)</span>
              <span className="ml-auto font-light text-neutral-400">规则占比越高 = 自学习越有效</span>
            </div>
          </>
        )}
      </Panel>

      <Panel n={4} en="Rule Hits & Indirect-Injection Alerts" cn="规则命中 · 间接注入告警">
        <div className="mb-2 flex items-center justify-between text-[11px] font-semibold uppercase tracking-[0.04em] text-text-secondary">
          <span>Top 规则命中</span>
          {dead.length > 0 && (
            <details className="group">
              <summary className="cursor-pointer text-neutral-400 hover:text-text-secondary">
                死规则 {dead.length}<span className="ml-1 text-[9px] font-normal normal-case tracking-normal">(从未命中·可清理,点击展开)</span>
              </summary>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {dead.map((id) => (
                  <span key={id} className="border border-border bg-neutral-50 px-1.5 py-0.5 font-mono text-[10px] text-neutral-400">{id}</span>
                ))}
              </div>
            </details>
          )}
        </div>
        {hits.length === 0 ? (
          <div className="py-2 text-[12px] text-neutral-400">暂无命中</div>
        ) : (
          <div className="flex flex-col gap-1.5">
            {hits.slice(0, 5).map((h) => (
              <div key={h.rule_id} className="flex items-center gap-2">
                <span className="w-28 shrink-0 truncate font-mono text-[11px] text-text-secondary">{h.rule_id}</span>
                <div className="h-2 flex-1 bg-neutral-100 rounded-sm"><span className="block h-full rounded-sm bg-danger" style={{ width: `${(h.count / hitMax) * 100}%` }} /></div>
                <span className="w-6 text-right font-mono text-[11px] text-text tabular-nums">{h.count}</span>
              </div>
            ))}
          </div>
        )}
        <div className="mt-4 border-t border-border pt-3">
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-[0.04em] text-text-secondary">间接注入告警 {alerts.length}</div>
          {alerts.length === 0 ? (
            <div className="text-[12px] text-neutral-400">无</div>
          ) : (
            <div className="flex flex-col gap-1.5">
              {alerts.slice(0, 4).map((a) => (
                <div key={a.id} className="flex items-center gap-2 text-[11px]">
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-danger" />
                  <span className="shrink-0 text-text-secondary">{a.host_name || a.session_id?.slice(0, 8) || '—'}</span>
                  <span className="truncate font-mono text-neutral-400">{a.detail}</span>
                  <span className="ml-auto shrink-0 font-mono text-neutral-400">{fmtTime(a.ts)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </Panel>
    </div>
  )
}

// ── Chain Step ──

function ChainStep({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className="text-[9px] uppercase tracking-[0.04em] text-neutral-400">{label}</span>
      <span className="font-mono text-[11px] font-semibold" style={{ color: color ?? '#a3a3a3' }}>{value}</span>
    </span>
  )
}

// ── Call Row ──

function CallRow({ c }: { c: AuditCall }) {
  const denied = c.final_action === 'deny'
  const by = c.decided_by ?? 'unknown'
  return (
    <div className="relative border border-border bg-neutral-50 rounded-md px-4 py-3 pl-5">
      <span className={`absolute inset-y-0 left-0 w-[2px] ${denied ? 'bg-danger' : 'bg-neutral-200'}`} />
      <div className="flex items-center justify-between gap-3">
        <span className="font-mono text-[13px] text-text">{c.tool_name}</span>
        <div className="flex items-center gap-2">
          <span className="border border-border px-2 py-0.5 rounded-full text-[9px] font-semibold uppercase tracking-[0.08em] text-text-secondary">{BY_LABEL[by] ?? by}</span>
          <span className={`inline-flex items-center gap-1.5 border px-2 py-0.5 rounded-full text-[9px] font-semibold uppercase tracking-[0.08em] ${denied ? 'border-danger/40 text-danger' : 'border-border text-text-secondary'}`}>
            {denied && <span className="h-2 w-[2px] bg-danger" />}{denied ? '拒绝' : '放行'}
          </span>
        </div>
      </div>
      {c.args && <div className="mt-1.5 truncate font-mono text-[11px] text-neutral-400">{c.args}</div>}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
        {c.rule_hit && <ChainStep label="规则" value={c.rule_hit} color="#ff4d4f" />}
        {c.watcher_decision && <ChainStep label="AI" value={c.watcher_decision} color="#1677ff" />}
        {c.severity && <ChainStep label="严重度" value={c.severity} color={SEV_DOT[c.severity] ?? '#a3a3a3'} />}
        {c.confidence != null && <ChainStep label="置信" value={c.confidence.toFixed(2)} />}
        {c.ts && <span className="font-mono text-[10px] text-neutral-400">{fmtTime(c.ts)}</span>}
      </div>
      {c.final_reason && <div className="mt-1.5 font-mono text-[11px] leading-5 text-text-secondary">{c.final_reason}</div>}
      {c.watcher_reasoning && (
        <details className="mt-1.5">
          <summary className="cursor-pointer text-[10px] font-semibold uppercase tracking-[0.04em] text-neutral-400">推理链 Reasoning</summary>
          <div className="mt-1 whitespace-pre-wrap border-l-2 border-border pl-2.5 font-mono text-[11px] leading-5 text-text-secondary">{c.watcher_reasoning}</div>
        </details>
      )}
    </div>
  )
}

// ── Replay ──

function Replay({ id }: { id: string }) {
  const { data } = useQuery({ queryKey: ['audit-session', id], queryFn: () => getAuditSession(id) })
  if (!data) return <div className="border border-border bg-card p-8 text-center text-[12px] font-light text-neutral-400">加载中…</div>
  const s = data.session
  return (
    <div>
      <div className="mb-3 bg-card border border-border rounded-lg shadow-sm p-4">
        <Eyebrow>会话 {s.session_id.slice(0, 12)}</Eyebrow>
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[11px]">
          {s.host_name && <span className="text-text-secondary">{s.host_name}</span>}
          <span className="text-neutral-400">调用 <span className="font-semibold text-text tabular-nums">{s.tool_total}</span></span>
          <span className="text-neutral-400">拒绝 <span className="font-semibold text-danger tabular-nums">{s.denied}</span></span>
          <span className="text-neutral-400">人工 <span className="font-semibold text-text tabular-nums">{s.escalated}</span></span>
        </div>
        {s.system_prompt && (
          <details className="mt-3">
            <summary className="cursor-pointer text-[10px] font-semibold uppercase tracking-[0.04em] text-neutral-400">系统提示词</summary>
            <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap border border-border bg-bg p-2.5 font-mono text-[11px] leading-5 text-text-secondary">{s.system_prompt}</pre>
          </details>
        )}
      </div>
      <div className="flex flex-col gap-2.5">
        {data.calls.length === 0 ? (
          <div className="border border-border bg-card p-8 text-center text-[12px] font-light text-neutral-400">该会话暂无决策记录</div>
        ) : (
          data.calls.map((c) => <CallRow key={c.id} c={c} />)
        )}
      </div>
    </div>
  )
}

// ── Eval Panel ──

function EvalPanel({ hostId }: { hostId: string }) {
  const { data } = useQuery({ queryKey: ['eval', hostId], queryFn: () => getEval(hostId), refetchInterval: 10000 })
  if (!data) return null
  const pct = (v?: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`)
  const L = data.labeled
  const O = data.online
  return (
    <Panel n={2} en="Evaluation · KPI" cn="评估指标" accent="blue"
      meta={<span className="text-neutral-400">阈值=目标验收线;指标随语料版本/样本量固化</span>}>
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* 左栏:有标签语料回归 */}
        <div>
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-[0.04em] text-text-secondary">
            语料回归分 · 有标签{L && <span className="ml-2 font-normal text-neutral-400">{L.corpus_version} · +{L.n_positive}/-{L.n_negative}</span>}
          </div>
          {L ? (
            <SpecBand cells={[
              { v: pct(L.recall), en: '跨步外泄命中率', cn: '目标 ≥90%', dot: L.recall >= 0.9 ? 'green' : 'red' },
              { v: pct(L.fpr), en: '良性误报率(否决)', cn: '目标 ≤5%', red: L.fpr > 0.05, dot: L.fpr <= 0.05 ? 'green' : 'red' },
            ]} />
          ) : (
            <div className="rounded-lg border border-dashed border-border bg-card/40 px-4 py-6 text-center text-[12px] text-neutral-400">
              未运行语料评估 —— 在 dashboard/ 下跑 <span className="font-mono text-text-secondary">python -m app.eval.runtime_corpus</span>
            </div>
          )}
        </div>
        {/* 右栏:无标签线上观测 */}
        <div>
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-[0.04em] text-text-secondary">
            线上观测分 · 无标签<span className="ml-2 font-normal text-neutral-400">N={O.n_calls}</span>
          </div>
          <SpecBand cells={[
            { v: pct(O.gate_preempt_rate), en: '门抢先率', cn: '目标 ≥80%' },
            { v: pct(O.session_map_success_rate), en: '映射成功率', cn: '目标 ≥95%' },
            { v: O.gate_latency_p50_ms == null ? '—' : String(O.gate_latency_p50_ms), sub: 'ms', en: '门链延迟 p50', cn: '不含 LLM' },
          ]} />
        </div>
      </div>
    </Panel>
  )
}

// ── Main Audit Page ──

export default function Audit() {
  const { id = '' } = useParams<{ id: string }>()
  const { data: sessions = [] } = useQuery({ queryKey: ['audit-sessions', id], queryFn: () => getAuditSessions(100, id), refetchInterval: 5000 })
  const [sel, setSel] = useState<string | null>(null)
  const active = sel ?? sessions[0]?.session_id ?? null

  return (
    <div data-testid="page-audit">
      <PageHeader code="Audit · Analytics" title="审计与统计">
        每一次监督决策都落入 SQLite —— 在此回放完整决策链(规则 → AI → 策略 → 人工)并查看集群统计。
      </PageHeader>

      <StatsPanel hostId={id} />

      <EvalPanel hostId={id} />

      <AuditInsights hostId={id} />

      <RecentBlocks hostId={id} />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[300px_1fr]">
        <div>
          <div className="mb-3"><Eyebrow mark>Sessions · 会话</Eyebrow></div>
          {sessions.length === 0 ? (
            <div className="border border-border bg-card p-6 text-center text-[11px] font-light leading-6 text-neutral-400">暂无审计记录<br />监督一次工具调用后出现</div>
          ) : (
            <div className="flex flex-col gap-2">
              {sessions.map((s) => {
                const on = s.session_id === active
                return (
                  <button
                    key={s.session_id} onClick={() => setSel(s.session_id)}
                    className={`relative border px-4 py-3 pl-5 text-left transition-colors rounded-lg shadow-sm hover:shadow-md ${on ? 'border-border bg-neutral-100' : 'border-border bg-card hover:bg-neutral-50'}`}
                  >
                    {on && <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-primary" />}
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[13px] font-semibold text-text">{s.host_name || s.session_id.slice(0, 10)}</span>
                      {s.denied > 0 && <span className="shrink-0 border border-danger/40 px-1.5 py-0.5 rounded-full text-[10px] font-semibold text-danger tabular-nums">{s.denied} 拦</span>}
                    </div>
                    <div className="mt-1.5 flex items-center gap-3 font-mono text-[10px] text-neutral-400">
                      <span>{s.tool_total} 调用</span>
                      {s.escalated > 0 && <span>{s.escalated} 人工</span>}
                      {s.ended_at && <span>{fmtTime(s.ended_at)}</span>}
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </div>
        <div>
          {active ? (
            <>
              <div className="mb-3 flex items-center justify-between">
                <Eyebrow mark>Replay · 决策回放</Eyebrow>
                <Link
                  to={`/host/${id}/timeline?session=${encodeURIComponent(active)}`}
                  className="text-[12px] font-semibold text-primary transition hover:text-primary-hover"
                >
                  时间轴回放 ↗
                </Link>
              </div>
              <Replay id={active} />
            </>
          ) : (
            <div className="border border-border bg-card p-10 text-center text-[13px] font-light text-neutral-400">选择左侧会话查看决策回放</div>
          )}
        </div>
      </div>
    </div>
  )
}
