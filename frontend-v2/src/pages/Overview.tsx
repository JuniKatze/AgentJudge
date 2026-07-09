import { useEffect, useState, useCallback } from 'react'
import KpiCard from '../components/KpiCard'
import HostCard from '../components/HostCard'
import { getHosts, getStats } from '../lib/api'
import { useWebSocket } from '../lib/ws'
import type { Host, ClusterStats, HostStatusMsg } from '../lib/types'

export default function Overview() {
  const [hosts, setHosts] = useState<Host[]>([])
  const [stats, setStats] = useState<ClusterStats | null>(null)
  const [hostStatuses, setHostStatuses] = useState<Record<string, string>>({})

  // Refresh hosts and stats
  const refresh = useCallback(() => {
    getHosts().then(setHosts).catch(() => {})
    getStats().then(setStats).catch(() => {})
  }, [])

  useEffect(() => {
    refresh()
  }, [refresh])

  // Live host status via WebSocket
  useWebSocket(useCallback((msg) => {
    if (msg.type === 'host_status') {
      const hmsg = msg as HostStatusMsg
      setHostStatuses(prev => ({ ...prev, [hmsg.host_id]: hmsg.status }))
      // Also refresh to get latest stats
      getHosts().then(setHosts).catch(() => {})
      getStats().then(setStats).catch(() => {})
    }
  }, []))

  // Merge live statuses into hosts
  const hostsWithStatus = hosts.map(h => ({
    ...h,
    status: hostStatuses[h.id] || h.status || 'unconnected',
  }))

  const onlineCount = hostsWithStatus.filter(h => h.status === 'connected').length

  return (
    <div>
      {/* KPI row */}
      <div className="grid grid-cols-4 gap-4 mb-6">
        <KpiCard
          label="主机总数"
          value={stats?.hosts_total ?? hosts.length}
          sub={`在线 ${onlineCount}`}
        />
        <KpiCard
          label="工具调用"
          value={stats?.calls_total ?? 0}
          sub="今日累计"
        />
        <KpiCard
          label="拦截数"
          value={stats?.blocks_total ?? 0}
          sub={stats ? `${((stats.blocks_total / Math.max(stats.calls_total, 1)) * 100).toFixed(1)}%` : ''}
        />
        <KpiCard
          label="拦截率"
          value={
            stats
              ? `${((stats.blocks_total / Math.max(stats.calls_total, 1)) * 100).toFixed(1)}%`
              : '--'
          }
          trend={stats && stats.blocks_total > 0 ? 'up' : undefined}
        />
      </div>

      {/* Section header */}
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-base font-medium">
          主机列表
          <span className="text-xs text-text-secondary ml-2 font-normal">{hostsWithStatus.length} 台</span>
        </h2>
        <button onClick={refresh} className="text-xs text-primary hover:text-primary-hover transition-colors">
          刷新
        </button>
      </div>

      {/* Host grid */}
      {hostsWithStatus.length === 0 ? (
        <div className="bg-card rounded-lg border border-border p-12 text-center text-text-secondary text-sm">
          暂无主机，请前往
          <a href="/hosts" className="text-primary mx-1 hover:underline">主机列表</a>
          注册
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
          {hostsWithStatus.map(host => (
            <HostCard key={host.id} host={host} />
          ))}
        </div>
      )}
    </div>
  )
}
