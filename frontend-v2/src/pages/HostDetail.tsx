import { useEffect, useState, useCallback } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { getHosts, connectHost, disconnectHost, deleteHost } from '../lib/api'
import { useWebSocket } from '../lib/ws'
import type { Host, HostStatusMsg } from '../lib/types'
import KpiCard from '../components/KpiCard'
import StatusDot from '../components/StatusDot'

interface ConnectionLog {
  ts: number
  event: string
}

export default function HostDetail() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [host, setHost] = useState<Host | null>(null)
  const [status, setStatus] = useState('unconnected')
  const [logs, setLogs] = useState<ConnectionLog[]>([])

  const refresh = useCallback(() => {
    if (!id) return
    getHosts().then(list => setHost(list.find(h => h.id === id) || null)).catch(() => {})
  }, [id])

  useEffect(() => { refresh() }, [refresh])

  // Persist host status and connection log via WebSocket
  useWebSocket(useCallback((msg) => {
    if (msg.type === 'host_status') {
      const hmsg = msg as HostStatusMsg
      if (hmsg.host_id === id) {
        setStatus(hmsg.status)
        setLogs(prev => [
          { ts: Date.now(), event: `${hmsg.status === 'connected' ? '已连接' : hmsg.status === 'disconnected' ? '已断开' : hmsg.status}` },
          ...prev.slice(0, 19),
        ])
        refresh()
      }
    }
  }, [id, refresh]))

  if (!host) {
    return <div className="text-text-secondary text-sm">加载中...</div>
  }

  const handleConnect = () => connectHost(host.id).then(() => {
    setLogs(prev => [{ ts: Date.now(), event: '发起连接' }, ...prev.slice(0, 19)])
    refresh()
  }).catch(() => {})

  const handleDisconnect = () => disconnectHost(host.id).then(() => {
    setLogs(prev => [{ ts: Date.now(), event: '发起断开' }, ...prev.slice(0, 19)])
    refresh()
  }).catch(() => {})

  const handleDelete = () => {
    if (!confirm(`确定删除主机「${host.name}」？`)) return
    deleteHost(host.id).then(() => navigate('/hosts')).catch(() => {})
  }

  const currentStatus = status || host.status || 'unconnected'

  return (
    <div>
      {/* Header */}
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={() => navigate(-1)}
          className="text-sm text-text-secondary hover:text-text transition-colors"
        >
          ← 返回
        </button>
        <h1 className="text-lg font-medium">{host.name}</h1>
        <StatusDot state={currentStatus} />
        <div className="ml-auto flex items-center gap-2">
          {currentStatus === 'connected' ? (
            <button
              onClick={handleDisconnect}
              className="px-3 py-1.5 text-sm text-warning border border-warning/30 rounded-md hover:bg-warning/5 transition-colors"
            >
              断开
            </button>
          ) : (
            <button
              onClick={handleConnect}
              className="px-3 py-1.5 text-sm text-white bg-primary rounded-md hover:bg-primary-hover transition-colors"
            >
              连接
            </button>
          )}
          <button
            onClick={handleDelete}
            className="px-3 py-1.5 text-sm text-danger border border-danger/20 rounded-md hover:bg-danger/5 transition-colors"
          >
            删除
          </button>
        </div>
      </div>

      {/* KPIs */}
      <div className="grid grid-cols-4 gap-4 mb-6">
        <KpiCard label="地址" value={host.address} />
        <KpiCard label="状态" value={currentStatus === 'connected' ? '在线' : '离线'} />
        <KpiCard label="Token" value={host.token ? '****' : '无'} />
        <KpiCard label="启用" value={host.enabled ? '是' : '否'} />
      </div>

      {/* Connection log */}
      <div className="bg-card rounded-lg border border-border">
        <div className="px-4 py-3 border-b border-border font-medium text-sm">连接日志</div>
        <div className="max-h-64 overflow-y-auto">
          {logs.length === 0 ? (
            <div className="px-4 py-8 text-center text-text-secondary text-sm">暂无日志</div>
          ) : (
            <table className="w-full text-sm">
              <tbody>
                {logs.map((log, i) => (
                  <tr key={i} className="border-b border-border last:border-0">
                    <td className="px-4 py-2 text-text-secondary w-40">
                      {new Date(log.ts).toLocaleTimeString('zh-CN')}
                    </td>
                    <td className="px-4 py-2">{log.event}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  )
}
