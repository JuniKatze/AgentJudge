import { useEffect, useState, useCallback } from 'react'
import { getHosts, addHost, updateHost, deleteHost, connectHost, disconnectHost } from '../lib/api'
import type { Host } from '../lib/types'
import StatusDot from '../components/StatusDot'

export default function HostList() {
  const [hosts, setHosts] = useState<Host[]>([])
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [modal, setModal] = useState(false)
  const [form, setForm] = useState({ name: '', address: '', token: '' })
  const [editingId, setEditingId] = useState<string | null>(null)
  const [error, setError] = useState('')

  const refresh = useCallback(() => {
    getHosts().then(setHosts).catch(() => setError('获取主机列表失败'))
  }, [])

  useEffect(() => { refresh() }, [refresh])

  const filtered = hosts.filter(h => {
    if (statusFilter === 'online' && h.status !== 'connected') return false
    if (statusFilter === 'offline' && h.status === 'connected') return false
    if (search && !h.name.includes(search) && !h.address.includes(search)) return false
    return true
  })

  const openAdd = () => {
    setForm({ name: '', address: '', token: '' })
    setEditingId(null)
    setError('')
    setModal(true)
  }

  const openEdit = (h: Host) => {
    setForm({ name: h.name, address: h.address, token: h.token })
    setEditingId(h.id)
    setError('')
    setModal(true)
  }

  const save = async () => {
    if (!form.name || !form.address) { setError('名称和地址必填'); return }
    try {
      if (editingId) {
        await updateHost(editingId, form)
      } else {
        await addHost(form.name, form.address, form.token)
      }
      setModal(false)
      refresh()
    } catch (e) {
      setError(`保存失败: ${e instanceof Error ? e.message : e}`)
    }
  }

  const remove = async (id: string) => {
    if (!confirm('确定删除该主机？')) return
    try {
      await deleteHost(id)
      refresh()
    } catch { setError('删除失败') }
  }

  return (
    <div>
      {/* Toolbar */}
      <div className="flex items-center gap-3 mb-4 flex-wrap">
        <div className="relative flex-1 max-w-xs">
          <input
            type="text"
            placeholder="搜索名称或地址..."
            value={search}
            onChange={e => setSearch(e.target.value)}
            className="w-full pl-8 pr-3 py-1.5 text-sm border border-border rounded-md bg-white
                       outline-none focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors"
          />
          <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-text-secondary text-xs">⌕</span>
        </div>
        <select
          value={statusFilter}
          onChange={e => setStatusFilter(e.target.value)}
          className="px-3 py-1.5 text-sm border border-border rounded-md bg-white outline-none
                     focus:border-primary transition-colors"
        >
          <option value="all">全部状态</option>
          <option value="online">在线</option>
          <option value="offline">离线</option>
        </select>
        <button
          onClick={openAdd}
          className="ml-auto px-4 py-1.5 text-sm font-medium text-white bg-primary rounded-md
                     hover:bg-primary-hover transition-colors"
        >
          注册主机
        </button>
      </div>

      {error && (
        <div className="mb-3 px-3 py-2 text-sm text-danger bg-danger/8 rounded-md border border-danger/20">
          {error}
        </div>
      )}

      {/* Table */}
      <div className="bg-card rounded-lg border border-border overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border bg-[#fafafa]">
              <th className="text-left px-4 py-3 font-medium text-text-secondary">主机名称</th>
              <th className="text-left px-4 py-3 font-medium text-text-secondary">地址</th>
              <th className="text-left px-4 py-3 font-medium text-text-secondary">状态</th>
              <th className="text-right px-4 py-3 font-medium text-text-secondary">操作</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-4 py-12 text-center text-text-secondary">
                  {hosts.length === 0 ? '暂无主机，请注册' : '无匹配结果'}
                </td>
              </tr>
            ) : (
              filtered.map(h => (
                <tr key={h.id} className="border-b border-border last:border-0 hover:bg-[#fafafa] transition-colors">
                  <td className="px-4 py-3 font-medium">{h.name}</td>
                  <td className="px-4 py-3 text-text-secondary font-mono text-xs">{h.address}</td>
                  <td className="px-4 py-3"><StatusDot state={h.status || 'unconnected'} /></td>
                  <td className="px-4 py-3 text-right">
                    <div className="flex items-center justify-end gap-1.5">
                      {h.status === 'connected' ? (
                        <button
                          onClick={() => disconnectHost(h.id).then(refresh)}
                          className="px-2.5 py-1 text-xs text-warning border border-warning/30 rounded hover:bg-warning/5 transition-colors"
                        >
                          断开
                        </button>
                      ) : (
                        <button
                          onClick={() => connectHost(h.id).then(refresh)}
                          className="px-2.5 py-1 text-xs text-primary border border-primary/30 rounded hover:bg-primary/5 transition-colors"
                        >
                          连接
                        </button>
                      )}
                      <button
                        onClick={() => openEdit(h)}
                        className="px-2.5 py-1 text-xs text-text-secondary border border-border rounded hover:bg-black/5 transition-colors"
                      >
                        编辑
                      </button>
                      <button
                        onClick={() => remove(h.id)}
                        className="px-2.5 py-1 text-xs text-danger border border-danger/20 rounded hover:bg-danger/5 transition-colors"
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Register/Edit Modal */}
      {modal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" onClick={() => setModal(false)}>
          <div
            className="bg-white rounded-lg shadow-xl border border-border w-full max-w-md p-6"
            onClick={e => e.stopPropagation()}
          >
            <h3 className="font-medium mb-4">{editingId ? '编辑主机' : '注册主机'}</h3>
            <div className="space-y-3">
              <div>
                <label className="block text-xs text-text-secondary mb-1">名称</label>
                <input
                  type="text"
                  value={form.name}
                  onChange={e => setForm({ ...form, name: e.target.value })}
                  placeholder="prod-agent-1"
                  className="w-full px-3 py-2 text-sm border border-border rounded-md outline-none
                             focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors"
                />
              </div>
              <div>
                <label className="block text-xs text-text-secondary mb-1">地址</label>
                <input
                  type="text"
                  value={form.address}
                  onChange={e => setForm({ ...form, address: e.target.value })}
                  placeholder="127.0.0.1:18789"
                  className="w-full px-3 py-2 text-sm border border-border rounded-md outline-none
                             focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors"
                />
              </div>
              <div>
                <label className="block text-xs text-text-secondary mb-1">Token</label>
                <input
                  type="text"
                  value={form.token}
                  onChange={e => setForm({ ...form, token: e.target.value })}
                  placeholder="认证令牌"
                  className="w-full px-3 py-2 text-sm border border-border rounded-md outline-none
                             focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors"
                />
              </div>
            </div>
            <div className="flex items-center justify-end gap-2 mt-5">
              <button
                onClick={() => setModal(false)}
                className="px-4 py-2 text-sm text-text-secondary border border-border rounded-md hover:bg-black/5 transition-colors"
              >
                取消
              </button>
              <button
                onClick={save}
                className="px-4 py-2 text-sm font-medium text-white bg-primary rounded-md hover:bg-primary-hover transition-colors"
              >
                保存
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
