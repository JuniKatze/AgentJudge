import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AnimatePresence, motion } from 'motion/react'
import { Link } from 'react-router-dom'
import PageHeader from '../components/PageHeader'
import QueryError from '../components/QueryError'
import Btn from '../components/Btn'
import Icon from '../components/Icon'
import { useDialogFocus } from '../lib/dialog'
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
import type {
  ActiveRule,
  BuiltinRule,
  ManualRuleInput,
  PromotionAdvice,
  RuleCandidate,
  RuleExplanation,
  Severity,
} from '../lib/types'
import { toast } from '../lib/toast-store'
import { useAuth } from '../lib/auth-context'

type Stage = 'builtin' | 'candidate' | 'shadow' | 'active' | 'rejected' | 'retired'
type RuleRow = BuiltinRule | RuleCandidate | ActiveRule

const stages: Array<{ id: Stage; label: string }> = [
  { id: 'builtin', label: '内置规则' },
  { id: 'candidate', label: '候选规则' },
  { id: 'shadow', label: '影子验证' },
  { id: 'active', label: '已生效' },
  { id: 'rejected', label: '已拒绝' },
  { id: 'retired', label: '已停用' },
]

const severityLabel: Record<Severity, string> = {
  low: '低危',
  medium: '中危',
  high: '高危',
  critical: '严重',
}

const actionLabel = { deny: '拦截', inspect: 'Watcher 深度检查' } as const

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

function RuleMeta({ rule }: { rule: RuleRow }) {
  const tool = 'tool_selector' in rule && rule.tool_selector
    ? rule.tool_selector
    : 'source_tool' in rule && rule.source_tool
      ? rule.source_tool
      : '*'
  const severity = rule.severity || 'high'
  const action = rule.action || 'deny'
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-text-secondary">
      <span>工具 {tool === '*' ? '全部' : tool}</span>
      <span>风险 {severityLabel[severity]}</span>
      <span>处置 {actionLabel[action]}</span>
      {'scope_type' in rule && rule.scope_type && <span>范围 {rule.scope_type}{rule.scope_id ? ` · ${rule.scope_id.slice(0, 8)}` : ''}</span>}
      {'origin_group_id' in rule && rule.origin_group_id && <span>来源组 {rule.origin_group_id.slice(0, 8)}</span>}
      {'confidence' in rule && rule.origin !== 'manual' && <span>置信度 {Number(rule.confidence || 0).toFixed(2)}</span>}
      {'shadow_hits' in rule && <span>影子命中 {rule.shadow_hits || 0}</span>}
      {'false_positives' in rule && <span>误报 {rule.false_positives || 0}</span>}
      {'support_count' in rule && Number(rule.support_count) > 1 && <span>支持 ×{rule.support_count}</span>}
    </div>
  )
}

function OriginBadge({ rule, builtin }: { rule: RuleRow; builtin: boolean }) {
  if (builtin) {
    return <span className="rounded border border-accent/25 bg-accent-soft px-1.5 py-0.5 text-[10px] font-semibold text-accent">系统内置</span>
  }
  if ('origin' in rule && rule.origin === 'manual') {
    return (
      <span
        className="rounded border border-border-strong bg-surface-2 px-1.5 py-0.5 text-[10px] font-semibold text-text-secondary"
        title={rule.created_by ? `创建人：${rule.created_by}` : undefined}
      >手动创建</span>
    )
  }
  return <span className="rounded border border-border px-1.5 py-0.5 text-[10px] font-semibold text-text-muted">大模型学习</span>
}

const emptyRule: ManualRuleInput = {
  pattern: '',
  source_tool: '*',
  reason: '',
  group_id: '',
  action: 'deny',
  severity: 'high',
}

