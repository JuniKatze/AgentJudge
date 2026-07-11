interface StatusDotProps {
  state: 'connected' | 'connecting' | 'failed' | 'unconnected' | string
  className?: string
}

const colorMap: Record<string, string> = {
  connected: 'bg-success',
  connecting: 'bg-warning animate-pulse',
  failed: 'bg-danger',
  unconnected: 'bg-offline',
  disconnected: 'bg-offline',
  error: 'bg-danger',
}

const labelMap: Record<string, string> = {
  connected: '在线',
  connecting: '连接中',
  failed: '失败',
  error: '错误',
  unconnected: '离线',
  disconnected: '离线',
}

export default function StatusDot({ state, className = '' }: StatusDotProps) {
  const color = colorMap[state] || 'bg-offline'
  const label = labelMap[state] || state

  return (
    <span className={`inline-flex items-center gap-1.5 ${className}`}>
      <span className={`inline-block w-2 h-2 rounded-full ${color}`} />
      <span className="text-xs">{label}</span>
    </span>
  )
}
