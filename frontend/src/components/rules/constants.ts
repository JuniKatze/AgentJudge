import type { Severity } from '../../lib/types'

export const severityLabel: Record<Severity, string> = {
  low: '低危',
  medium: '中危',
  high: '高危',
  critical: '严重',
}

export const actionLabel = { deny: '拦截', inspect: 'Watcher 深度检查' } as const
