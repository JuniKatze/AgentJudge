import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { motion } from 'motion/react'
import { Link } from 'react-router-dom'
import PageHeader from '../components/PageHeader'
import QueryError from '../components/QueryError'
import Btn from '../components/Btn'
import Icon from '../components/Icon'
import {
  approveCandidate,
  createRuleCandidate,
  getGroups,
  getRules,
  markFalsePositive,
  rejectCandidate,
  retireRule,
  startShadow,
} from '../lib/api'
import { toast } from '../lib/toast-store'
import { useAuth } from '../lib/auth-context'
import {
  AdviceBadge,
  EvidenceLines,
  OriginBadge,
  PatternExplanation,
  RuleMeta,
  type PromotionAdvice,
  type RuleExplanation,
} from '../components/rules/rule-meta'
import { pick, type RuleRow } from '../components/rules/rule-shared'
import { CreateRuleDialog } from '../components/rules/create-rule-dialog'

type Stage = 'builtin' | 'candidate' | 'shadow' | 'active' | 'rejected' | 'retired'

const stages: Array<{ id: Stage; label: string }> = [
  { id: 'builtin', label: '内置规则' },
  { id: 'candidate', label: '候选规则' },
  { id: 'shadow', label: '影子验证' },
  { id: 'active', label: '已生效' },
  { id: 'rejected', label: '已拒绝' },
  { id: 'retired', label: '已停用' },
]

