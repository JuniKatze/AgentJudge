import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  getAuditSession, getAuditSessions, getConfig, getHosts, getPolicy, getStats,
  listModels, putConfig, putPolicy, testConnection,
} from '../lib/api'
import { useDash } from '../lib/dash'
import { Eyebrow, SectionHead, Btn, Field, Panel, Segmented, Switch, inputCls, selectCls } from '../components/bmw'
import { fmtTime } from '../lib/format'
import type { PolicyAction, PolicyConfig, Severity, WatcherConfig } from '../lib/types'

function Reveal({ i, children, className = '' }: { i: number; children: React.ReactNode; className?: string }) {
  return (
    <div className={`animate-fade-up ${className}`} style={{ animationDelay: `${i * 70}ms` }}>
      {children}
    </div>
  )
}

// ── KPI spec-cell row (01–04) ──
function SpecRow({ online, total, sessions, calls, blocked }: { online: number; total: number; sessions: number; calls: number; blocked: number }) {
  const cells = [
    { i: 1, val: `${online}`, sub: '/' + total, en: 'Hosts Online', cn: '主机在线', dot: 'bg-sgreen' },
    { i: 2, val: `${sessions}`, en: 'Sessions', cn: '活跃会话' },
    { i: 3, val: `${calls}`, en: 'Tool Calls', cn: '总调用' },
    { i: 4, val: `${blocked}`, en: 'Blocked', cn: '累计拦截', dot: 'bg-sred', red: true },
  ]
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {cells.map((c) => (
        <div key={c.i} className="relative rounded-lg border border-line bg-white px-5 py-4 shadow-card">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[34px] font-bold leading-none text-ink tnum">{c.val}</span>
            {c.sub && <span className="text-[16px] font-light text-low tnum">{c.sub}</span>}
            {c.dot && <span className={`ml-auto h-2 w-2 self-center rounded-full ${c.dot}`} />}
          </div>
          <div className={`mt-2.5 text-[11px] font-semibold uppercase tracking-label ${c.red ? 'text-sred' : 'text-mid'}`}>{c.en}</div>
          <div className="mt-0.5 text-[11px] font-light text-low">{c.cn}</div>
        </div>
      ))}
    </div>
  )
}

function InterceptionPanel({ rate, allow, deny, ask, total }: { rate: number; allow: number; deny: number; ask: number; total: number }) {
  const sum = Math.max(1, allow + deny + ask)
  const pct = (n: number) => `${(n / sum) * 100}%`
  const band = rate >= 0.5 ? '高' : rate >= 0.2 ? '中等' : '低'
  return (
    <div className="raised relative border border-line bg-surf1 p-6 pl-7">
      <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-accent" />
      <SectionHead n={2} en="Interception Rate" cn="集群拦截率 · 全周期" meta="Window · Live" />
      <div className="flex items-baseline gap-3">
        <span className="text-[80px] font-bold leading-none text-ink tnum">{(rate * 100).toFixed(1)}</span>
        <span className="text-[34px] font-light text-mid">%</span>
        {rate >= 0.3 && (
          <span className="ml-1 inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-label text-samber">
            ▲ High Scrutiny
          </span>
        )}
      </div>
      <p className="mt-3 text-[13px] font-light leading-6 text-mid">
        每 {total} 次工具调用中拦截 <span className="font-semibold text-ink">{deny}</span> 次 — 策略执行强度处于 <span className="font-semibold text-ink">{band}</span> 区间
      </p>
      <div className="well mt-5 flex h-2 w-full overflow-hidden bg-surf2">
        <span className="origin-left animate-bar-grow bg-surf3" style={{ width: pct(allow) }} />
        <span className="origin-left animate-bar-grow bg-sred" style={{ width: pct(deny), marginLeft: 1, marginRight: 1 }} />
        <span className="origin-left animate-bar-grow bg-samber" style={{ width: pct(ask) }} />
      </div>
      <div className="mt-5 grid grid-cols-3 divide-x divide-line border-t border-line">
        {[
          { en: 'Allow', cn: '放行', v: allow, tick: 'bg-surf3', tv: 'text-ink' },
          { en: 'Deny', cn: '拦截', v: deny, tick: 'bg-sred', tv: 'text-sred' },
          { en: 'Ask', cn: '人工', v: ask, tick: 'bg-samber', tv: 'text-ink' },
        ].map((c) => (
          <div key={c.en} className="pt-4 first:pl-0 [&:not(:first-child)]:pl-4">
            <span className={`mb-2 block h-[3px] w-5 ${c.tick}`} />
            <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-label text-mid">{c.en} <span className="font-light text-low">{c.cn}</span></div>
            <div className={`mt-1 text-[28px] font-bold leading-none tnum ${c.tv}`}>{c.v}</div>
          </div>
        ))}
      </div>
    </div>
  )
}

