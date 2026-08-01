import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import Btn from '../components/Btn'
import {
  approveCandidate,
  getGroups,
  getRules,
  markFalsePositive,
  rejectCandidate,
  retireRule,
  startShadow,
} from '../lib/api'
import type { ActiveRule, PromotionAdvice, RuleCandidate, RuleExplanation } from '../lib/types'
import { toast } from '../lib/toast-store'
import { useAuth } from '../lib/auth-context'

type Stage = 'candidate' | 'shadow' | 'active' | 'rejected' | 'retired'

const stages: Array<{ id: Stage; label: string }> = [
  { id: 'candidate', label: '候选' },
  { id: 'shadow', label: '影子验证' },
  { id: 'active', label: '已生效' },
  { id: 'rejected', label: '已拒绝' },
  { id: 'retired', label: '已退役' },
]

const adviceMeta: Record<PromotionAdvice['recommendation'], { label: string; className: string }> = {
  promote: { label: '建议晋升', className: 'border-signal-green/40 text-signal-green' },
  observe: { label: '继续观察', className: 'border-signal-amber/40 text-signal-amber' },
  reject: { label: '建议拒绝', className: 'border-signal-red/40 text-signal-red' },
}

function AdviceBadge({ advice }: { advice: PromotionAdvice }) {
  const meta = adviceMeta[advice.recommendation] || adviceMeta.observe
  return (
    <span
      className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${meta.className}`}
      title={advice.reasons.join('\n')}
    >
      {meta.label} · {Math.round(advice.score)}分
    </span>
  )
}

function EvidenceLines({ evidence }: { evidence?: Array<Record<string, unknown>> }) {
  if (!evidence?.length) return null
  const conflicts = evidence
    .filter((entry) => entry.type === 'conflict_warning')
    .flatMap((entry) => (Array.isArray(entry.warnings) ? (entry.warnings as string[]) : []))
  const feedback = evidence.filter((entry) => entry.type === 'false_positive_feedback')
  if (!conflicts.length && !feedback.length) return null
  return (
    <div className="mt-2 space-y-1">
      {conflicts.map((warning, index) => (
        <div key={`conflict-${index}`} className="text-[11px] leading-5 text-signal-amber">
          ⚠ {warning}
        </div>
      ))}
      {feedback.map((entry, index) => (
        <div key={`feedback-${index}`} className="text-[11px] leading-5 text-signal-red">
          误报反馈：{String(entry.note || '').trim() || '操作员标记'}
          {entry.toolCallId ? ` · ${String(entry.toolCallId).slice(0, 12)}` : ''}
        </div>
      ))}
    </div>
  )
}

function PatternExplanation({ explanation }: { explanation: RuleExplanation }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-2">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[11px] font-medium text-text-secondary transition-colors hover:border-accent/40 hover:text-accent"
      >
        {open ? '收起' : '查看'}规则解释
      </button>
      {open && (
        <div className="mt-2 space-y-1.5 rounded-lg border border-border bg-surface-1 p-3 text-xs leading-5">
          <p className="text-text">{explanation.summary}</p>
          {explanation.matched_shape && (
            <p className="font-mono text-[11px] text-text-secondary">命令形态 ≈ {explanation.matched_shape}</p>
          )}
          {explanation.targets.length > 0 && (
            <p className="text-text-secondary">针对：{explanation.targets.join('、')}</p>
          )}
          {explanation.risk_factors.map((risk, index) => (
            <p key={`risk-${index}`} className="text-signal-amber">风险：{risk}</p>
          ))}
          {explanation.warnings.map((warning, index) => (
            <p key={`warn-${index}`} className="text-signal-amber">⚠ {warning}</p>
          ))}
          {explanation.evidence_notes.map((note, index) => (
            <p key={`note-${index}`} className="text-text-muted">依据：{note}</p>
          ))}
          <p className="text-accent">
            治理建议：{explanation.advice.label}（{Math.round(explanation.advice.score)} 分）
          </p>
        </div>
      )}
    </div>
  )
}

function RuleMeta({ rule }: { rule: RuleCandidate | ActiveRule }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-text-secondary">
      {'scope_type' in rule && rule.scope_type && <span>范围 {rule.scope_type}{rule.scope_id ? ` · ${rule.scope_id.slice(0, 8)}` : ''}</span>}
      {'origin_group_id' in rule && rule.origin_group_id && <span>来源组 {rule.origin_group_id.slice(0, 8)}</span>}
      <span>置信度 {Number(rule.confidence || 0).toFixed(2)}</span>
      {'shadow_hits' in rule && <span>影子命中 {rule.shadow_hits || 0}</span>}
      {'false_positives' in rule && <span>误报 {rule.false_positives || 0}</span>}
      {'support_count' in rule && Number(rule.support_count) > 1 && <span>支持 ×{rule.support_count}</span>}
    </div>
  )
}

export default function RuleGovernance() {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const canAdmin = !user?.role || user.role === 'admin'
  const [stage, setStage] = useState<Stage>('candidate')
  const [groupId, setGroupId] = useState('')
  const { data: groups = [] } = useQuery({ queryKey: ['groups'], queryFn: getGroups })
  const { data } = useQuery({
    queryKey: ['rules', groupId],
    queryFn: () => getRules(groupId || undefined),
    refetchInterval: 5000,
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['rules'] })
  const shadow = useMutation({
    mutationFn: (id: string) => startShadow(id, groupId),
    onSuccess: async (rule) => {
      await invalidate()
      setStage('shadow')
      const target = rule.suggested_scope_id || rule.origin_group_id
      const groupName = groups.find((group) => group.id === target)?.name || target
      toast(`已进入影子验证${groupName ? ` · ${groupName}` : ''}；只记录命中，不改变裁决`, 'ok')
    },
    onError: (error) => toast(error instanceof Error ? error.message : '进入影子验证失败', 'error'),
  })
  const activate = useMutation({
    mutationFn: ({ id, global }: { id: string; global: boolean }) =>
      approveCandidate(id, global ? 'global' : 'group', global ? '' : groupId),
    onSuccess: async (rule) => {
      await invalidate()
      const advice = rule.advice
      const replay = rule.replay
      const adviceLabel = advice
        ? ({ promote: '建议晋升', observe: '继续观察', reject: '建议拒绝' } as const)[advice.recommendation]
        : ''
      let message = '规则已生效'
      if (advice) message += ` · ${adviceLabel}（${Math.round(advice.score)}分）`
      if (replay?.status === 'ok' && replay.sampled > 0) {
        const percent = Math.round((replay.ratio || 0) * 100)
        message += replay.matched > 0
          ? ` · 历史回放命中 ${replay.matched}/${replay.sampled}（${percent}%）`
          : ` · 历史回放 ${replay.sampled} 条样本无命中`
      }
      toast(message, 'ok')
    },
  })
  const reject = useMutation({ mutationFn: rejectCandidate, onSuccess: invalidate })
  const retire = useMutation({ mutationFn: retireRule, onSuccess: invalidate })
  const falsePositive = useMutation({
    mutationFn: (id: string) => markFalsePositive(id),
    onSuccess: async (rule) => {
      await invalidate()
      setStage('shadow')
      toast(`已记录误报反馈（累计 ${rule.false_positives || 1} 次）`, 'ok')
    },
    onError: (error) => toast(error instanceof Error ? error.message : '记录误报反馈失败', 'error'),
  })

  const rows = useMemo<(RuleCandidate | ActiveRule)[]>(() => data?.[stage] || [], [data, stage])

  return (
    <div className="p-5 md:p-7" data-testid="page-rule-governance">
      <PageHeader title="规则自学习">
        审核候选规则，并管理验证、生效与退役。
      </PageHeader>

      <div className="mb-6 flex flex-wrap items-center justify-between gap-3 border-y border-border py-3">
        <div className="flex flex-wrap gap-1">
          {stages.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setStage(item.id)}
              className={`rounded-md px-3 py-2 text-xs font-semibold transition-colors ${
                stage === item.id ? 'bg-accent-soft text-accent' : 'text-text-secondary hover:bg-surface-1 hover:text-text'
              }`}
            >
              {item.label}
              <span className="ml-2 font-mono text-[10px] text-text-muted">{data?.[item.id]?.length || 0}</span>
            </button>
          ))}
        </div>
        <select
          value={groupId}
          onChange={(event) => setGroupId(event.target.value)}
          className="rounded-lg border border-border bg-surface-1 px-3 py-2 text-xs"
        >
          <option value="">全部主机组</option>
          {groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
        </select>
      </div>

      <div className="divide-y divide-border border-y border-border">
        {rows.map((rule) => (
          <article key={`${stage}-${rule.id}`} className="grid gap-4 py-5 lg:grid-cols-[1fr_auto] lg:items-center">
            <div className="min-w-0">
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <span className={`h-2 w-2 rounded-full ${
                  stage === 'active' ? 'bg-signal-green' : stage === 'shadow' ? 'bg-signal-amber animate-dot-pulse' : 'bg-text-muted'
                }`} />
                <h3 className="text-sm font-semibold text-text">
                  {'name' in rule && rule.name ? rule.name : `候选规则 #${rule.id}`}
                </h3>
                {'mandatory' in rule && rule.mandatory && (
                  <span className="rounded border border-signal-red/30 px-1.5 py-0.5 text-[10px] font-semibold text-signal-red">强制</span>
                )}
                {'advice' in rule && rule.advice && <AdviceBadge advice={rule.advice} />}
              </div>
              <code className="block overflow-x-auto font-mono text-xs leading-6 text-accent">{rule.pattern}</code>
              <p className="mt-1 text-xs leading-5 text-text-secondary">{rule.reason || '暂无说明'}</p>
              <div className="mt-2"><RuleMeta rule={rule} /></div>
              {'evidence' in rule && <EvidenceLines evidence={rule.evidence} />}
              {'explanation' in rule && rule.explanation && <PatternExplanation explanation={rule.explanation} />}
            </div>

            <div className="flex flex-wrap gap-2 lg:justify-end">
              {!canAdmin && <span className="flex items-center text-[11px] text-text-muted">只读</span>}
              {canAdmin && stage === 'candidate' && (
                <>
                  <Btn
                    size="sm"
                    onClick={() => shadow.mutate(rule.id)}
                    disabled={shadow.isPending || (!groupId && !('origin_group_id' in rule && rule.origin_group_id))}
                  >{shadow.isPending && shadow.variables === rule.id ? '处理中' : '进入影子'}</Btn>
                  <Btn size="sm" variant="ghost" onClick={() => reject.mutate(rule.id)}>拒绝</Btn>
                </>
              )}
              {canAdmin && stage === 'shadow' && (
                <>
                  <Btn size="sm" variant="ghost" onClick={() => falsePositive.mutate(rule.id)} disabled={falsePositive.isPending && falsePositive.variables === rule.id}>
                    {falsePositive.isPending && falsePositive.variables === rule.id ? '记录中' : '误报'}
                  </Btn>
                  <Btn size="sm" variant="solid" onClick={() => activate.mutate({ id: rule.id, global: false })} disabled={!groupId}>组内生效</Btn>
                  <Btn size="sm" onClick={() => activate.mutate({ id: rule.id, global: true })}>晋升全局</Btn>
                  <Btn size="sm" variant="ghost" onClick={() => reject.mutate(rule.id)}>拒绝</Btn>
                </>
              )}
              {canAdmin && stage === 'active' && <Btn size="sm" onClick={() => retire.mutate(rule.id)}>退役</Btn>}
            </div>
          </article>
        ))}
        {!rows.length && <div className="py-16 text-center text-sm text-text-secondary">当前阶段没有规则</div>}
      </div>
    </div>
  )
}