export default function RuleGovernance() {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const canAdmin = !user?.role || user.role === 'admin'
  const [stage, setStage] = useState<Stage>('builtin')
  const [groupId, setGroupId] = useState('')
  const [createOpen, setCreateOpen] = useState(false)
  const groupsQuery = useQuery({ queryKey: ['groups'], queryFn: getGroups })
  const rulesQuery = useQuery({
    queryKey: ['rules', groupId],
    queryFn: () => getRules(groupId || undefined),
    refetchInterval: 15_000,
  })
  const groups = groupsQuery.data || []
  const data = rulesQuery.data

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['rules'] })
  const create = useMutation({
    mutationFn: createRuleCandidate,
    onSuccess: async (rule) => {
      await invalidate()
      setCreateOpen(false)
      setGroupId(rule.origin_group_id || '')
      setStage('candidate')
      toast('自定义规则已保存，正在等待审核', 'ok')
    },
    onError: (error) => toast(error instanceof Error ? error.message : '创建规则失败', 'error'),
  })
  const shadow = useMutation({
    mutationFn: (id: string) => startShadow(id, groupId),
    onSuccess: async (rule) => {
      await invalidate()
      setStage('shadow')
      const target = rule.suggested_scope_id || rule.origin_group_id
      if (target) setGroupId(target)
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
        ? ({ promote: '建议晋升', observe: '继续观察', reject: '建议拒绝' } as const)[String(advice.recommendation) as 'promote' | 'observe' | 'reject']
        : ''
      let message = '规则已生效'
      if (advice) message += ` · ${adviceLabel}（${Math.round(Number(advice.score) || 0)}分）`
      if (replay?.status === 'ok' && (replay.sampled ?? 0) > 0) {
        const percent = Math.round((replay.ratio || 0) * 100)
        const sampled = replay.sampled ?? 0
        const matched = replay.matched ?? 0
        message += matched > 0
          ? ` · 历史回放命中 ${matched}/${sampled}（${percent}%）`
          : ` · 历史回放 ${sampled} 条样本无命中`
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

  const rows = useMemo<RuleRow[]>(() => data?.[stage] || [], [data, stage])

  return (
    <div className="p-6 md:p-8" data-testid="page-rule-governance">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <PageHeader
          title="规则学习与治理"
          meta={(
            <span className="inline-flex flex-wrap items-center gap-1.5 font-mono text-[14px] tracking-wide">
              <span className="font-semibold text-accent">LLM ANALYSIS</span>
              <span>运行事件</span><span>→</span><span>候选规则</span><span>→</span><span>影子验证</span><span>→</span><span>人工生效</span>
            </span>
          )}
        >
          大模型分析智能体运行中的高风险工具调用，并在行为模式能够用静态规则表达时生成候选规则。规则经过验证和人工审核后，才会加入运行时检测；这里也统一管理系统内置规则和管理员创建的规则。
        </PageHeader>
        <div className="flex items-center gap-2">
          <Link to="/governance/trial" className="inline-flex min-h-[38px] items-center gap-2 rounded-md border border-border bg-card px-4 py-2 text-[16px] font-medium text-text-secondary hover:border-primary hover:text-primary"><Icon name="bolt" size={14} />策略试运行</Link>
          {canAdmin && <Btn variant="solid" icon="plus" onClick={() => setCreateOpen(true)}>新建规则</Btn>}
        </div>
      </div>

      {(groupsQuery.isError || rulesQuery.isError) && (
        <QueryError
          message="规则或主机组加载失败，当前列表不代表运行时真实状态。"
          retry={() => { void groupsQuery.refetch(); void rulesQuery.refetch() }}
        />
      )}

      <div className="mb-6 flex flex-wrap items-center justify-between gap-3 border-y border-border py-3">
        <div className="flex flex-wrap gap-1">
          {stages.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setStage(item.id)}
              className={`rounded-md px-3.5 py-2.5 text-sm font-semibold transition-colors ${
                stage === item.id ? 'bg-accent-soft text-accent' : 'text-text-secondary hover:bg-surface-1 hover:text-text'
              }`}
            >
              {item.label}
              <span className="ml-2 font-mono text-[14px] text-text-muted">{data?.[item.id]?.length || 0}</span>
            </button>
          ))}
        </div>
        {stage === 'builtin' ? (
          <span className="flex items-center gap-2 px-2 text-[14px] font-medium text-text-muted">
            <Icon name="lock" size={13} /> 全局安全基线
          </span>
        ) : (
          <select
            value={groupId}
            onChange={(event) => setGroupId(event.target.value)}
            className="rounded-lg border border-border bg-surface-1 px-3 py-2.5 text-sm"
          >
            <option value="">全部主机组</option>
            {groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
          </select>
        )}
      </div>

      {stage === 'builtin' && (
        <div className="mb-3 flex items-start gap-3 rounded-lg border border-accent/20 bg-accent-soft/55 px-4 py-3">
          <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-accent/20 bg-surface-1 text-accent">
            <Icon name="shield" size={15} />
          </div>
          <div>
            <p className="text-sm font-semibold text-text">系统内置规则是运行时静态检测的基础规则</p>
            <p className="mt-0.5 text-[14px] leading-5 text-text-secondary">这里可以查看实际使用的匹配条件。内置规则随程序版本维护；管理员新增的规则会进入“候选规则”。</p>
          </div>
        </div>
      )}

      <div className="divide-y divide-border border-y border-border">
        {rows.map((rule) => {
          const builtin = stage === 'builtin'
          const manual = pick(rule, 'origin') === 'manual'
          const name = pick(rule, 'name')
          const title = builtin
            ? String(rule.id)
            : typeof name === 'string' && name
              ? name
              : `${manual ? '自定义规则' : '学习规则'} #${rule.id}`
          return (
            <motion.article
              key={`${stage}-${rule.id}`}
              layout="position"
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              className="relative grid gap-4 py-5 pl-3 transition-colors before:absolute before:bottom-4 before:left-0 before:top-4 before:w-px before:bg-border hover:bg-surface-1/45 hover:before:bg-accent/45 lg:grid-cols-[1fr_auto] lg:items-center lg:pr-3"
            >
              <div className="min-w-0">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <span className={`h-2 w-2 rounded-full ${
                    stage === 'active'
                      ? 'bg-signal-green'
                      : stage === 'shadow'
                        ? 'bg-signal-amber animate-dot-pulse'
                        : stage === 'builtin'
                          ? 'bg-accent'
                          : 'bg-text-muted'
                  }`} />
                  <h3 className="font-mono text-[16px] font-semibold text-text">{title}</h3>
                  <OriginBadge rule={rule} builtin={builtin} />
                  {!!pick(rule, 'mandatory') && (
                    <span className="rounded border border-signal-red/30 px-1.5 py-0.5 text-[14px] font-semibold text-signal-red">强制</span>
                  )}
                  {!!pick(rule, 'advice') && <AdviceBadge advice={pick(rule, 'advice') as unknown as PromotionAdvice} />}
                </div>
                <code className="block overflow-x-auto font-mono text-xs leading-6 text-accent">{rule.pattern}</code>
                <p className="mt-1 text-xs leading-5 text-text-secondary">{String(pick(rule, 'reason') ?? '暂无说明')}</p>
                <div className="mt-2"><RuleMeta rule={rule} /></div>
                {!!pick(rule, 'evidence') && <EvidenceLines evidence={pick(rule, 'evidence') as Record<string, unknown>[] | undefined} />}
                {!!pick(rule, 'explanation') && <PatternExplanation explanation={pick(rule, 'explanation') as unknown as RuleExplanation} />}
              </div>

              <div className="flex flex-wrap gap-2 lg:justify-end">
                {builtin && <span className="flex items-center gap-1.5 text-[14px] text-text-muted"><Icon name="lock" size={12} />基线只读</span>}
                {!builtin && !canAdmin && <span className="flex items-center text-[14px] text-text-muted">只读</span>}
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
                {canAdmin && stage === 'active' && <Btn size="sm" onClick={() => retire.mutate(rule.id)}>停用</Btn>}
              </div>
            </motion.article>
          )
        })}
        {!rows.length && <div className="py-16 text-center text-sm text-text-secondary">当前阶段没有规则</div>}
      </div>

      <CreateRuleDialog
        open={createOpen}
        groups={groups}
        saving={create.isPending}
        onClose={() => setCreateOpen(false)}
        onCreate={(input) => create.mutate(input)}
      />
    </div>
  )
}