function HostHealth({ name, addr, online, calls, blocked, sessions }: { name: string; addr: string; online: boolean; calls: number; blocked: number; sessions: number }) {
  const rate = calls ? Math.round((blocked / calls) * 100) : 0
  return (
    <div className="raised border border-line bg-surf1 p-6">
      <SectionHead n={3} en="Host Health" cn="主机健康 · 实时遥测" meta={online ? '1 Active' : '0 Active'} />
      <div className="well relative border border-line bg-surf2 p-5 pl-6">
        <span className="absolute inset-y-0 left-0 w-[2px] bg-mblue" />
        <div className="flex items-start justify-between">
          <div>
            <div className="text-[15px] font-bold text-ink">{name}</div>
            <div className="font-mono text-[11px] text-low">{addr}</div>
          </div>
          <span className="inline-flex items-center gap-1.5 border border-line bg-surf3 px-2 py-1 rounded-pill">
            <span className={`h-1.5 w-1.5 rounded-full ${online ? 'bg-sgreen animate-dot-pulse' : 'bg-low'}`} />
            <span className="text-[9px] font-semibold uppercase tracking-eyebrow text-mid">{online ? 'Online' : 'Offline'}</span>
          </span>
        </div>
        <div className="mt-4 grid grid-cols-3 divide-x divide-line border border-line">
          {[
            { v: calls, en: 'Calls', cn: '调用' },
            { v: blocked, en: 'Blocked', cn: '拦截', red: true },
            { v: sessions, en: 'Sessions', cn: '会话' },
          ].map((c) => (
            <div key={c.en} className="px-4 py-3">
              <div className={`text-[26px] font-bold leading-none tnum ${c.red ? 'text-sred' : 'text-ink'}`}>{c.v}</div>
              <div className="mt-1.5 text-[9px] font-semibold uppercase tracking-label text-mid">{c.en} <span className="font-light text-low">{c.cn}</span></div>
            </div>
          ))}
        </div>
        <div className="mt-4">
          <div className="flex items-end justify-between">
            <span className="text-[10px] font-semibold uppercase tracking-label text-mid">Intercept Intensity <span className="font-light text-low">单机拦截强度</span></span>
            <span className="font-mono text-[12px] font-bold text-sred tnum">{rate}%</span>
          </div>
          <div className="well mt-2 h-1.5 w-full bg-surf3">
            <span className="block h-full origin-left animate-bar-grow bg-sred" style={{ width: `${rate}%` }} />
          </div>
          <div className="mt-1.5 flex justify-between font-mono text-[9px] tracking-label text-low">
            {['0', '25', '50', '75', '100'].map((t) => <span key={t}>{t}</span>)}
          </div>
        </div>
      </div>
    </div>
  )
}

