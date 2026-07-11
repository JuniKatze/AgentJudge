import { useNavigate } from 'react-router-dom'
import StatusDot from './StatusDot'
import type { Host } from '../lib/types'

interface HostCardProps {
  host: Host
  stats?: { calls: number; blocks: number }
  groupName?: string
}

export default function HostCard({ host, stats, groupName }: HostCardProps) {
  const navigate = useNavigate()

  return (
    <div
      onClick={() => navigate(`/hosts/${host.id}`)}
      className="bg-card rounded-lg shadow-sm border border-border p-5 cursor-pointer
                 hover:shadow-md hover:border-primary/30 transition-all duration-200"
    >
      <div className="flex items-center justify-between mb-3">
        <span className="font-medium text-sm truncate">{host.name}</span>
        <StatusDot state={host.status || 'unconnected'} />
      </div>
      <div className="text-xs text-text-secondary truncate">{host.address}</div>
      {groupName && (
        <div className="text-xs text-primary/70 truncate mt-1">{groupName}</div>
      )}
      {stats && (
        <div className="flex gap-4 text-xs text-text-secondary mt-3">
          <span>调用 {stats.calls}</span>
          <span>拦截 {stats.blocks}</span>
        </div>
      )}
    </div>
  )
}
