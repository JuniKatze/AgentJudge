import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { approveCandidate, getHostRules, putHostConfig, rejectCandidate } from '../lib/api'
import type { ActiveRule, BuiltinRule, RuleCandidate } from '../lib/types'
import { fmtTime } from '../lib/format'
import { PageHeader } from '../components/PageHeader'
import { Btn, SectionHead, SpecBand } from '../components/bmw'
import { toast } from '../lib/toast'

function Pattern({ children }: { children: string }) {
  return <code className="block overflow-x-auto border border-line bg-canvas px-3 py-2 font-mono text-[12px] leading-5 text-mid">{children}</code>
}

function Plate({ children, tone = 'mid' }: { children: string; tone?: 'mid' | 'amber' | 'blue' }) {
  const c = tone === 'amber' ? 'text-samber border-samber/40' : tone === 'blue' ? 'text-mblue border-mblue/40' : 'text-mid border-line'
  return <span className={`border px-2 py-0.5 rounded-pill text-[10px] font-semibold uppercase tracking-eyebrow ${c}`}>{children}</span>
}

function CandidateCard({ c, queryKey }: { c: RuleCandidate; queryKey: unknown[] }) {
  const qc = useQueryClient()
  const [done, setDone] = useState<'approved' | 'rejected' | null>(null)
  // 准入拦截(NotInject):后端 admission gate 返回 409,规则会误杀正常调用 → 未合入。
  // 就地展示冲突而非 toast 一闪,让"反过防御"机制可见。
  const [blocked, setBlocked] = useState<string | null>(null)
  const approve = useMutation({
    mutationFn: (target: 'host' | 'global') => approveCandidate(c.id, target),
    onSuccess: () => { setDone('approved'); toast('规则已批准合入', 'ok'); qc.invalidateQueries({ queryKey }) },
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
    onSuccess: () => { setDone('rejected'); toast('候选已驳回', 'info'); qc.invalidateQueries({ queryKey }) },
    onError: (e: unknown) => toast('驳回失败: ' + (e instanceof Error ? e.message : e), 'error'),
  })
  const busy = approve.isPending || reject.isPending
  const isStatic = c.rule_type === 'static'

  return (
    <div className={`well relative border border-line bg-surf2 p-4 pl-5 transition-opacity ${done ? 'opacity-40' : ''}`}>
      <span className="absolute inset-y-0 left-0 w-[2px] bg-samber" />
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2"><Plate tone="amber">待审核</Plate><Plate>{c.rule_type}</Plate></div>
        <span className="font-mono text-[11px] text-low tnum">置信 {c.confidence.toFixed(2)}{c.created_at ? ` · ${fmtTime(c.created_at)}` : ''}</span>
      </div>
      <Pattern>{c.pattern}</Pattern>
      {c.reason && <p className="mt-2.5 text-[12px] font-light leading-5 text-mid">{c.reason}</p>}
      {c.source_tool && <p className="mt-1 font-mono text-[11px] text-low">来源工具: {c.source_tool}</p>}
      {/* 准入拦截提示:NotInject 防过防御机制触发,展示后端给的误杀样本 */}
      {blocked && (
        <div className="mt-2.5 rounded-md border border-sred/40 bg-sred/5 px-3 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-bold text-sred">
            <span className="h-1.5 w-1.5 rounded-full bg-sred" />准入拦截 · 未合入
          </div>
          <p className="mt-1 text-[11px] font-light leading-5 text-mid">{blocked}</p>
          <p className="mt-0.5 text-[10px] text-low">该规则会误杀正常调用,被 NotInject 准入门拦下;可驳回或缩窄 pattern 后重试。</p>
        </div>
      )}
      <div className="mt-3.5 flex items-center justify-between gap-2.5">
        {done ? (
          <span className={`text-[11px] font-semibold uppercase tracking-label ${done === 'approved' ? 'text-sgreen' : 'text-low'}`}>{done === 'approved' ? '已合入生效' : '已驳回'}</span>
        ) : (
          <>
            <Btn onClick={() => reject.mutate()} disabled={busy} className="py-1.5">驳回</Btn>
            {/* Approve target: 仅此主机 (default) | 全局 */}
            <div className="flex items-center gap-1.5">
              {isStatic && (
                <span className="text-[10px] font-light text-low italic">可考虑全局</span>
              )}
              <div className="flex gap-1">
                <Btn
                  variant="solid"
                  onClick={() => { setBlocked(null); approve.mutate('host') }}
                  disabled={busy}
                  className="py-1.5 text-[10px]"
                >
                  仅此主机
                </Btn>
                <Btn
                  onClick={() => { setBlocked(null); approve.mutate('global') }}
                  disabled={busy}
                  className="py-1.5 text-[10px]"
                >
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
    <div className="well relative border border-line bg-surf2 p-4 pl-5">
      <span className="absolute inset-y-0 left-0 w-[2px] bg-mblue" />
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <span className="inline-flex items-center gap-1.5 border border-line px-2 py-0.5 rounded-pill text-[10px] font-semibold uppercase tracking-eyebrow text-mid">
          <span className="h-1.5 w-1.5 rounded-full bg-sgreen" />生效中
        </span>
        <span className="font-mono text-[11px] text-low">{r.approved_at ? fmtTime(r.approved_at) : ''}</span>
      </div>
      <Pattern>{r.pattern}</Pattern>
      {r.reason && <p className="mt-2.5 text-[12px] font-light leading-5 text-mid">{r.reason}</p>}
      <p className="mt-1 font-mono text-[11px] text-low">{r.id}{r.source_tool ? ` · ${r.source_tool}` : ''}</p>
    </div>
  )
}

/**
 * GlobalActiveRow — renders a global (builtin) rule as read-only with a
 * 「对本机禁用」toggle. When toggled, it writes the updated disabled list
 * back via putHostConfig, preserving the host's existing `added` rules.
 */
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
      const nextDisabled = disabled
        ? allDisabled.filter((id) => id !== r.id)
        : [...allDisabled, r.id]
      return putHostConfig(hostId, {
        rules: { disabled: nextDisabled, added },
      })
    },
    onSuccess: () => {
      toast(disabled ? `已对本机恢复规则 ${r.id}` : `已对本机禁用规则 ${r.id}`, disabled ? 'ok' : 'info')
      qc.invalidateQueries({ queryKey })
    },
    onError: (e: unknown) => toast('操作失败: ' + (e instanceof Error ? e.message : e), 'error'),
  })

  return (
    <div className={`border-b border-line py-2.5 last:border-0 ${disabled ? 'opacity-50' : ''}`} title={r.pattern}>
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-mono text-[11px] font-semibold text-mid">{r.id}</span>
        <button
          onClick={() => toggle.mutate()}
          disabled={toggle.isPending}
          className={`shrink-0 border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-eyebrow transition rounded-pill ${
            disabled
              ? 'border-sgreen/50 text-sgreen hover:bg-sgreen/10'
              : 'border-line text-low hover:border-sred/50 hover:text-sred'
          }`}
        >
          {disabled ? '恢复本机' : '对本机禁用'}
        </button>
      </div>
      <div className="mt-0.5 text-[11px] font-light leading-4 text-low">{r.reason}</div>
    </div>
  )
}