function DecisionFeed({ rows }: { rows: { id: number; ts?: string; host?: string; tool: string; action: string; by?: string }[] }) {
  return (
    <div className="raised border border-line bg-surf1 p-6">
      <SectionHead n={4} en="Decision Feed" cn="判定流 · 最近裁定" meta={`${rows.length} Events`} />
      {rows.length === 0 ? (
        <div className="border-t border-line py-3 text-[11px] font-light text-low">暂无判定记录 — 监督一次工具调用后此处填入最近裁定</div>
      ) : (
        <div className="border-t border-line">
          {rows.map((r) => {
            const deny = r.action === 'deny'
            return (
              <div key={r.id} className="grid grid-cols-[64px_1fr_auto] items-center gap-4 border-b border-line py-2.5 sm:grid-cols-[80px_120px_1fr_auto]">
                <span className="font-mono text-[10px] tracking-label text-low">{fmtTime(r.ts) || '—'}</span>
                <span className="hidden truncate text-[11px] font-light text-mid sm:block">{r.host}</span>
                <span className="truncate font-mono text-[12px] text-ink">{r.tool}</span>
                <span className={`inline-flex items-center gap-2 border px-2 py-0.5 rounded-pill text-[9px] font-semibold uppercase tracking-eyebrow ${deny ? 'border-sred/40 text-sred' : 'border-line text-mid'}`}>
                  {deny ? <span className="h-2 w-[2px] bg-sred" /> : null}
                  {deny ? 'Deny' : 'Allow'}
                  {r.by && <span className="text-low">· {r.by}</span>}
                </span>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ── Global Watcher Defaults Panel ─────────────────────────────────────────
function WatcherDefaultsPanel() {
  const { data } = useQuery({ queryKey: ['config'], queryFn: getConfig })
  const [w, setW] = useState<WatcherConfig>({ enabled: false, baseUrl: '', apiKey: '', apiFormat: 'openai', model: '', concurrency: 5 })
  const [models, setModels] = useState<{ id: string; name?: string }[]>([])
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [test, setTest] = useState<{ state: 'idle' | 'testing' | 'ok' | 'fail'; msg?: string }>({ state: 'idle' })
  const testTimer = useRef(0)

  useEffect(() => {
    if (data?.watcher) {
      setW(data.watcher)
      if (data.watcher.model) setModels([{ id: data.watcher.model }])
    }
  }, [data])

  useEffect(() => () => clearTimeout(testTimer.current), [])

  const patch = (p: Partial<WatcherConfig>) => setW((prev) => ({ ...prev, ...p }))

  const save = async () => {
    setBusy(true)
    try { await putConfig(w); setSaved(true); setTimeout(() => setSaved(false), 2000) }
    catch (e) { alert('保存失败: ' + (e instanceof Error ? e.message : e)) } finally { setBusy(false) }
  }

  const runTest = async () => {
    setTest({ state: 'testing' })
    clearTimeout(testTimer.current)
    try {
      const r = await testConnection(w)
      const next = r.ok ? { state: 'ok' as const } : { state: 'fail' as const, msg: r.error }
      setTest(next)
      testTimer.current = setTimeout(() => setTest({ state: 'idle' }), 2000)
    } catch (e) {
      setTest({ state: 'fail', msg: e instanceof Error ? e.message : String(e) })
      testTimer.current = setTimeout(() => setTest({ state: 'idle' }), 2000)
    }
  }

  const fetchModels = async () => {
    const r = await listModels(w)
    if (r.ok && r.models.length) setModels(r.models)
    else alert('获取模型失败: ' + (r.error || '无模型返回'))
  }

  return (
    <Panel n={1} en="Watcher Defaults" cn="全局研判引擎默认配置" accent="tricolor">
      <div className="mb-6 flex items-center justify-between border-b border-line pb-5">
        <div>
          <div className="text-[13px] font-semibold text-ink">启用 LLM Watcher</div>
          <div className="mt-0.5 text-[11px] font-light text-low">关闭时所有工具调用升级人工复核</div>
        </div>
        <Switch on={w.enabled} onClick={() => patch({ enabled: !w.enabled })} label="启用 LLM Watcher" />
      </div>

      <div className="flex flex-col gap-6">
        <Field label="API 格式">
          <Segmented
            value={w.apiFormat}
            onChange={(v) => patch({ apiFormat: v })}
            options={[{ v: 'openai', label: 'OpenAI Compatible' }, { v: 'anthropic', label: 'Anthropic Messages' }]}
          />
        </Field>
        <Field label="Base URL">
          <input className={inputCls} value={w.baseUrl} onChange={(e) => patch({ baseUrl: e.target.value })} placeholder="https://api.deepseek.com/v1" spellCheck={false} />
        </Field>
        <Field label="API Key" hint="密钥仅存于服务端 .env;此处留空或带 *** 表示沿用已存密钥">
          <div className="flex items-center gap-2">
            <input className={inputCls.replace('w-full', 'flex-1 min-w-0')} type="password" value={w.apiKey} onChange={(e) => patch({ apiKey: e.target.value })} placeholder="sk-..." autoComplete="new-password" />
            <Btn onClick={runTest} disabled={test.state === 'testing'} className="shrink-0">
              {test.state === 'testing' ? '测试中…' : test.state === 'ok' ? '已连通 ✓' : test.state === 'fail' ? '连接失败 ✗' : '测试连接'}
            </Btn>
          </div>
        </Field>
        <Field label="Model">
          <div className="flex items-end gap-2.5">
            <select className={selectCls} value={w.model} onChange={(e) => patch({ model: e.target.value })}>
              {models.length === 0 && <option value="">— 请先获取模型 —</option>}
              {models.map((m) => <option key={m.id} value={m.id}>{m.name || m.id}</option>)}
            </select>
            <Btn onClick={fetchModels} className="shrink-0">获取模型</Btn>
          </div>
        </Field>
        <Field label={`并发数 · ${w.concurrency}`}>
          <input type="range" min={1} max={20} value={w.concurrency} onChange={(e) => patch({ concurrency: Number(e.target.value) })} className="h-1 w-full cursor-pointer appearance-none bg-surf3" />
        </Field>
      </div>

      <div className="mt-7 flex flex-wrap items-center gap-3 border-t border-line pt-5">
        <Btn variant="solid" onClick={save} disabled={busy} tick>保存配置</Btn>
        {saved && <span className="text-[11px] font-semibold uppercase tracking-label text-sgreen">已保存</span>}
      </div>
    </Panel>
  )
}

// ── Global Policy Defaults Panel ──────────────────────────────────────────
const SEVERITIES: Severity[] = ['low', 'medium', 'high', 'critical']
const POLICY_DEFAULTS: PolicyConfig = {
  maxAutoAllowSeverity: 'low', minAllowConfidence: 0.6, fallbackAction: 'ask', denyDowngrade: false, denyDowngradeBelow: 0.4,
}

function PolicyDefaultsPanel() {
  const { data } = useQuery({ queryKey: ['policy-global'], queryFn: getPolicy })
  const [p, setP] = useState<PolicyConfig>(POLICY_DEFAULTS)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (data) setP({ ...POLICY_DEFAULTS, ...data })
  }, [data])

  const patch = (x: Partial<PolicyConfig>) => setP((prev) => ({ ...prev, ...x }))

  const save = async () => {
    setBusy(true)
    try { await putPolicy(p); setSaved(true); setTimeout(() => setSaved(false), 2000) }
    catch (e) { alert('保存失败: ' + (e instanceof Error ? e.message : e)) } finally { setBusy(false) }
  }

  return (
    <Panel n={2} en="Policy Defaults" cn="全局策略门槛默认配置" accent="blue">
      <div className="flex flex-col gap-6">
        <Field label="最高自动放行严重度" hint="Watcher 判放行但严重度高于此级别时,强制升级人工复核">
          <select className={selectCls} value={p.maxAutoAllowSeverity} onChange={(e) => patch({ maxAutoAllowSeverity: e.target.value as Severity })}>
            {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </Field>

        <Field label={`放行最低置信度 · ${p.minAllowConfidence.toFixed(2)}`}>
          <input type="range" min={0} max={1} step={0.05} value={p.minAllowConfidence} onChange={(e) => patch({ minAllowConfidence: Number(e.target.value) })} className="h-1 w-full cursor-pointer appearance-none bg-surf3" />
        </Field>

        <Field label="兜底动作" hint="LLM Watcher 未配置/调用失败时采用">
          <Segmented<PolicyAction>
            value={p.fallbackAction}
            onChange={(v) => patch({ fallbackAction: v })}
            options={[{ v: 'allow', label: '放行' }, { v: 'ask', label: '人工复核' }, { v: 'deny', label: '拒绝' }]}
          />
        </Field>

        <div className="flex items-start justify-between gap-4 border-b border-line pb-5">
          <div>
            <div className="text-[13px] font-semibold text-ink">低置信拒绝降级</div>
            <div className="mt-0.5 text-[11px] font-light text-low">置信度过低的拒绝降级为人工复核,防止误杀</div>
          </div>
          <Switch on={p.denyDowngrade} onClick={() => patch({ denyDowngrade: !p.denyDowngrade })} label="低置信拒绝降级" />
        </div>

        <div className={p.denyDowngrade ? '' : 'pointer-events-none opacity-40'}>
          <Field label={`降级阈值 · ${p.denyDowngradeBelow.toFixed(2)}`}>
            <input type="range" min={0} max={1} step={0.05} value={p.denyDowngradeBelow} onChange={(e) => patch({ denyDowngradeBelow: Number(e.target.value) })} className="h-1 w-full cursor-pointer appearance-none bg-surf3" />
          </Field>
        </div>
      </div>

      <div className="mt-7 flex items-center gap-3 border-t border-line pt-5">
        <Btn variant="solid" onClick={save} disabled={busy} tick>保存策略</Btn>
        {saved && <span className="text-[11px] font-semibold uppercase tracking-label text-sgreen">已保存并热更新</span>}
      </div>
    </Panel>
  )
}

// ── Overview page ─────────────────────────────────────────────────────────
export function Overview() {
  const { state } = useDash()
  const { data: hosts = [] } = useQuery({ queryKey: ['hosts'], queryFn: getHosts, refetchInterval: 5000 })
  const { data: stats } = useQuery({ queryKey: ['stats'], queryFn: () => getStats(), refetchInterval: 5000 })
  const { data: sessions = [] } = useQuery({ queryKey: ['audit-sessions'], queryFn: () => getAuditSessions(5), refetchInterval: 5000 })
  const firstId = sessions[0]?.session_id
  const { data: detail } = useQuery({ queryKey: ['audit-session', firstId], queryFn: () => getAuditSession(firstId!), enabled: !!firstId })

  const online = hosts.filter((h) => (state.statuses[h.id] ?? h.status) === 'connected').length
  const hostStat = stats?.byHost?.[0]
  const h0 = hosts[0]
  const feed = (detail?.calls ?? []).slice(-6).reverse().map((c) => ({
    id: c.id, ts: c.ts, host: c.host_name, tool: c.tool_name, action: c.final_action, by: c.decided_by,
  }))

  return (
    <div data-testid="page-overview" className="min-h-screen bg-canvas px-6 py-8 md:px-10 lg:px-16">
      {/* ‹ 返回 link */}
      <div className="mb-8">
        <Link
          to="/"
          className="inline-flex items-center gap-2 font-mono text-[11px] font-semibold uppercase tracking-label text-mid transition-colors hover:text-ink"
        >
          <span className="text-[14px] leading-none">‹</span>
          <span>返回</span>
        </Link>
      </div>

      {/* Page masthead — Apple 风,无编号标尺 */}
      <div className="mb-8 pt-2">
        <div className="mb-2.5 flex items-center gap-2.5">
          <span aria-hidden className="h-[14px] w-[3px] rounded-full bg-accent" />
          <span className="text-[11px] font-semibold uppercase tracking-eyebrow text-low">Global Overview</span>
        </div>
        <h2 className="text-[clamp(34px,4.4vw,56px)] font-bold leading-[1.05] tracking-[-0.02em] text-ink">全局总览</h2>
        <p className="mt-4 max-w-2xl text-[14px] font-light leading-7 text-mid">
          跨所有主机的聚合态势 · 全局默认配置 — 主机继承此处设置并可按需覆盖
        </p>
      </div>

      {/* KPI row */}
      <Reveal i={0} className="mb-6">
        <SpecRow online={online} total={hosts.length} sessions={stats?.sessions ?? 0} calls={stats?.total ?? 0} blocked={stats?.denied ?? 0} />
      </Reveal>

      {/* Interception + Host health */}
      <div className="mb-6 grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Reveal i={1}>
          <InterceptionPanel rate={stats?.interceptionRate ?? 0} allow={stats?.allowed ?? 0} deny={stats?.denied ?? 0} ask={stats?.escalated ?? 0} total={stats?.total ?? 0} />
        </Reveal>
        <Reveal i={2}>
          <HostHealth
            name={hostStat?.host_name || h0?.name || '—'}
            addr={h0?.address || 'localhost'}
            online={online > 0}
            calls={hostStat?.total ?? 0}
            blocked={hostStat?.denied ?? 0}
            sessions={hostStat?.sessions ?? 0}
          />
        </Reveal>
      </div>

      {/* Decision feed */}
      <Reveal i={3} className="mb-10">
        <DecisionFeed rows={feed} />
      </Reveal>

      {/* ── 全局默认配置 section ──────────────────────────────────────────── */}
      <Reveal i={4}>
        {/* Section divider header */}
        <div className="mb-6 flex items-center gap-4 border-t border-line pt-8">
          <span className="block h-[2px] w-8 bg-accent" />
          <h3 className="text-[13px] font-bold uppercase tracking-[0.08em] text-ink">全局默认配置</h3>
          <span className="flex-1 border-t border-line/40" />
          <span className="font-mono text-[10px] uppercase tracking-eyebrow text-low">Global Defaults · Inherited by Hosts</span>
        </div>

        {/* Config description note */}
        <div className="mb-6 border border-line/50 bg-surf1 px-5 py-4 pl-7 relative">
          <span className="absolute inset-y-0 left-0 w-[2px] bg-samber" />
          <p className="text-[12px] font-light leading-6 text-mid">
            以下配置为所有主机的<span className="font-semibold text-ink">继承基准</span>。各主机可在工作区 → 设置中按需覆盖单个字段，未覆盖的字段将沿用此处的全局值。
          </p>
        </div>

        {/* Two-column config panels */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <WatcherDefaultsPanel />
          <PolicyDefaultsPanel />
        </div>
      </Reveal>

      {/* Footer */}
      <div className="mt-10 flex items-center justify-between border-t border-line py-4">
        <Eyebrow mark>守约 SkillGuard · Agent Skill Security</Eyebrow>
        <span className="font-mono text-[10px] uppercase tracking-eyebrow text-low">Build v1.0 · Global</span>
      </div>
    </div>
  )
}
