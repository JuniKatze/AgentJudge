import { useEffect, useState, useCallback } from 'react'
import { getHosts, addHost, updateHost, deleteHost, connectHost, disconnectHost, getGroups } from '../lib/api'
import type { Host, AgentGroup } from '../lib/types'
import StatusDot from '../components/StatusDot'

export default function HostList() {
  const [hosts, setHosts] = useState<Host[]>([])
  const [groups, setGroups] = useState<AgentGroup[]>([])
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [groupFilter, setGroupFilter] = useState('all')
  const [modal, setModal] = useState(false)
  const [form, setForm] = useState({ name: '', address: '', token: '', group_id: '' })
  const [editingId, setEditingId] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())

  const refresh = useCallback(() => {
    getHosts().then(setHosts).catch(() => setError('获取主机列表失败'))
  }, [])

  useEffect(() => { refresh() }, [refresh])
  useEffect(() => { getGroups().then(setGroups).catch(() => {}) }, [])

  const getGroupName = (host: Host) => {
    if (!host.group_id) return '—'
    const g = groups.find(g => g.id === host.group_id)
    return g ? g.name : '—'
  }

  const toggleSelect = (id: string) => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleSelectAll = () => {
    const filteredIds = filtered.map(h => h.id)
    const allSelected = filteredIds.every(id => selectedIds.has(id))
    setSelectedIds(prev => {
      const next = new Set(prev)
      if (allSelected) {
        filteredIds.forEach(id => next.delete(id))
      } else {
        filteredIds.forEach(id => next.add(id))
      }
      return next
    })
  }

  const batchConnect = async () => {
    for (const id of selectedIds) {
      try { await connectHost(id) } catch { /* continue */ }
    }
    refresh()
  }

  const batchDisconnect = async () => {
    for (const id of selectedIds) {
      try { await disconnectHost(id) } catch { /* continue */ }
    }
    refresh()
  }

  const batchDelete = async () => {
    if (!confirm(`确定删除选中的 ${selectedIds.size} 台主机？`)) return
    for (const id of selectedIds) {
      try { await deleteHost(id) } catch { /* continue */ }
    }
    setSelectedIds(new Set())
    refresh()
  }

  const batchSetGroup = async (groupId: string) => {
    const gid = groupId || undefined
    for (const id of selectedIds) {
      try { await updateHost(id, { group_id: gid }) } catch { /* continue */ }
    }
    setSelectedIds(new Set())
    refresh()
  }

  const filtered = hosts.filter(h => {
    if (statusFilter === 'online' && h.status !== 'connected') return false
    if (statusFilter === 'offline' && h.status === 'connected') return false
    if (groupFilter === 'none' && h.group_id) return false
    if (groupFilter !== 'all' && groupFilter !== 'none' && h.group_id !== groupFilter) return false
    if (search && !h.name.includes(search) && !h.address.includes(search)) return false
    return true
  })

  const openAdd = () => {
    setForm({ name: '', address: '', token: '', group_id: '' })
    setEditingId(null)
    setError('')
    setModal(true)
  }

  const openEdit = (h: Host) => {
    setForm({ name: h.name, address: h.address, token: h.token, group_id: h.group_id || '' })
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
        await addHost(form.name, form.address, form.token, form.group_id || undefined)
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
        <select
          value={groupFilter}
          onChange={e => setGroupFilter(e.target.value)}
          className="px-3 py-1.5 text-sm border border-border rounded-md bg-white outline-none
                     focus:border-primary transition-colors"
        >
          <option value="all">全部分组</option>
          {groups.map(g => (
            <option key={g.id} value={g.id}>{g.name}</option>
          ))}
          <option value="none">无分组</option>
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

      {/* Batch Action Bar */}
      {selectedIds.size > 0 && (
        <div className="mb-3 flex items-center gap-3 bg-primary/8 border border-primary/20 rounded-lg px-4 py-2 flex-wrap">
          <span className="text-sm font-medium text-primary">已选择 {selectedIds.size} 台</span>
          <button
            onClick={batchConnect}
            className="px-3 py-1 text-xs text-primary border border-primary/30 rounded hover:bg-primary/10 transition-colors"
          >
            批量连接
          </button>
          <button
            onClick={batchDisconnect}
            className="px-3 py-1 text-xs text-warning border border-warning/30 rounded hover:bg-warning/5 transition-colors"
          >
            批量断开
          </button>
          <button
            onClick={batchDelete}
            className="px-3 py-1 text-xs text-danger border border-danger/20 rounded hover:bg-danger/5 transition-colors"
          >
            批量删除
          </button>
          <select
            onChange={e => { if (e.target.value) batchSetGroup(e.target.value) }}
            defaultValue=""
            className="px-3 py-1 text-xs border border-border rounded bg-white outline-none focus:border-primary transition-colors"
          >
            <option value="" disabled>批量分组</option>
            {groups.map(g => (
              <option key={g.id} value={g.id}>{g.name}</option>
            ))}
            {selectedIds.size > 0 && <option value="">无分组</option>}
          </select>
        </div>
      )}

      {/* Table */}
      <div className="bg-card rounded-lg border border-border overflow-hidden">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border bg-[#fafafa]">
              <th className="w-10 px-4 py-3">
                <input
                  type="checkbox"
                  checked={filtered.length > 0 && filtered.every(h => selectedIds.has(h.id))}
                  ref={el => {
                    if (el) {
                      const someSelected = filtered.some(h => selectedIds.has(h.id))
                      const allSelected = filtered.every(h => selectedIds.has(h.id))
                      el.indeterminate = someSelected && !allSelected
                    }
                  }}
                  onChange={toggleSelectAll}
                  className="rounded border-border text-primary focus:ring-primary/20"
                />
              </th>
              <th className="text-left px-4 py-3 font-medium text-text-secondary">主机名称</th>
              <th className="text-left px-4 py-3 font-medium text-text-secondary">地址</th>
              <th className="text-left px-4 py-3 font-medium text-text-secondary">分组</th>
              <th className="text-left px-4 py-3 font-medium text-text-secondary">状态</th>
              <th className="text-right px-4 py-3 font-medium text-text-secondary">操作</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-12 text-center text-text-secondary">
                  {hosts.length === 0 ? '暂无主机，请注册' : '无匹配结果'}
                </td>
              </tr>
            ) : (
              filtered.map(h => (
                <tr key={h.id} className="border-b border-border last:border-0 hover:bg-[#fafafa] transition-colors">
                  <td className="px-4 py-3">
                    <input
                      type="checkbox"
                      checked={selectedIds.has(h.id)}
                      onChange={() => toggleSelect(h.id)}
                      className="rounded border-border text-primary focus:ring-primary/20"
                    />
                  </td>
                  <td className="px-4 py-3 font-medium">{h.name}</td>
                  <td className="px-4 py-3 text-text-secondary font-mono text-xs">{h.address}</td>
                  <td className="px-4 py-3 text-text-secondary">{getGroupName(h)}</td>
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
                <label className="block text-xs text-text-secondary mb-1">分组</label>
                <select
                  value={form.group_id}
                  onChange={e => setForm({ ...form, group_id: e.target.value })}
                  className="w-full px-3 py-2 text-sm border border-border rounded-md bg-white outline-none
                             focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors"
                >
                  <option value="">无分组</option>
                  {groups.map(g => (
                    <option key={g.id} value={g.id}>{g.name}</option>
                  ))}
                </select>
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
