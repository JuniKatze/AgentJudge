import { useState, useEffect } from 'react'
import type { GroupView as AgentGroup } from '../lib/api-generated'
import { getGroups, createGroup, updateGroup, deleteGroup } from '../lib/api'
import Icon from './Icon'

export default function GroupManager() {
 const [groups, setGroups] = useState<AgentGroup[]>([])
 const [loading, setLoading] = useState(true)
 const [error, setError] = useState<string | null>(null)
 const [creating, setCreating] = useState(false)
 const [newName, setNewName] = useState('')
 const [createSaving, setCreateSaving] = useState(false)
 const [editingId, setEditingId] = useState<string | null>(null)
 const [editName, setEditName] = useState('')
 const [editSaving, setEditSaving] = useState(false)
 const [deleteTarget, setDeleteTarget] = useState<AgentGroup | null>(null)
 const [deleteSaving, setDeleteSaving] = useState(false)

 const fetchGroups = async () => {
  setLoading(true); setError(null)
  try { setGroups(await getGroups()) } catch (e) { setError(e instanceof Error ? e.message : '加载失败') }
  finally { setLoading(false) }
 }
 useEffect(() => { fetchGroups() }, [])

 const handleCreate = async () => {
  const n = newName.trim(); if (!n) return
  setCreateSaving(true)
  try { const g = await createGroup(n); setGroups(p => [...p, g]); setNewName(''); setCreating(false) }
  catch (e) { setError(e instanceof Error ? e.message : '创建失败') }
  finally { setCreateSaving(false) }
 }
 const handleSaveEdit = async (id: string) => {
  const n = editName.trim(); if (!n) return
  setEditSaving(true)
  try { const u = await updateGroup(id, { name: n }); setGroups(p => p.map(g => g.id === id ? u : g)); setEditingId(null); setEditName('') }
  catch (e) { setError(e instanceof Error ? e.message : '更新失败') }
  finally { setEditSaving(false) }
 }
 const handleDelete = async () => {
  if (!deleteTarget) return; setDeleteSaving(true)
  try { await deleteGroup(deleteTarget.id); setGroups(p => p.filter(g => g.id !== deleteTarget.id)); setDeleteTarget(null) }
  catch (e) { setError(e instanceof Error ? e.message : '删除失败') }
  finally { setDeleteSaving(false) }
 }

 if (loading) return <div className="p-6 text-center text-sm text-text-secondary"><span className="inline-flex items-center gap-2"><span className="h-2 w-2 animate-dot-pulse rounded-full bg-accent" />加载中…</span></div>

 return (
  <div className="flex flex-col gap-3">
   {error && <div className="flex items-center justify-between gap-2 rounded-lg border border-signal-red/30 bg-signal-red/5 px-3 py-2 text-xs text-signal-red"><span>{error}</span><button onClick={() => setError(null)} className="shrink-0 rounded p-0.5 hover:bg-signal-red/10">✕</button></div>}

   <div className="flex flex-col gap-1.5">
    {groups.map(g => (
     <div key={g.id} className="group flex items-center gap-2 rounded-lg border border-border bg-surface-1 px-3 py-2 transition-all duration-200 hover:border-accent/30">
      {editingId === g.id ? (
       <>
        <input autoFocus value={editName} onChange={e => setEditName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') handleSaveEdit(g.id); if (e.key === 'Escape') { setEditingId(null); setEditName('') } }} className="min-w-0 flex-1 rounded-lg border border-accent/40 bg-surface-2 px-2.5 py-1 text-sm text-text outline-none" disabled={editSaving} />
        <button onClick={() => handleSaveEdit(g.id)} disabled={editSaving || !editName.trim()} className="rounded-lg bg-accent px-2.5 py-1 text-xs font-semibold text-root hover:bg-accent-hover disabled:opacity-40 transition-all">保存</button>
        <button onClick={() => { setEditingId(null); setEditName('') }} disabled={editSaving} className="rounded-lg border border-border bg-surface-1 px-2.5 py-1 text-xs text-text-secondary hover:text-text disabled:opacity-40 transition-all">取消</button>
       </>
      ) : (
       <>
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent/60" />
        <span className="min-w-0 flex-1 truncate text-sm font-medium text-text">{g.name}</span>
        <button onClick={() => { setEditingId(g.id); setEditName(g.name) }} className="rounded-md px-1.5 py-0.5 text-xs text-text-secondary opacity-0 hover:bg-accent-soft hover:text-accent group-hover:opacity-100 transition-all">编辑</button>
        <button onClick={() => setDeleteTarget(g)} className="rounded-md px-1.5 py-0.5 text-xs text-text-secondary opacity-0 hover:bg-signal-red/5 hover:text-signal-red group-hover:opacity-100 transition-all">删除</button>
       </>
      )}
     </div>
    ))}
    {groups.length === 0 && !creating && <div className="flex flex-col items-center gap-1.5 py-8 text-center"><div className="flex h-9 w-9 items-center justify-center rounded-full bg-surface-2 text-text-muted"><Icon name="groups" size={16} /></div><p className="text-xs text-text-secondary">暂无分组</p></div>}
   </div>

   {creating ? (
    <div className="flex items-center gap-2 rounded-lg border border-accent/30 bg-accent-soft px-3 py-2">
     <input autoFocus value={newName} onChange={e => setNewName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') handleCreate(); if (e.key === 'Escape') { setCreating(false); setNewName('') } }} placeholder="分组名称" className="min-w-0 flex-1 rounded-lg border border-accent/30 bg-surface-2 px-2.5 py-1 text-sm text-text placeholder:text-text-muted outline-none" disabled={createSaving} />
     <button onClick={handleCreate} disabled={createSaving || !newName.trim()} className="rounded-lg bg-accent px-2.5 py-1 text-xs font-semibold text-root hover:bg-accent-hover disabled:opacity-40 transition-all">创建</button>
     <button onClick={() => { setCreating(false); setNewName('') }} disabled={createSaving} className="rounded-lg border border-border bg-surface-1 px-2.5 py-1 text-xs text-text-secondary hover:text-text disabled:opacity-40 transition-all">取消</button>
    </div>
   ) : (
    <button onClick={() => setCreating(true)} className="flex items-center justify-center gap-1.5 rounded-lg border border-dashed border-border py-2.5 text-xs font-medium text-text-muted hover:border-accent/30 hover:text-accent transition-all">+ 新建分组</button>
   )}

   {deleteTarget && (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-text/45" onClick={() => setDeleteTarget(null)}>
     <div className="rounded-xl border border-border bg-surface-1 p-6 shadow-2xl max-w-sm w-full mx-4" onClick={e => e.stopPropagation()}>
      <h3 className="text-sm font-bold text-text mb-2">确认删除</h3>
      <p className="text-xs text-text-secondary mb-4">确定删除分组「{deleteTarget.name}」？此操作不可撤销。</p>
      <div className="flex justify-end gap-2">
       <button onClick={() => setDeleteTarget(null)} disabled={deleteSaving} className="rounded-lg border border-border px-4 py-2 text-xs font-semibold text-text-secondary hover:text-text disabled:opacity-40 transition-all">取消</button>
       <button onClick={handleDelete} disabled={deleteSaving} className="rounded-lg bg-signal-red px-4 py-2 text-xs font-semibold text-white hover:brightness-110 disabled:opacity-40 transition-all">删除</button>
      </div>
     </div>
    </div>
   )}
  </div>
 )
}
