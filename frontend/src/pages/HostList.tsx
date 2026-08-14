import { useEffect, useState, useCallback } from 'react'
import { getHosts, addHost, updateHost, deleteHost, connectHost, disconnectHost, getGroups } from '../lib/api'
import type { HostView as Host, GroupView as AgentGroup } from '../lib/api-generated'
import PageHeader from '../components/PageHeader'
import { HostToolbar } from '../components/hosts/toolbar'
import { BatchActionBar } from '../components/hosts/batch-bar'
import { HostTable } from '../components/hosts/table'
import { HostEditorDialog, type HostForm } from '../components/hosts/editor-dialog'

const EMPTY_FORM: HostForm = { name: '', address: '', token: '', group_id: '' }

export default function HostList() {
 const [hosts, setHosts] = useState<Host[]>([])
 const [groups, setGroups] = useState<AgentGroup[]>([])
 const [search, setSearch] = useState('')
 const [statusFilter, setStatusFilter] = useState('all')
 const [groupFilter, setGroupFilter] = useState('all')
 const [modal, setModal] = useState(false)
 const [form, setForm] = useState<HostForm>(EMPTY_FORM)
 const [editingId, setEditingId] = useState<string | null>(null)
 const [error, setError] = useState('')
 const [loading, setLoading] = useState(true)
 const [busy, setBusy] = useState(false)
 const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())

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

 const batchConnect = async () => { await runBatch('批量连接', connectHost) }
 const batchDisconnect = async () => { await runBatch('批量断开', disconnectHost) }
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
  setForm(EMPTY_FORM)
  setEditingId(null)
  setError('')
  setModal(true)
 }

 const openEdit = (h: Host) => {
  // 连接令牌只写不读（后端从不回传），编辑时需重新录入。
  setForm({ name: h.name, address: h.address, token: '', group_id: h.group_id || '' })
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
  <div className="min-h-full p-6 md:p-8" data-testid="page-hosts">
   <PageHeader title="主机">
    注册和管理接入 AgentJudge 的主机。
   </PageHeader>

   <HostToolbar
     search={search}
     statusFilter={statusFilter}
     groupFilter={groupFilter}
     groups={groups}
     onSearch={setSearch}
     onStatus={setStatusFilter}
     onGroup={setGroupFilter}
     onAdd={openAdd}
   />

   {error && (
    <div role="alert" className="mb-3 flex items-center justify-between gap-3 rounded-md border border-danger/20 bg-signal-red/5 px-3 py-2 text-xs text-signal-red">
     <span>{error}</span>
     <button type="button" onClick={() => void refresh()} className="shrink-0 font-semibold text-primary">重新加载</button>
    </div>
   )}

   {selectedIds.size > 0 && (
    <BatchActionBar
      count={selectedIds.size}
      busy={busy}
      groups={groups}
      onConnect={() => void batchConnect()}
      onDisconnect={() => void batchDisconnect()}
      onDelete={() => void batchDelete()}
      onGroup={(id) => void batchSetGroup(id)}
    />
   )}

   <HostTable
     loading={loading}
     filtered={filtered}
     emptyText={hosts.length === 0 ? '暂无主机，请注册' : '无匹配结果'}
     selectedIds={selectedIds}
     getGroupName={getGroupName}
     onToggle={toggleSelect}
     onToggleAll={toggleSelectAll}
     onConnect={(id) => void runBatch('连接', connectHost, [id])}
     onDisconnect={(id) => void runBatch('断开', disconnectHost, [id])}
     onEdit={openEdit}
     onDelete={(id) => void remove(id)}
   />

   <HostEditorDialog
     open={modal}
     editing={editingId != null}
     form={form}
     groups={groups}
     busy={busy}
     onForm={setForm}
     onSave={() => void save()}
     onClose={() => setModal(false)}
   />
  </div>
 )
}
