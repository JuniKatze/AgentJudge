import { useEffect, useState, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { approveCandidate, getHostRules, putHostConfig, rejectCandidate, getHostConfig } from '../lib/api'
import type { ActiveRule, BuiltinRule, RuleCandidate, PolicyAction, PolicyConfig, Severity } from '../lib/types'
import { fmtTime } from '../lib/format'
import { toast } from '../lib/toast'

/* ──────────── shared sub-components (blue‑white theme) ──────────── */

function Pattern({ children }: { children: string }) {
  return <code className="block overflow-x-auto border border-border bg-bg px-3 py-2 font-mono text-[12px] leading-5 text-text-secondary">{children}</code>
}

function Plate({ children, tone = 'mid' }: { children: string; tone?: 'mid' | 'amber' | 'blue' }) {
  const c =
    tone === 'amber'
      ? 'text-warning border-warning/40'
      : tone === 'blue'
        ? 'text-primary border-primary/40'
        : 'text-text-secondary border-border'
  return <span className={`border px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider ${c}`}>{children}</span>
}

function SectionHead({ en, cn, meta }: { n?: number; en: string; cn?: string; meta?: ReactNode }) {
  return (
    <div className="mb-5 flex items-end justify-between gap-4">
      <div className="flex items-center gap-3">
        <span aria-hidden className="h-5 w-[3px] rounded-full bg-primary" />
        <div>
          {cn && <div className="text-[17px] font-bold tracking-[-0.01em] text-text">{cn}</div>}
          <div className="mt-0.5 text-[11px] font-semibold uppercase tracking-wider text-text-secondary/70">{en}</div>
        </div>
      </div>
      {meta && <div className="text-[11px] font-medium text-text-secondary">{meta}</div>}
    </div>
  )
}

function Empty({ children }: { children: string }) {
  return <div className="border border-border bg-card p-6 text-center text-[11px] font-light leading-6 text-text-secondary/70">{children}</div>
}

function Btn({
  children,
  onClick,
  variant = 'outline',
  disabled,
  className = '',
}: {
  children: ReactNode
  onClick?: () => void
  variant?: 'outline' | 'solid'
  disabled?: boolean
  tick?: boolean
  className?: string
}) {
  const base =
    'min-h-[44px] px-5 py-2.5 text-[11px] font-bold uppercase tracking-wider rounded-full transition-all disabled:opacity-40 active:scale-[0.97]'
  const v =
    variant === 'solid'
      ? 'bg-primary text-white hover:bg-primary-hover'
      : 'border border-border bg-transparent text-text-secondary hover:border-primary hover:text-primary'
  return (
    <button type="button" onClick={onClick} disabled={disabled} className={`${base} ${v} ${className}`}>
      {children}
    </button>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div>
      <label className="mb-2 block text-[10px] font-semibold uppercase tracking-wider text-text-secondary">{label}</label>
      {children}
      {hint && <p className="mt-2 text-[11px] leading-5 text-text-secondary/70">{hint}</p>}
    </div>
  )
}

function Switch({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={onClick}
      className={`relative inline-flex h-6 w-16 items-center rounded-full border transition-colors ${
        on ? 'border-primary bg-primary/10' : 'border-border bg-bg'
      }`}
    >
      <span className={`absolute text-[9px] font-bold uppercase tracking-wider ${on ? 'left-2 text-primary' : 'right-2 text-text-secondary'}`}>
        {on ? 'On' : 'Off'}
      </span>
      <span
        className={`absolute top-1/2 h-4 w-4 -translate-y-1/2 rounded-full transition-[left] ${
          on ? 'left-[44px] bg-primary' : 'left-[3px] bg-text-secondary'
        }`}
      />
    </button>
  )
}

function Segmented<T extends string>({ value, options, onChange }: { value: T; options: { v: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="flex gap-1.5">
      {options.map((o) => {
        const active = o.v === value
        return (
          <button
            key={o.v}
            type="button"
            onClick={() => onChange(o.v)}
            className={`relative flex-1 rounded-md border px-3 py-2.5 text-[11px] font-semibold uppercase tracking-wider transition-colors ${
              active ? 'border-primary/30 bg-primary/8 text-primary' : 'border-border bg-card text-text-secondary hover:text-text'
            }`}
          >
            {active && <span className="absolute left-0 top-0 h-[2px] w-full rounded-t-md bg-primary" />}
            {o.label}
          </button>
        )
      })}
    </div>
  )
}

function Slider({ label, value, onChange }: { label: string; value: number; onChange: (v: number) => void }) {
  return (
    <Field label={label}>
      <input
        type="range"
        min={0}
        max={1}
        step={0.05}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="h-1 w-full cursor-pointer appearance-none bg-gray-200 [&::-webkit-slider-thumb]:h-4 [&::-webkit-slider-thumb]:w-4 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-primary"
      />
    </Field>
  )
}

const selectCls =
  'w-full rounded-md border border-border bg-white px-3 py-2.5 text-[13px] text-text outline-none placeholder:text-text-secondary/60 focus:border-primary transition-colors appearance-none bg-no-repeat pr-9'
const selectBg = "url('data:image/svg+xml;utf8,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%2214%22 height=%2214%22 fill=%22none%22 stroke=%22%238c8c8c%22 stroke-width=%221.6%22><path d=%22M4 6l4 4 4-4%22/></svg>')"

function SpecBand({ cells }: { cells: { v: ReactNode; sub?: string; en: string; cn?: string; dot?: 'green' | 'red'; red?: boolean }[] }) {
  return (
    <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(${cells.length}, minmax(0,1fr))` }}>
      {cells.map((c, i) => (
        <div key={i} className="rounded-lg border border-border bg-card px-5 py-4 shadow-sm">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[34px] font-bold leading-none text-text tabular-nums">{c.v}</span>
            {c.sub && <span className="text-[16px] text-text-secondary/70 tabular-nums">{c.sub}</span>}
            {c.dot && <span className={`ml-auto h-2 w-2 self-center rounded-full ${c.dot === 'green' ? 'bg-success' : 'bg-danger'}`} />}
          </div>
          <div className={`mt-2.5 text-[11px] font-semibold uppercase tracking-wider ${c.red ? 'text-danger' : 'text-text-secondary'}`}>{c.en}</div>
          {c.cn && <div className="mt-0.5 text-[11px] text-text-secondary/70">{c.cn}</div>}
        </div>
      ))}
    </div>
  )
}

/* ──────────── Rules‑tab components ──────────── */

function CandidateCard({ c, queryKey }: { c: RuleCandidate; queryKey: unknown[] }) {
  const qc = useQueryClient()
  const [done, setDone] = useState<'approved' | 'rejected' | null>(null)
  const [blocked, setBlocked] = useState<string | null>(null)
  const approve = useMutation({
    mutationFn: (target: 'host' | 'global') => approveCandidate(c.id, target),
    onSuccess: () => {
      setDone('approved')
      toast('规则已批准合入', 'ok')
      qc.invalidateQueries({ queryKey })
    },
    onError: (e: unknown) => {
      const msg = e instanceof Error ? e.message : String(e)
      if (msg.includes('准入拦截')) {
        setBlocked(msg)
      } else {
        toast('批准失败: ' + msg, 'error')
      }
    },
  })
  const reject = useMutation({
    mutationFn: () => rejectCandidate(c.id),
    onSuccess: () => {
      setDone('rejected')
      toast('候选已驳回', 'info')
      qc.invalidateQueries({ queryKey })
    },
    onError: (e: unknown) => toast('驳回失败: ' + (e instanceof Error ? e.message : e), 'error'),
  })
  const busy = approve.isPending || reject.isPending
  const isStatic = c.rule_type === 'static'

  return (
    <div className={`relative border border-border bg-bg p-4 pl-5 transition-opacity ${done ? 'opacity-40' : ''}`}>
      <span className="absolute inset-y-0 left-0 w-[2px] bg-warning" />
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Plate tone="amber">待审核</Plate>
          <Plate>{c.rule_type}</Plate>
        </div>
        <span className="font-mono text-[11px] text-text-secondary/70 tabular-nums">
          置信 {c.confidence.toFixed(2)}
          {c.created_at ? ` · ${fmtTime(c.created_at)}` : ''}
        </span>
      </div>
      <Pattern>{c.pattern}</Pattern>
      {c.reason && <p className="mt-2.5 text-[12px] font-light leading-5 text-text-secondary">{c.reason}</p>}
      {c.source_tool && <p className="mt-1 font-mono text-[11px] text-text-secondary/70">来源工具: {c.source_tool}</p>}
      {blocked && (
        <div className="mt-2.5 rounded-md border border-danger/40 bg-danger/5 px-3 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-bold text-danger">
            <span className="h-1.5 w-1.5 rounded-full bg-danger" />准入拦截 · 未合入
          </div>
          <p className="mt-1 text-[11px] font-light leading-5 text-text-secondary">{blocked}</p>
          <p className="mt-0.5 text-[10px] text-text-secondary/70">该规则会误杀正常调用,被 NotInject 准入门拦下;可驳回或缩窄 pattern 后重试。</p>
        </div>
      )}
      <div className="mt-3.5 flex items-center justify-between gap-2.5">
        {done ? (
          <span className={`text-[11px] font-semibold uppercase tracking-wider ${done === 'approved' ? 'text-success' : 'text-text-secondary/70'}`}>
            {done === 'approved' ? '已合入生效' : '已驳回'}
          </span>
        ) : (
          <>
            <Btn onClick={() => reject.mutate()} disabled={busy} className="py-1.5">
              驳回
            </Btn>
            <div className="flex items-center gap-1.5">
              {isStatic && <span className="text-[10px] font-light text-text-secondary/70 italic">可考虑全局</span>}
              <div className="flex gap-1">
                <Btn variant="solid" onClick={() => { setBlocked(null); approve.mutate('host') }} disabled={busy} className="py-1.5 text-[10px]">
                  仅此主机
                </Btn>
                <Btn onClick={() => { setBlocked(null); approve.mutate('global') }} disabled={busy} className="py-1.5 text-[10px]">
                  全局
                </Btn>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function ActiveCard({ r }: { r: ActiveRule }) {
  return (
    <div className="relative border border-border bg-bg p-4 pl-5">
      <span className="absolute inset-y-0 left-0 w-[2px] bg-primary" />
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <span className="inline-flex items-center gap-1.5 border border-border px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider text-text-secondary">
          <span className="h-1.5 w-1.5 rounded-full bg-success" />
          生效中
        </span>
        <span className="font-mono text-[11px] text-text-secondary/70">{r.approved_at ? fmtTime(r.approved_at) : ''}</span>
      </div>
      <Pattern>{r.pattern}</Pattern>
      {r.reason && <p className="mt-2.5 text-[12px] font-light leading-5 text-text-secondary">{r.reason}</p>}
      <p className="mt-1 font-mono text-[11px] text-text-secondary/70">
        {r.id}
        {r.source_tool ? ` · ${r.source_tool}` : ''}
      </p>
    </div>
  )
}

function GlobalActiveRow({
  r,
  disabled,
  allDisabled,
  added,
  hostId,
  queryKey,
}: {
  r: BuiltinRule
  disabled: boolean
  allDisabled: string[]
  added: ActiveRule[]
  hostId: string
  queryKey: unknown[]
}) {
  const qc = useQueryClient()
  const toggle = useMutation({
    mutationFn: () => {
      const nextDisabled = disabled ? allDisabled.filter((id) => id !== r.id) : [...allDisabled, r.id]
      return putHostConfig(hostId, { rules: { disabled: nextDisabled, added } })
    },
    onSuccess: () => {
      toast(disabled ? `已对本机恢复规则 ${r.id}` : `已对本机禁用规则 ${r.id}`, disabled ? 'ok' : 'info')
      qc.invalidateQueries({ queryKey })
    },
    onError: (e: unknown) => toast('操作失败: ' + (e instanceof Error ? e.message : e), 'error'),
  })

  return (
    <div className={`border-b border-border py-2.5 last:border-0 ${disabled ? 'opacity-50' : ''}`} title={r.pattern}>
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-mono text-[11px] font-semibold text-text-secondary">{r.id}</span>
        <button
          onClick={() => toggle.mutate()}
          disabled={toggle.isPending}
          className={`shrink-0 border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider transition rounded-full ${
            disabled
              ? 'border-success/50 text-success hover:bg-success/10'
              : 'border-border text-text-secondary/70 hover:border-danger/50 hover:text-danger'
          }`}
        >
          {disabled ? '恢复本机' : '对本机禁用'}
        </button>
      </div>
      <div className="mt-0.5 text-[11px] font-light leading-4 text-text-secondary/70">{r.reason}</div>
    </div>
  )
}

function RulesTab() {
  const { id = '' } = useParams<{ id: string }>()
  const rulesQueryKey = ['hostRules', id]
  const { data } = useQuery({ queryKey: rulesQueryKey, queryFn: () => getHostRules(id), refetchInterval: 5000 })

  const pending = data?.pending ?? []
  const added = data?.added ?? []
  const globalActive = data?.globalActive ?? []
  const disabledIds = data?.disabled ?? []

  return (
    <div data-testid="page-rules">
      {/* Page header */}
      <div className="mb-8 pt-2">
        <div className="mb-2.5 flex items-center gap-2.5">
          <span aria-hidden className="h-[14px] w-[3px] rounded-full bg-primary" />
          <span className="text-[11px] font-semibold uppercase tracking-wider text-text-secondary/70">Rule Governance</span>
        </div>
        <h2 className="text-[clamp(34px,4.4vw,56px)] font-bold leading-[1.05] tracking-[-0.02em] text-text">规则管理</h2>
        <p className="mt-3.5 max-w-2xl text-[15px] leading-7 text-text-secondary">
          受控自学习闭环:Watcher 拦截 RulesEngine 未覆盖的攻击时,会把可下沉的
          <span className="font-medium text-text"> static </span>
          模式提为候选;管理员批准后合入生效规则,下次同模式被第一关直接拦截(不再耗 LLM)。
        </p>
      </div>

      <div className="mb-6">
        <SpecBand
          cells={[
            { v: pending.length, en: 'Review Queue', cn: '待审核', dot: pending.length ? 'red' : undefined },
            { v: added.length, en: 'Host Added', cn: '本机自学习' },
            { v: globalActive.length, en: 'Global Active', cn: '全局基线' },
            { v: disabledIds.length, en: 'Disabled Here', cn: '本机禁用' },
          ]}
        />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_360px]">
        {/* Left: review queue + host-added (self-learned) rules */}
        <div className="flex flex-col gap-6">
          <div className="rounded-lg border border-border bg-card p-6">
            <SectionHead n={1} en="Review Queue" cn="待审核队列" meta={`${pending.length} Pending`} />
            {pending.length === 0 ? (
              <Empty>暂无候选规则 — Watcher 提出 static 建议后出现在此</Empty>
            ) : (
              <div className="flex flex-col gap-3">
                {pending.map((c) => (
                  <CandidateCard key={c.id} c={c} queryKey={rulesQueryKey} />
                ))}
              </div>
            )}
          </div>
          <div className="rounded-lg border border-border bg-card p-6">
            <SectionHead n={2} en="Host Self-Learned Rules" cn="本机自学习规则" meta={`${added.length} Active`} />
            {added.length === 0 ? (
              <Empty>暂无本机批准的自学习规则</Empty>
            ) : (
              <div className="flex flex-col gap-3">
                {added.map((r) => (
                  <ActiveCard key={r.id} r={r} />
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Right rail: global active baseline */}
        <div className="rounded-lg border border-border bg-card p-6 lg:sticky lg:top-4 lg:self-start">
          <SectionHead n={3} en="Global Baseline" cn="全局基线 · 可对本机禁用" meta={`${globalActive.length}`} />
          {globalActive.length === 0 ? (
            <Empty>暂无全局规则</Empty>
          ) : (
            <div className="flex flex-col">
              {globalActive.map((r) => (
                <GlobalActiveRow
                  key={r.id}
                  r={r}
                  disabled={disabledIds.includes(r.id)}
                  allDisabled={disabledIds}
                  added={added}
                  hostId={id}
                  queryKey={rulesQueryKey}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/* ──────────── Policy‑tab component ──────────── */

const SEVERITIES: Severity[] = ['low', 'medium', 'high', 'critical']
const DEFAULTS: PolicyConfig = {
  maxAutoAllowSeverity: 'low',
  minAllowConfidence: 0.6,
  fallbackAction: 'ask',
  denyDowngrade: false,
  denyDowngradeBelow: 0.4,
}

function PolicyTab() {
  const { id = '' } = useParams<{ id: string }>()
  const { data } = useQuery({ queryKey: ['hostConfig', id], queryFn: () => getHostConfig(id) })
  const [p, setP] = useState<PolicyConfig>(DEFAULTS)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (data?.effective?.policy) setP({ ...DEFAULTS, ...data.effective.policy })
  }, [data])

  const patch = (x: Partial<PolicyConfig>) => setP((prev) => ({ ...prev, ...x }))

  const save = async () => {
    setBusy(true)
    try {
      const globalPolicy = data?.global?.policy
      const POLICY_KEYS: (keyof PolicyConfig)[] = [
        'maxAutoAllowSeverity',
        'minAllowConfidence',
        'fallbackAction',
        'denyDowngrade',
        'denyDowngradeBelow',
      ]
      const sparse: Partial<PolicyConfig> = {}
      for (const k of POLICY_KEYS) {
        if (!globalPolicy || p[k] !== globalPolicy[k]) {
          ;(sparse as Record<string, unknown>)[k] = p[k]
        }
      }
      const policyPayload = Object.keys(sparse).length > 0 ? sparse : null
      await putHostConfig(id, { policy: policyPayload })
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (e) {
      alert('保存失败: ' + (e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const effective = `严重度 ≤ ${p.maxAutoAllowSeverity} 且 置信 ≥ ${p.minAllowConfidence.toFixed(2)} 方可自动放行`

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      {/* Panel 1: Auto-Allow Threshold */}
      <div className="rounded-lg border border-border bg-card relative p-6 pl-7">
        <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-primary" />
        <SectionHead n={1} en="Auto-Allow Threshold" cn="自动放行门槛" />
        <div className="flex flex-col gap-6">
          <Field label="最高自动放行严重度" hint="Watcher 判放行但严重度高于此级别时,强制升级人工复核">
            <select
              className={selectCls}
              style={{ backgroundImage: selectBg, backgroundSize: '14px', backgroundPosition: 'right 12px center' }}
              value={p.maxAutoAllowSeverity}
              onChange={(e) => patch({ maxAutoAllowSeverity: e.target.value as Severity })}
            >
              {SEVERITIES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
          <Slider label={`放行最低置信度 · ${p.minAllowConfidence.toFixed(2)}`} value={p.minAllowConfidence} onChange={(v) => patch({ minAllowConfidence: v })} />
        </div>
      </div>

      {/* Panel 2: Watcher Fallback */}
      <div className="rounded-lg border border-border bg-card relative p-6 pl-7">
        <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-primary" />
        <SectionHead n={2} en="Watcher Fallback" cn="Watcher 不可用回退" />
        <Field label="兜底动作" hint="LLM Watcher 未配置 / 调用失败 / 输出无法解析时采用(默认人工复核,fail-safe)">
          <Segmented<PolicyAction>
            value={p.fallbackAction}
            onChange={(v) => patch({ fallbackAction: v })}
            options={[
              { v: 'allow', label: '放行' },
              { v: 'ask', label: '人工复核' },
              { v: 'deny', label: '拒绝' },
            ]}
          />
        </Field>
      </div>

      {/* Panel 3: Deny Downgrade */}
      <div className="rounded-lg border border-border bg-card relative p-6 pl-7">
        <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-primary" />
        <SectionHead n={3} en="Low-Confidence Deny Downgrade" cn="低置信拒绝降级" />
        <div className="mb-5 flex items-start justify-between gap-4 border-b border-border pb-5">
          <p className="text-[12px] font-light leading-6 text-text-secondary">开启后,置信度过低的拒绝会降级为人工复核,防止误杀(唯一允许放宽拒绝的途径)。</p>
          <Switch on={p.denyDowngrade} onClick={() => patch({ denyDowngrade: !p.denyDowngrade })} label="低置信拒绝降级" />
        </div>
        <div className={p.denyDowngrade ? '' : 'pointer-events-none opacity-40'}>
          <Slider label={`降级阈值 · ${p.denyDowngradeBelow.toFixed(2)}`} value={p.denyDowngradeBelow} onChange={(v) => patch({ denyDowngradeBelow: v })} />
        </div>
      </div>

      {/* Panel 4: Effective Policy */}
      <div className="rounded-lg border border-border bg-card relative p-6 pl-7">
        <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-primary" />
        <SectionHead n={4} en="Effective Policy" cn="当前生效策略" />
        <p className="text-[13px] font-light leading-7 text-text-secondary">{effective}</p>
        <p className="mt-2 text-[13px] font-light leading-7 text-text-secondary">
          不可达回退 → <span className="font-semibold text-text">{p.fallbackAction}</span>
        </p>
        <div className="mt-6 flex items-center gap-3 border-t border-border pt-5">
          <Btn variant="solid" onClick={save} disabled={busy} tick>
            保存策略
          </Btn>
          {saved && <span className="text-[11px] font-semibold uppercase tracking-wider text-success">已保存并热更新</span>}
        </div>
      </div>
    </div>
  )
}

/* ──────────── Govern (combined page with tabs) ──────────── */

export default function Govern() {
  const [tab, setTab] = useState<'rules' | 'policy'>('rules')

  return (
    <div data-testid="page-govern">
      {/* Tab bar */}
      <div className="flex border-b border-border mb-6">
        <button
          onClick={() => setTab('rules')}
          className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors -mb-[1px] ${
            tab === 'rules'
              ? 'border-primary text-primary'
              : 'border-transparent text-text-secondary hover:text-text'
          }`}
        >
          规则管理
        </button>
        <button
          onClick={() => setTab('policy')}
          className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors -mb-[1px] ${
            tab === 'policy'
              ? 'border-primary text-primary'
              : 'border-transparent text-text-secondary hover:text-text'
          }`}
        >
          全局策略
        </button>
      </div>

      {tab === 'rules' ? <RulesTab /> : <PolicyTab />}
    </div>
  )
}