function Empty({ children }: { children: string }) {
  return <div className="border border-line bg-surf1 p-6 text-center text-[11px] font-light leading-6 text-low">{children}</div>
}

export function Rules() {
  const { id = '' } = useParams<{ id: string }>()
  const rulesQueryKey = ['hostRules', id]
  const { data } = useQuery({ queryKey: rulesQueryKey, queryFn: () => getHostRules(id), refetchInterval: 5000 })

  const pending = data?.pending ?? []
  const added = data?.added ?? []
  const globalActive = data?.globalActive ?? []
  const disabledIds = data?.disabled ?? []

  return (
    <div data-testid="page-rules">
      <PageHeader code="Rule Governance" title="规则管理" ref="RULE-GOV">
        受控自学习闭环:Watcher 拦截 RulesEngine 未覆盖的攻击时,会把可下沉的
        <span className="font-medium text-mid"> static </span>
        模式提为候选;管理员批准后合入生效规则,下次同模式被第一关直接拦截(不再耗 LLM)。
      </PageHeader>

      <div className="mb-6">
        <SpecBand cells={[
          { v: pending.length, en: 'Review Queue', cn: '待审核', dot: pending.length ? 'red' : undefined },
          { v: added.length, en: 'Host Added', cn: '本机自学习' },
          { v: globalActive.length, en: 'Global Active', cn: '全局基线' },
          { v: disabledIds.length, en: 'Disabled Here', cn: '本机禁用' },
        ]} />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_360px]">
        {/* Left: review queue + host-added (self-learned) rules */}
        <div className="flex flex-col gap-6">
          <div className="raised border border-line bg-surf1 p-6">
            <SectionHead n={1} en="Review Queue" cn="待审核队列" meta={`${pending.length} Pending`} />
            {pending.length === 0
              ? <Empty>暂无候选规则 — Watcher 提出 static 建议后出现在此</Empty>
              : <div className="flex flex-col gap-3">{pending.map((c) => <CandidateCard key={c.id} c={c} queryKey={rulesQueryKey} />)}</div>}
          </div>
          <div className="raised border border-line bg-surf1 p-6">
            <SectionHead n={2} en="Host Self-Learned Rules" cn="本机自学习规则" meta={`${added.length} Active`} />
            {added.length === 0
              ? <Empty>暂无本机批准的自学习规则</Empty>
              : <div className="flex flex-col gap-3">{added.map((r) => <ActiveCard key={r.id} r={r} />)}</div>}
          </div>
        </div>

        {/* Right rail: global active baseline (read-only + per-host disable toggle) */}
        <div className="raised border border-line bg-surf1 p-6 lg:sticky lg:top-4 lg:self-start">
          <SectionHead n={3} en="Global Baseline" cn="全局基线 · 可对本机禁用" meta={`${globalActive.length}`} />
          {globalActive.length === 0
            ? <Empty>暂无全局规则</Empty>
            : (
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
