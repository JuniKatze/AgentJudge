import { useEffect, useState, useCallback, useRef } from 'react'
import { getHosts, addHost, updateHost, deleteHost, connectHost, disconnectHost, getGroups } from '../lib/api'
import type { Host, AgentGroup } from '../lib/types'
import StatusDot from '../components/StatusDot'
import Icon from '../components/Icon'
import PageHeader from '../components/PageHeader'
import { useDialogFocus } from '../lib/dialog'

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
 const [loading, setLoading] = useState(true)
 const [busy, setBusy] = useState(false)
 const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
 const modalRef = useRef<HTMLDivElement>(null)
 useDialogFocus(modalRef, modal, () => setModal(false), busy)

 const refresh = useCallback(async () => {
  setLoading(true)
  try {
   setHosts(await getHosts())
   setError('')
  } catch (cause) {
   setError(cause instanceof Error ? cause.message : '获取主机列表失败')
  } finally {
   setLoading(false)
  }
 }, [])

 useEffect(() => { void refresh() }, [refresh])
 useEffect(() => {
  getGroups().then(setGroups).catch((cause) => {
   setError(cause instanceof Error ? cause.message : '获取主机组失败')
  })
 }, [])

 const runBatch = async (
  label: string,
  operation: (id: string) => Promise<unknown>,
  ids: string[] = [...selectedIds],
 ) => {
  if (busy) return
  setBusy(true)
  const results = await Promise.allSettled(ids.map(operation))
  const failed = results.filter((result) => result.status === 'rejected').length
  setBusy(false)
  await refresh()
  if (failed) setError(`${label}有 ${failed} 台失败；其余主机已完成`)
 }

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
  await runBatch('批量连接', connectHost)
 }

 const batchDisconnect = async () => {
  await runBatch('批量断开', disconnectHost)
 }

 const batchDelete = async () => {
  if (!confirm(`确定删除选中的 ${selectedIds.size} 台主机？`)) return
  await runBatch('批量删除', deleteHost)
  setSelectedIds(new Set())
 }

 const batchSetGroup = async (groupId: string) => {
  if (!groupId) return
  await runBatch('批量分组', (id) => updateHost(id, { group_id: groupId }))
  setSelectedIds(new Set())
 }

 const filtered = hosts.filter(h => {
  if (statusFilter === 'online' && h.status !== 'connected') return false
  if (statusFilter === 'offline' && h.status === 'connected') return false
  if (groupFilter !== 'all' && h.group_id !== groupFilter) return false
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
  setForm({ name: h.name, address: h.address, token: h.token || '', group_id: h.group_id || '' })
  setEditingId(h.id)
  setError('')
  setModal(true)
 }

 const save = async () => {
  if (!form.name || !form.address) { setError('名称和地址必填'); return }
  try {
   if (editingId) {
    const patch: Record<string, unknown> = { ...form }
    if (!form.token) delete patch.token
    await updateHost(editingId, patch)
   } else {
    await addHost(form.name, form.address, form.token, form.group_id || undefined)
   }
   setModal(false)
   await refresh()
  } catch (e) {
   setError(`保存失败: ${e instanceof Error ? e.message : e}`)
  }
 }

 const remove = async (id: string) => {
  if (!confirm('确定删除该主机？')) return
  try {
   await deleteHost(id)
   await refresh()
  } catch { setError('删除失败') }
 }

 return (
  <div className="min-h-full p-5 md:p-7" data-testid="page-hosts">
   <PageHeader title="主机">
    注册和管理接入 AgentJudge 的主机。
   </PageHeader>
   {/* Toolbar */}
   <div className="mb-3 flex min-h-9 flex-wrap items-center gap-2">
    <div className="relative w-full sm:w-64 lg:w-72">
     <input
      type="text"
      placeholder="搜索名称或地址..."
      value={search}
      onChange={e => setSearch(e.target.value)}
      className="h-8 w-full rounded-md border border-border bg-surface-1 pl-8 pr-3 text-xs outline-none
            transition-all duration-200 hover:border-border-strong
            focus:border-primary focus:ring-2 focus:ring-primary/10"
     />
     <Icon name="search" size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-muted" />
    </div>
    <select
     value={statusFilter}
     onChange={e => setStatusFilter(e.target.value)}
     className="h-8 rounded-md border border-border bg-surface-1 px-2.5 text-xs outline-none transition-all duration-200
           hover:border-border-strong focus:border-primary focus:ring-2 focus:ring-primary/10"
    >
     <option value="all">全部状态</option>
     <option value="online">在线</option>
     <option value="offline">离线</option>
    </select>
    <select
     value={groupFilter}
     onChange={e => setGroupFilter(e.target.value)}
     className="h-8 rounded-md border border-border bg-surface-1 px-2.5 text-xs outline-none transition-all duration-200
           hover:border-border-strong focus:border-primary focus:ring-2 focus:ring-primary/10"
    >
     <option value="all">全部分组</option>
     {groups.map(g => (
      <option key={g.id} value={g.id}>{g.name}</option>
     ))}
    </select>
    <button
     onClick={openAdd}
     className="ml-auto flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-root
           transition-all duration-200 hover:bg-primary-hover "
    >
     <Icon name="plus" size={14} />
     注册主机
    </button>
   </div>

   {error && (
    <div role="alert" className="mb-3 flex items-center justify-between gap-3 rounded-md border border-danger/20 bg-signal-red/5 px-3 py-2 text-xs text-signal-red">
     <span>{error}</span>
     <button type="button" onClick={() => void refresh()} className="shrink-0 font-semibold text-primary">重新加载</button>
    </div>
   )}

   {/* Batch Action Bar */}
   {selectedIds.size > 0 && (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-primary/20 bg-accent-soft px-3 py-2">
     <span className="text-xs font-semibold text-primary">已选择 {selectedIds.size} 台</span>
     <button
      onClick={batchConnect}
      disabled={busy}
      className="rounded-md border border-accent/30 px-3 py-1 text-xs font-medium text-primary transition-all duration-200 hover:bg-accent/10"
     >
      批量连接
     </button>
     <button
      onClick={batchDisconnect}
      disabled={busy}
      className="rounded-md border border-warning/30 px-3 py-1 text-xs font-medium text-signal-amber transition-all duration-200 hover:bg-signal-amber/10"
     >
      批量断开
     </button>
     <button
      onClick={batchDelete}
      disabled={busy}
      className="rounded-md border border-danger/30 px-3 py-1 text-xs font-medium text-signal-red transition-all duration-200 hover:bg-signal-red/10"
     >
      批量删除
     </button>
     <select
      onChange={e => { batchSetGroup(e.target.value); e.target.value = '' }}
      defaultValue=""
      className="h-7 rounded-md border border-border bg-surface-1 px-2.5 text-xs outline-none transition-all duration-200
            hover:border-border-strong focus:border-primary focus:ring-2 focus:ring-primary/10"
     >
      <option value="" disabled>批量分组</option>
      {groups.map(g => (
       <option key={g.id} value={g.id}>{g.name}</option>
      ))}
     </select>
    </div>
   )}
   {/* Table */}
   <div className="overflow-x-auto rounded-md border border-border bg-surface-1">
    <table className="w-full min-w-[720px] text-xs">
     <thead>
      <tr className="border-b border-border bg-surface-2">
       <th className="w-9 px-3 py-2.5">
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
         aria-label="选择当前筛选中的全部主机"
         className="rounded border-border text-primary focus:ring-primary/20"
        />
       </th>
       <th className="px-3 py-2.5 text-left font-medium text-text-secondary">主机名称</th>
       <th className="px-3 py-2.5 text-left font-medium text-text-secondary">地址</th>
       <th className="px-3 py-2.5 text-left font-medium text-text-secondary">分组</th>
       <th className="px-3 py-2.5 text-left font-medium text-text-secondary">状态</th>
       <th className="px-3 py-2.5 text-right font-medium text-text-secondary">操作</th>
      </tr>
     </thead>
     <tbody>
      {loading ? (
       <tr><td colSpan={6} className="px-3 py-12 text-center text-xs text-text-secondary">正在加载主机…</td></tr>
      ) : filtered.length === 0 ? (
       <tr>
        <td colSpan={6} className="px-3 py-12 text-center">
         <div className="mx-auto mb-2.5 flex h-10 w-10 items-center justify-center rounded-lg bg-accent-soft text-primary">
          <Icon name="hosts" size={20} />
         </div>
         <p className="text-xs text-text-secondary">
          {hosts.length === 0 ? '暂无主机，请注册' : '无匹配结果'}
         </p>
        </td>
       </tr>
      ) : (
       filtered.map(h => (
        <tr key={h.id} className="border-b border-border last:border-0 transition-colors hover:bg-surface-2">
         <td className="px-3 py-2.5">
          <input
           type="checkbox"
           checked={selectedIds.has(h.id)}
           onChange={() => toggleSelect(h.id)}
           aria-label={`选择主机 ${h.name}`}
           className="rounded border-border text-primary focus:ring-primary/20"
          />
         </td>
         <td className="px-3 py-2.5 font-medium text-text">{h.name}</td>
         <td className="px-3 py-2.5 font-mono text-[11px] text-text-secondary">{h.address}</td>
         <td className="px-3 py-2.5 text-text-secondary">{getGroupName(h)}</td>
         <td className="px-3 py-2.5"><StatusDot state={h.status || 'unconnected'} /></td>
         <td className="px-3 py-2.5 text-right">
          <div className="flex items-center justify-end gap-1.5">
           {h.status === 'connected' ? (
            <button
             onClick={() => runBatch('断开', disconnectHost, [h.id])}
             className="rounded border border-warning/30 px-2 py-1 text-[11px] font-medium text-signal-amber transition-all duration-200 hover:bg-signal-amber/10"
            >
             断开
            </button>
           ) : (
            <button
             onClick={() => runBatch('连接', connectHost, [h.id])}
             className="rounded border border-accent/30 px-2 py-1 text-[11px] font-medium text-primary transition-all duration-200 hover:bg-accent/10"
            >
             连接
            </button>
           )}
           <button
            onClick={() => openEdit(h)}
            className="rounded border border-border px-2 py-1 text-[11px] font-medium text-text-secondary transition-all duration-200 hover:border-border-strong hover:text-text"
           >
            编辑
           </button>
           <button
            onClick={() => remove(h.id)}
            className="rounded border border-danger/30 px-2 py-1 text-[11px] font-medium text-signal-red transition-all duration-200 hover:bg-signal-red/10"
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 glass" onClick={() => { if (!busy) setModal(false) }}>
     <div
      ref={modalRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby="host-dialog-title"
      tabIndex={-1}
      className="w-full max-w-md animate-slide-up rounded-lg border border-border bg-surface-1 p-5 shadow-xl"
      onClick={e => e.stopPropagation()}
     >
      <h3 id="host-dialog-title" className="mb-4 text-base font-semibold text-text">{editingId ? '编辑主机' : '注册主机'}</h3>
      <div className="space-y-3.5">
       <div>
        <label className="block text-xs font-medium text-text-secondary mb-1.5">名称</label>
        <input
         type="text"
         autoFocus
         value={form.name}
         onChange={e => setForm({ ...form, name: e.target.value })}
         placeholder="prod-agent-1"
         className="w-full rounded-md border border-border bg-surface-1 px-3 py-2 text-sm outline-none
               transition-all duration-200 hover:border-border-strong
               focus:border-primary focus:ring-2 focus:ring-primary/10"
        />
       </div>
       <div>
        <label className="block text-xs font-medium text-text-secondary mb-1.5">地址</label>
        <input
         type="url"
         value={form.address}
         onChange={e => setForm({ ...form, address: e.target.value })}
         placeholder="wss://agent.example.com:443/pointer"
         className="w-full rounded-md border border-border bg-surface-1 px-3 py-2 text-sm outline-none
               transition-all duration-200 hover:border-border-strong
               focus:border-primary focus:ring-2 focus:ring-primary/10"
        />
       </div>
       <div>
        <label className="block text-xs font-medium text-text-secondary mb-1.5">分组</label>
        <select
         value={form.group_id}
         onChange={e => setForm({ ...form, group_id: e.target.value })}
         className="w-full rounded-md border border-border bg-surface-1 px-3 py-2 text-sm outline-none
               transition-all duration-200 hover:border-border-strong
               focus:border-primary focus:ring-2 focus:ring-primary/10"
        >
         <option value="">无分组</option>
         {groups.map(g => (
          <option key={g.id} value={g.id}>{g.name}</option>
         ))}
        </select>
       </div>
       <div>
        <label className="block text-xs font-medium text-text-secondary mb-1.5">Token</label>
        <input
         type="password"
         autoComplete="new-password"
         value={form.token}
         onChange={e => setForm({ ...form, token: e.target.value })}
         placeholder={editingId ? '留空则保留现有令牌' : '认证令牌'}
         className="w-full rounded-md border border-border bg-surface-1 px-3 py-2 text-sm outline-none
               transition-all duration-200 hover:border-border-strong
               focus:border-primary focus:ring-2 focus:ring-primary/10"
        />
       </div>
      </div>
      <div className="mt-5 flex items-center justify-end gap-2">
       <button
        disabled={busy}
        onClick={() => setModal(false)}
        className="rounded-md border border-border bg-surface-1 px-3.5 py-2 text-sm font-medium text-text-secondary
              transition-all duration-200 hover:border-border-strong hover:text-text"
       >
        取消
       </button>
       <button
        disabled={busy}
        onClick={save}
        className="rounded-md bg-primary px-3.5 py-2 text-sm font-medium text-root
              transition-all duration-200 hover:bg-primary-hover "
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
