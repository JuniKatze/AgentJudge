export const SEVERITY_LABEL: Record<string, string> = {
  critical: '严重', high: '高危', medium: '中危', low: '低危', unknown: '未知',
}

const SYSTEM_DECIDERS: Record<string, string> = {
  rules: '确定性规则',
  watcher: 'Watcher',
  policy: '默认策略',
  scanner: '安全扫描器',
  dataflow: '数据流策略',
  dlp: '数据流策略',
  contract: 'Skill 契约',
  audit: '审计故障保护',
  pointer_timeout: 'Pointer 超时保护',
  backend_timeout: '后端超时保护',
  approval_window: '旧人工窗口保护（历史记录）',
  operator_logout: '旧人工会话退出保护（历史记录）',
  honeytoken: '诱捕规则',
  pipeline_error: '监管故障保护',
  shadow: '影子规则',
  unknown: '未知来源',
}

export function dateTime(value?: string | null) {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '—' : parsed.toLocaleString('zh-CN', { hour12: false })
}

export function sourceLabel(value?: string | null) {
  if (!value) return '未知来源'
  return SYSTEM_DECIDERS[value] || `其他来源 · ${value}`
}

export function actionLabel(action?: string) {
  if (action === 'deny' || action === 'refuse') return '已阻断'
  if (action === 'allow') return '已放行'
  return action || '未知'
}
