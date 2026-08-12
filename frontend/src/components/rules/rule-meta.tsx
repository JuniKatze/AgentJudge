import { useState } from 'react'
import type { Severity } from '../../lib/types'
import { severityLabel, actionLabel } from './constants'
import { pick, type RuleRow } from './rule-shared'

export type { RuleRow } from './rule-shared'

// 候选行 advice/explanation 是生成契约里的自由 dict；这里给出页面视图模型，
// 只描述本组件消费的字段，不复制整份 API 响应类型。
export interface PromotionAdvice {
  recommendation: 'promote' | 'observe' | 'reject'
  score: number
  reasons: string[]
}

export interface RuleExplanation {
  summary: string
  targets: string[]
  matched_shape: string
  risk_factors: string[]
  warnings: string[]
  evidence_notes: string[]
  advice: { recommendation: string; label: string; score: number }
}

const adviceMeta: Record<PromotionAdvice['recommendation'], { label: string; className: string }> = {
  promote: { label: '建议晋升', className: 'border-signal-green/40 text-signal-green' },
  observe: { label: '继续观察', className: 'border-signal-amber/40 text-signal-amber' },
  reject: { label: '建议拒绝', className: 'border-signal-red/40 text-signal-red' },
}

export function AdviceBadge({ advice }: { advice: PromotionAdvice }) {
  const meta = adviceMeta[advice.recommendation] || adviceMeta.observe
  return (
    <span
      className={`rounded border px-1.5 py-0.5 text-[12px] font-semibold ${meta.className}`}
      title={advice.reasons.join('\n')}
    >
      {meta.label} · {Math.round(advice.score)}分
    </span>
  )
}

export function EvidenceLines({ evidence }: { evidence?: Array<Record<string, unknown>> }) {
  if (!evidence?.length) return null
  const conflicts = evidence
    .filter((entry) => entry.type === 'conflict_warning')
    .flatMap((entry) => (Array.isArray(entry.warnings) ? (entry.warnings as string[]) : []))
  const feedback = evidence.filter((entry) => entry.type === 'false_positive_feedback')
  if (!conflicts.length && !feedback.length) return null
  return (
    <div className="mt-2 space-y-1">
      {conflicts.map((warning, index) => (
        <div key={`conflict-${index}`} className="text-[13px] leading-5 text-signal-amber">
          ⚠ {warning}
        </div>
      ))}
      {feedback.map((entry, index) => (
        <div key={`feedback-${index}`} className="text-[13px] leading-5 text-signal-red">
          误报反馈：{String(entry.note || '').trim() || '操作员标记'}
          {entry.toolCallId ? ` · ${String(entry.toolCallId).slice(0, 12)}` : ''}
        </div>
      ))}
    </div>
  )
}

export function PatternExplanation({ explanation }: { explanation: RuleExplanation }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-2">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        className="inline-flex items-center gap-1 rounded border border-border px-2 py-1 text-[13px] font-medium text-text-secondary transition-colors hover:border-accent/40 hover:text-accent"
      >
        {open ? '收起' : '查看'}规则解释
      </button>
      {open && (
        <div className="mt-2 space-y-1.5 rounded-lg border border-border bg-surface-1 p-3 text-xs leading-5">
          <p className="text-text">{explanation.summary}</p>
          {explanation.matched_shape && (
            <p className="font-mono text-[13px] text-text-secondary">命令形态 ≈ {explanation.matched_shape}</p>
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

export function RuleMeta({ rule }: { rule: RuleRow }) {
  const tool = typeof pick(rule, 'tool_selector') === 'string'
    ? String(pick(rule, 'tool_selector'))
    : typeof pick(rule, 'source_tool') === 'string'
      ? String(pick(rule, 'source_tool'))
      : '*'
  const severity = (rule.severity || 'high') as Severity
  const action = (rule.action || 'deny') as 'deny' | 'inspect'
  const scopeType = pick(rule, 'scope_type')
  const scopeId = pick(rule, 'scope_id')
  const originGroup = pick(rule, 'origin_group_id')
  const origin = pick(rule, 'origin')
  const confidence = pick(rule, 'confidence')
  const shadowHits = pick(rule, 'shadow_hits')
  const falsePositives = pick(rule, 'false_positives')
  const supportCount = pick(rule, 'support_count')
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-text-secondary">
      <span>工具 {tool === '*' ? '全部' : tool}</span>
      <span>风险 {severityLabel[severity]}</span>
      <span>处置 {actionLabel[action]}</span>
      {!!scopeType && <span>范围 {String(scopeType)}{scopeId ? ` · ${String(scopeId).slice(0, 8)}` : ''}</span>}
      {!!originGroup && <span>来源组 {String(originGroup).slice(0, 8)}</span>}
      {origin !== 'manual' && confidence != null && <span>置信度 {Number(confidence).toFixed(2)}</span>}
      {shadowHits != null && <span>影子命中 {Number(shadowHits)}</span>}
      {falsePositives != null && <span>误报 {Number(falsePositives)}</span>}
      {supportCount != null && Number(supportCount) > 1 && <span>支持 ×{Number(supportCount)}</span>}
    </div>
  )
}

export function OriginBadge({ rule, builtin }: { rule: RuleRow; builtin: boolean }) {
  if (builtin) {
    return <span className="rounded border border-accent/25 bg-accent-soft px-1.5 py-0.5 text-[12px] font-semibold text-accent">系统内置</span>
  }
  const origin = pick(rule, 'origin')
  const createdBy = pick(rule, 'created_by')
  if (origin === 'manual') {
    return (
      <span
        className="rounded border border-border-strong bg-surface-2 px-1.5 py-0.5 text-[12px] font-semibold text-text-secondary"
        title={createdBy ? `创建人：${String(createdBy)}` : undefined}
      >手动创建</span>
    )
  }
  return <span className="rounded border border-border px-1.5 py-0.5 text-[12px] font-semibold text-text-muted">大模型学习</span>
}
