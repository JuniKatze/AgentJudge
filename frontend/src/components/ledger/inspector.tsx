import { Link } from 'react-router-dom'
import Icon from '../Icon'
import { object, formatTime, severity, command, group, actor, source, priorityLabel, type EventItem, type ToolEvent } from './shared'
import { DecisionBadge, ReviewBadge, Risk } from './badges'
import type { LedgerReview as ReviewItem } from '../../lib/api-generated'
import { toast } from '../../lib/toast-store'

function InspectorSection({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="border-b border-border px-4 py-4"><h3 className="mb-3 text-[13px] font-semibold text-text">{title}</h3>{children}</section>
}

function DetailRows({ rows }: { rows: Array<[string, React.ReactNode]> }) {
  return <dl className="grid grid-cols-[70px_minmax(0,1fr)] gap-x-3 gap-y-2 text-[11px]">{rows.map(([label, value]) => <div className="contents" key={label}><dt className="text-text-muted">{label}</dt><dd className="min-w-0 break-words text-text-secondary">{value}</dd></div>)}</dl>
}

export function Inspector({ item, review, canResolve, onReview, onClose }: { item?: EventItem; review?: ReviewItem; canResolve: boolean; onReview: (review: ReviewItem) => void; onClose: () => void }) {
  if (!item) return <div className="p-5"><div className="flex items-center justify-between"><h2 className="font-semibold">事件详情</h2><button type="button" onClick={onClose} className="text-primary">收起</button></div><p className="mt-10 text-center text-xs text-text-muted">选择事件查看详情</p></div>
  const args = item.kind === 'tool' ? object(item.params) : {}
  const level = severity(item)
  const ruleId = item.kind === 'tool' ? item.violation?.rule || item.rule?.id || item.ruleHit || '' : ''
  const isPendingReview = review?.state === 'pending'
  return <div className="min-h-full pb-20">
    <div className="sticky top-0 z-10 flex h-14 items-center justify-between border-b border-border bg-card px-4"><h2 className="font-semibold">事件详情</h2><button type="button" onClick={onClose} className="text-xs text-primary">收起</button></div>
    <div className="border-b border-border px-4 py-3"><div className="flex flex-wrap items-center gap-2"><Risk level={level} /><span className="h-4 w-px bg-border" /><DecisionBadge item={item} /><ReviewBadge item={item} review={review} /></div></div>
    <InspectorSection title="事件概览"><DetailRows rows={[[ '发生时间', formatTime(item.timestamp) ], ['事件类型', item.kind === 'tool' ? `工具调用 · ${item.toolName}` : '模型调用'], ['事件 ID', item.kind === 'tool' ? item.toolCallId : item.runId], ['会话 ID', item.sessionId || '—'], ['主机', item.hostName || item.hostId || '—'], ['主机组', group(item)], ['发起人', actor(item)], ['命令 / 工具', command(item)], ['工作目录', item.kind === 'tool' ? String(args.cwd || args.path || '—') : '—']]}/></InspectorSection>
    {item.kind === 'tool' && <InspectorSection title="自动决策链"><DecisionTimeline item={item} ruleId={ruleId} /></InspectorSection>}
    {item.kind === 'tool' && <InspectorSection title="证据与上下文"><DetailRows rows={[[ '判定理由', item.analysis?.reasoning || item.analysis?.reason || item.decisionReason || '未记录理由' ], ['置信度', item.analysis?.confidence != null ? `${Math.round(item.analysis.confidence * 100)}%` : '—'], ['裁决来源', source(item)], ['策略配置', item.configVersion || (item.rule?.version != null ? `${item.rule.id} · v${item.rule.version}` : '—')], ['处理耗时', item.durationMs != null ? `${item.durationMs} ms` : '—'], ['复核优先级', priorityLabel(item.reviewPriority || item.analysis?.reviewPriority)], ['会话关联', item.sessionReliable === true ? '可靠' : item.sessionReliable === false ? '回退关联' : item.sessionSource || '—'], ['Pointer 应用', item.deliveryApplied === true ? '已确认应用' : item.deliveryAcknowledged === true ? '已确认未应用' : item.deliveryAcknowledged === false ? '未收到确认' : '—']]}/></InspectorSection>}
    {review && <InspectorSection title={review.state === 'pending' ? '人工复核' : '复核记录'}><DetailRows rows={[[ '状态', review.state === 'pending' ? '待复核' : '已复核' ], ['目标时限', review.state === 'pending' ? priorityLabel(review.priority) : '已完成'], ['系统结论', review.decision === 'allow' ? '放行' : '阻断'], ['复核结论', review.resolution ? ({ confirmed: '确认系统判断', rejected: '不认同，应该更严格', false_positive: '误报，系统判断过严', suggest_rule: '建议沉淀为规则' } as Record<string, string>)[review.resolution] || review.resolution : '—'], ['复核人', review.resolved_by || '—'], ['复核时间', review.resolved_at ? formatTime(review.resolved_at) : '—'], ['备注', review.note || '—']]}/></InspectorSection>}
    <InspectorSection title="关联记录"><div className="space-y-2 text-xs">{item.sessionId ? <Link to={`/sessions/${encodeURIComponent(item.sessionId)}`} className="flex items-center justify-between rounded-md border border-border px-3 py-2 text-text-secondary hover:border-primary hover:text-primary"><span>查看完整会话</span><Icon name="chevron-right" size={11} /></Link> : <p className="text-text-muted">该事件没有可靠的会话关联</p>}{ruleId && <Link to="/governance/rules" className="flex items-center justify-between rounded-md border border-border px-3 py-2 text-text-secondary hover:border-primary hover:text-primary"><span>查看匹配规则 · {ruleId}</span><Icon name="chevron-right" size={11} /></Link>}</div></InspectorSection>
    <div className="sticky bottom-0 flex gap-2 border-t border-border bg-card p-4">{isPendingReview && canResolve ? <button type="button" onClick={() => onReview(review)} className="flex-1 rounded-md bg-primary px-3 py-2.5 text-xs font-semibold text-white hover:bg-primary-hover">处理复核</button> : <button type="button" onClick={() => { void navigator.clipboard?.writeText(item.kind === 'tool' ? item.toolCallId : item.runId); toast('事件 ID 已复制', 'ok') }} className="flex-1 rounded-md border border-border px-3 py-2.5 text-xs text-text-secondary hover:border-primary hover:text-primary">复制事件 ID</button>}</div>
  </div>
}

export function DecisionTimeline({ item, ruleId }: { item: ToolEvent; ruleId: string }) {
  const watcherSkipped = ['rules', 'contract', 'dataflow', 'scanner'].includes(item.decidedBy || '') || ['rule', 'contract', 'dataflow'].includes(item.analysis?.watcherDecision || '')
  const steps = [
    { label: '确定性检查', detail: ruleId ? `命中规则：${ruleId}` : '未命中可直接裁决的规则', tone: ruleId ? 'danger' : 'neutral' },
    { label: 'Watcher 判断', detail: watcherSkipped ? '前置策略已经裁决，未调用 Watcher' : item.analysis?.reasoning || item.analysis?.reason || '未记录 Watcher 结论', tone: watcherSkipped ? 'neutral' : 'primary' },
    { label: '执行裁决', detail: item.status !== 'resolved' ? '仍在研判' : item.decision === 'allow' ? '放行' : '阻断', tone: item.decision === 'allow' ? 'success' : item.status === 'resolved' ? 'danger' : 'warning' },
  ]
  const dot: Record<string, string> = { primary: 'bg-primary', success: 'bg-success', danger: 'bg-danger', warning: 'bg-warning', neutral: 'bg-border-strong' }
  return <ol>{steps.map((step, index) => <li key={step.label} className="relative grid grid-cols-[14px_1fr] gap-2 pb-4 last:pb-0">{index < steps.length - 1 && <span className="absolute bottom-0 left-[6px] top-3 w-px bg-border" />}<span className={`relative z-[1] mt-1 h-3 w-3 rounded-full border-2 border-card ${dot[step.tone]}`} /><div><div className="text-[11px] font-semibold text-text">{step.label}</div><div className="mt-1 text-[11px] leading-5 text-text-secondary">{step.detail}</div></div></li>)}</ol>
}