function CreateRuleDialog({
  open,
  groups,
  saving,
  onClose,
  onCreate,
}: {
  open: boolean
  groups: Array<{ id: string; name: string }>
  saving: boolean
  onClose: () => void
  onCreate: (input: ManualRuleInput) => void
}) {
  const [form, setForm] = useState<ManualRuleInput>(emptyRule)
  const dialogRef = useRef<HTMLDivElement>(null)
  useDialogFocus(dialogRef, open, onClose, saving)

  useEffect(() => {
    if (!open) {
      setForm(emptyRule)
      return
    }
  }, [open])

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!form.pattern.trim() || !form.reason.trim() || !form.group_id) return
    onCreate({ ...form, source_tool: form.source_tool.trim() || '*' })
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0d1b32]/35 p-4 backdrop-blur-[2px]"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onMouseDown={(event) => event.target === event.currentTarget && !saving && onClose()}
        >
          <motion.div
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            tabIndex={-1}
            aria-labelledby="create-rule-title"
            className="relative w-full max-w-2xl overflow-hidden rounded-xl border border-border-strong bg-surface-1 shadow-[0_28px_80px_rgba(20,45,84,0.22)]"
            initial={{ opacity: 0, y: 14, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.99 }}
            transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-accent to-transparent" />
            <div className="flex items-start justify-between border-b border-border px-6 py-5">
              <div>
                <div className="mb-2 flex items-center gap-2 font-mono text-[9px] font-semibold uppercase tracking-[0.22em] text-accent">
                  <span className="h-px w-6 bg-accent" /> Custom rule
                </div>
                <h2 id="create-rule-title" className="text-lg font-semibold tracking-[-0.02em] text-text">新建自定义规则</h2>
                <p className="mt-1 text-xs leading-5 text-text-secondary">保存后进入待审核阶段，不会立即影响工具调用。</p>
              </div>
              <button
                type="button"
                onClick={onClose}
                disabled={saving}
                aria-label="关闭"
                className="rounded-md p-2 text-text-muted transition-colors hover:bg-surface-2 hover:text-text disabled:opacity-40"
              >
                <Icon name="close" size={15} />
              </button>
            </div>

            <form onSubmit={submit} className="space-y-5 px-6 py-5">
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="space-y-1.5 text-xs font-medium text-text-secondary">
                  <span>验证主机组 <b className="text-signal-red">*</b></span>
                  <select
                    required
                    value={form.group_id}
                    onChange={(event) => setForm({ ...form, group_id: event.target.value })}
                    className="field"
                  >
                    <option value="">请选择主机组</option>
                    {groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
                  </select>
                </label>
                <label className="space-y-1.5 text-xs font-medium text-text-secondary">
                  <span>适用工具</span>
                  <input
                    value={form.source_tool}
                    maxLength={100}
                    onChange={(event) => setForm({ ...form, source_tool: event.target.value })}
                    placeholder="例如 bash；* 表示全部工具"
                    className="field font-mono"
                  />
                </label>
              </div>

              <label className="block space-y-1.5 text-xs font-medium text-text-secondary">
                <span>正则表达式 <b className="text-signal-red">*</b></span>
                <textarea
                  required
                  value={form.pattern}
                  maxLength={1000}
                  rows={4}
                  spellCheck={false}
                  onChange={(event) => setForm({ ...form, pattern: event.target.value })}
                  placeholder={String.raw`例如：curl\s+.+--data`}
                  className="field resize-y font-mono text-xs leading-5"
                />
                <span className="block font-normal text-text-muted">系统会检查表达式语法，并提示与现有规则的范围重叠。</span>
              </label>

              <label className="block space-y-1.5 text-xs font-medium text-text-secondary">
                <span>规则说明 <b className="text-signal-red">*</b></span>
                <input
                  required
                  value={form.reason}
                  maxLength={500}
                  onChange={(event) => setForm({ ...form, reason: event.target.value })}
                  placeholder="说明该模式要识别的操作和风险"
                  className="field"
                />
              </label>

              <div className="grid gap-4 sm:grid-cols-2">
                <label className="space-y-1.5 text-xs font-medium text-text-secondary">
                  <span>风险等级</span>
                  <select
                    value={form.severity}
                    onChange={(event) => setForm({ ...form, severity: event.target.value as Severity })}
                    className="field"
                  >
                    <option value="critical">严重</option>
                    <option value="high">高危</option>
                    <option value="medium">中危</option>
                    <option value="low">低危</option>
                  </select>
                </label>
                <fieldset className="space-y-1.5">
                  <legend className="text-xs font-medium text-text-secondary">生效后的处置</legend>
                  <div className="grid grid-cols-2 gap-2">
                    {(['deny', 'inspect'] as const).map((action) => (
                      <button
                        key={action}
                        type="button"
                        onClick={() => setForm({ ...form, action })}
                        className={`rounded-md border px-3 py-2.5 text-xs font-medium transition-all ${
                          form.action === action
                            ? 'border-accent bg-accent-soft text-accent shadow-[inset_0_0_0_1px_rgba(36,107,253,0.08)]'
                            : 'border-border bg-surface-1 text-text-secondary hover:border-border-strong'
                        }`}
                      >{actionLabel[action]}</button>
                    ))}
                  </div>
                </fieldset>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
                <div className="flex items-center gap-2 text-[11px] text-text-muted">
                  <Icon name="shield" size={14} className="text-accent" />
                  候选 → 影子验证 → 人工确认生效
                </div>
                <div className="flex gap-2">
                  <Btn onClick={onClose} variant="ghost" disabled={saving}>取消</Btn>
                  <button
                    type="submit"
                    disabled={saving || !form.pattern.trim() || !form.reason.trim() || !form.group_id}
                    className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-md border border-accent bg-accent px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <Icon name={saving ? 'clock' : 'plus'} size={15} />
                    {saving ? '正在保存' : '保存为候选规则'}
                  </button>
                </div>
              </div>
            </form>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}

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

  const rows = useMemo<RuleRow[]>(() => data?.[stage] || [], [data, stage])

  return (
    <div className="p-5 md:p-7" data-testid="page-rule-governance">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <PageHeader
          title="规则学习与治理"
          meta={(
            <span className="inline-flex flex-wrap items-center gap-1.5 font-mono text-[10px] tracking-wide">
              <span className="font-semibold text-accent">LLM ANALYSIS</span>
              <span>运行事件</span><span>→</span><span>候选规则</span><span>→</span><span>影子验证</span><span>→</span><span>人工生效</span>
            </span>
          )}
        >
          大模型分析智能体运行中的高风险工具调用，并在行为模式能够用静态规则表达时生成候选规则。规则经过验证和人工审核后，才会加入运行时检测；这里也统一管理系统内置规则和管理员创建的规则。
        </PageHeader>
        <div className="flex items-center gap-2">
          <Link to="/governance/trial" className="inline-flex min-h-[38px] items-center gap-2 rounded-md border border-border bg-card px-4 py-2 text-[13px] font-medium text-text-secondary hover:border-primary hover:text-primary"><Icon name="bolt" size={14} />策略试运行</Link>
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
              className={`rounded-md px-3 py-2 text-xs font-semibold transition-colors ${
                stage === item.id ? 'bg-accent-soft text-accent' : 'text-text-secondary hover:bg-surface-1 hover:text-text'
              }`}
            >
              {item.label}
              <span className="ml-2 font-mono text-[10px] text-text-muted">{data?.[item.id]?.length || 0}</span>
            </button>
          ))}
        </div>
        {stage === 'builtin' ? (
          <span className="flex items-center gap-2 px-2 text-[11px] font-medium text-text-muted">
            <Icon name="lock" size={13} /> 全局安全基线
          </span>
        ) : (
          <select
            value={groupId}
            onChange={(event) => setGroupId(event.target.value)}
            className="rounded-lg border border-border bg-surface-1 px-3 py-2 text-xs"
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
            <p className="text-xs font-semibold text-text">系统内置规则是运行时静态检测的基础规则</p>
            <p className="mt-0.5 text-[11px] leading-5 text-text-secondary">这里可以查看实际使用的匹配条件。内置规则随程序版本维护；管理员新增的规则会进入“候选规则”。</p>
          </div>
        </div>
      )}

      <div className="divide-y divide-border border-y border-border">
        {rows.map((rule) => {
          const builtin = stage === 'builtin'
          const manual = 'origin' in rule && rule.origin === 'manual'
          const title = builtin
            ? rule.id
            : 'name' in rule && rule.name
              ? rule.name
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
                  <h3 className="font-mono text-[13px] font-semibold text-text">{title}</h3>
                  <OriginBadge rule={rule} builtin={builtin} />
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
                {builtin && <span className="flex items-center gap-1.5 text-[11px] text-text-muted"><Icon name="lock" size={12} />基线只读</span>}
                {!builtin && !canAdmin && <span className="flex items-center text-[11px] text-text-muted">只读</span>}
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
