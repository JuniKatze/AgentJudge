import type { ReactNode } from 'react'
import type { EventItem, ToolEvent } from './shared'
import type { LedgerReview as ReviewItem } from '../../lib/api-generated'
import { SEVERITY_TEXT } from './shared'

export function Risk({ level }: { level: string }) {
  const dot = level === 'critical' || level === 'high' ? 'bg-danger' : level === 'medium' ? 'bg-warning' : 'bg-success'
  return <span className="inline-flex items-center gap-1.5"><span className={`h-1.5 w-1.5 rounded-full ${dot}`} />{SEVERITY_TEXT[level] || level}</span>
}

export function DecisionBadge({ item }: { item: EventItem }) {
  if (item.kind === 'api') return <span className="text-text-muted">观察</span>
  if (item.status !== 'resolved') return <StateBadge tone="warning">研判中</StateBadge>
  return item.decision === 'allow'
    ? <StateBadge tone="success">放行</StateBadge>
    : <StateBadge tone="danger">阻断</StateBadge>
}

export function ReviewBadge({ item, review }: { item: EventItem; review?: ReviewItem }) {
  if (item.kind === 'api') return <span className="text-text-muted">—</span>
  if (review?.state === 'pending') return <StateBadge tone="warning">待复核</StateBadge>
  if (review?.state === 'resolved') return <StateBadge tone="success">已复核</StateBadge>
  return <StateBadge tone="neutral">无需复核</StateBadge>
}

export function StateBadge({ tone, children }: { tone: 'success' | 'danger' | 'warning' | 'neutral'; children: ReactNode }) {
  const classes = {
    success: 'bg-success-light text-success',
    danger: 'bg-danger-light text-danger',
    warning: 'bg-warning-light text-signal-amber',
    neutral: 'bg-bg-subtle text-text-muted',
  }
  return <span className={`inline-flex rounded px-1.5 py-0.5 text-[10px] font-semibold ${classes[tone]}`}>{children}</span>
}

export type { ToolEvent }
