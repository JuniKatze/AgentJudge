interface StatusDotProps { state: 'connected' | 'connecting' | 'failed' | 'unconnected' | string; className?: string }
const C: Record<string, string> = { connected: 'bg-signal-green ring-glow-green', connecting: 'bg-signal-amber animate-dot-pulse', failed: 'bg-signal-red ring-glow-red', unconnected: 'bg-offline', disconnected: 'bg-offline', error: 'bg-signal-red' }
const L: Record<string, string> = { connected: '在线', connecting: '连接中', failed: '失败', error: '错误', unconnected: '离线', disconnected: '离线' }
export default function StatusDot({ state, className = '' }: StatusDotProps) {
  return <span className={`inline-flex items-center gap-1.5 ${className}`}><span className={`inline-block h-2 w-2 rounded-full ${C[state] || 'bg-offline'}`} /><span className="text-[11px] font-medium text-text-secondary">{L[state] || state}</span></span>
}
