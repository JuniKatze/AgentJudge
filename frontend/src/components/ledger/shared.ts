import type { EventItem, ToolEvent } from '../../lib/store'
import type { ReviewPriority } from '../../lib/types'
import type { LedgerReview as ReviewItem } from '../../lib/api-generated'

export const SEVERITY_TEXT: Record<string, string> = { critical: '严重', high: '高危', medium: '中危', low: '低危' }
export const PRIORITY_TEXT: Record<ReviewPriority, string> = {
  none: '无需复核', routine: '24h 内复核', urgent: '1h 内复核', critical: '即时复核',
}
export const RESOLUTION_TEXT: Record<string, string> = {
  confirmed: '确认系统判断',
  rejected: '不认同，应该更严格',
  false_positive: '误报，系统判断过严',
  suggest_rule: '建议沉淀为规则',
}

export function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}

export function eventKey(item: EventItem) {
  return item.kind === 'tool' ? `tool-${item.toolCallId}` : `api-${item.hostId}-${item.runId}`
}

export function severity(item: EventItem) {
  if (item.kind === 'api') return item.hiddenAlert ? 'high' : 'low'
  return item.analysis?.severity || (item.violation ? 'high' : 'low')
}

export function command(item: EventItem) {
  if (item.kind === 'api') return `${item.provider} / ${item.model}`
  const args = object(item.params)
  return String(args.cmdline || args.command || args.path || item.toolName)
}

export function group(item: EventItem) {
  return item.groupName || item.groupId || '未分组'
}

export function actor(item: EventItem) {
  return item.kind === 'tool' ? item.agentId || item.principal || '未知用户' : item.principal || '未知用户'
}

export function source(item: EventItem) {
  if (item.kind === 'api') return '模型观察'
  if (item.decidedBy === 'contract' || item.analysis?.watcherDecision === 'contract' || item.violation) return 'Skill 契约'
  if (item.decidedBy === 'dataflow' || item.analysis?.watcherDecision === 'dataflow') return '数据流策略'
  if (['rules', 'scanner'].includes(item.decidedBy || '') || item.analysis?.watcherDecision === 'rule') return '确定性规则'
  if (['pointer_timeout', 'backend_timeout', 'audit'].includes(item.decidedBy || '')) return '安全回退'
  if (item.decidedBy === 'watcher' || item.analysis?.watcherDecision === 'watcher') return 'Watcher'
  return '默认策略'
}

export function formatTime(value: string) {
  const parsed = Date.parse(value)
  if (!Number.isFinite(parsed)) return '—'
  return new Date(parsed).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}

export function priorityLabel(priority?: string) {
  return PRIORITY_TEXT[(priority as ReviewPriority) || 'none'] || '—'
}

export function reviewState(item: EventItem, review?: ReviewItem) {
  if (item.kind === 'api') return 'not_applicable'
  return review?.state || 'none'
}

export type { EventItem, ToolEvent, ReviewItem }
