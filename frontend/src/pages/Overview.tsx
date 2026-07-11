import { useEffect, useState, useCallback, useMemo } from 'react'
import KpiCard from '../components/KpiCard'
import HostCard from '../components/HostCard'
import GroupManager from '../components/GroupManager'
import { getHosts, getStats, getGroups } from '../lib/api'
import { useWebSocket } from '../lib/ws'
import type { Host, ClusterStats, AgentGroup, HostStatusMsg } from '../lib/types'

export default function Overview() {
  const [hosts, setHosts] = useState<Host[]>([])
  const [stats, setStats] = useState<ClusterStats | null>(null)
  const [hostStatuses, setHostStatuses] = useState<Record<string, string>>({})
  const [groups, setGroups] = useState<AgentGroup[]>([])
  const [selectedGroupId, setSelectedGroupId] = useState<string>('')

  // Refresh hosts and stats
  const refresh = useCallback(() => {
    getHosts().then(setHosts).catch(() => {})
    getStats().then(setStats).catch(() => {})
  }, [])

  useEffect(() => {
    refresh()
    getGroups().then(setGroups).catch(() => {})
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

  // Build group name lookup
  const groupMap = useMemo(() => {
    const map: Record<string, string> = {}
    for (const g of groups) {
      map[g.id] = g.name
    }
    return map
  }, [groups])

  // Merge live statuses into hosts
  const hostsWithStatus = useMemo(() => hosts.map(h => ({
    ...h,
    status: hostStatuses[h.id] || h.status || 'unconnected',
  })), [hosts, hostStatuses])

  // Filter by selected group
  const filteredHosts = useMemo(() => {
    if (!selectedGroupId) return hostsWithStatus
    return hostsWithStatus.filter(h => h.group_id === selectedGroupId)
  }, [hostsWithStatus, selectedGroupId])

  const onlineCount = hostsWithStatus.filter(h => h.status === 'connected').length

  return (
    <div className="flex gap-6">
      {/* Left: main content */}
      <div className="flex-1 min-w-0">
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

        {/* Section header with group filter */}
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-base font-medium flex items-center gap-3">
            主机列表
            <span className="text-xs text-text-secondary font-normal">{filteredHosts.length} 台</span>
          </h2>
          <div className="flex items-center gap-3">
            <select
              value={selectedGroupId}
              onChange={e => setSelectedGroupId(e.target.value)}
              className="text-xs px-2 py-1 rounded-lg border border-border bg-card
                         text-text-secondary focus:outline-none focus:border-primary/40"
            >
              <option value="">全部</option>
              {groups.map(g => (
                <option key={g.id} value={g.id}>{g.name}</option>
              ))}
            </select>
            <button onClick={refresh} className="text-xs text-primary hover:text-primary-hover transition-colors">
              刷新
            </button>
          </div>
        </div>

        {/* Host grid */}
        {filteredHosts.length === 0 ? (
          <div className="bg-card rounded-lg border border-border p-12 text-center text-text-secondary text-sm">
            暂无主机，请前往
            <a href="/hosts" className="text-primary mx-1 hover:underline">主机列表</a>
            注册
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
            {filteredHosts.map(host => (
              <HostCard
                key={host.id}
                host={host}
                groupName={host.group_id ? groupMap[host.group_id] : undefined}
              />
            ))}
          </div>
        )}
      </div>

      {/* Right: GroupManager sidebar */}
      <div className="hidden xl:block w-[280px] shrink-0">
        <div className="bg-card rounded-lg shadow-sm border border-border p-4">
          <h3 className="text-sm font-medium mb-3">主机分组</h3>
          <GroupManager />
        </div>
      </div>
    </div>
  )
}
