import { useState, useEffect } from 'react'
import type { AgentGroup } from '../lib/types'
import { getGroups, createGroup, updateGroup, deleteGroup } from '../lib/api'

export default function GroupManager() {
  const [groups, setGroups] = useState<AgentGroup[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // Create
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [createSaving, setCreateSaving] = useState(false)

  // Edit
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editName, setEditName] = useState('')
  const [editSaving, setEditSaving] = useState(false)

  // Delete
  const [deleteTarget, setDeleteTarget] = useState<AgentGroup | null>(null)
  const [deleteSaving, setDeleteSaving] = useState(false)

  const fetchGroups = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await getGroups()
      setGroups(data)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载分组失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchGroups()
  }, [])

  const handleCreate = async () => {
    const name = newName.trim()
    if (!name) return
    setCreateSaving(true)
    try {
      const g = await createGroup(name)
      setGroups(prev => [...prev, g])
      setNewName('')
      setCreating(false)
    } catch (e) {
      setError(e instanceof Error ? e.message : '创建分组失败')
    } finally {
      setCreateSaving(false)
    }
  }

  const startEditing = (g: AgentGroup) => {
    setEditingId(g.id)
    setEditName(g.name)
  }

  const cancelEditing = () => {
    setEditingId(null)
    setEditName('')
  }

  const handleSaveEdit = async (id: string) => {
    const name = editName.trim()
    if (!name) return
    setEditSaving(true)
    try {
      const updated = await updateGroup(id, { name })
      setGroups(prev => prev.map(g => (g.id === id ? updated : g)))
      setEditingId(null)
      setEditName('')
    } catch (e) {
      setError(e instanceof Error ? e.message : '更新分组失败')
    } finally {
      setEditSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget) return
    setDeleteSaving(true)
    try {
      await deleteGroup(deleteTarget.id)
      setGroups(prev => prev.filter(g => g.id !== deleteTarget.id))
      setDeleteTarget(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : '删除分组失败')
    } finally {
      setDeleteSaving(false)
    }
  }

  if (loading) {
    return (
      <div className="p-4 text-center text-text-secondary text-sm">
        加载中...
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-3">
      {/* Error banner */}
      {error && (
        <div className="flex items-center justify-between text-xs text-danger bg-danger/10 rounded-lg px-3 py-2">
          <span>{error}</span>
          <button
            onClick={() => setError(null)}
            className="text-danger hover:opacity-70 ml-2 shrink-0"
          >
            ✕
          </button>
        </div>
      )}

      {/* Group list */}
      <div className="flex flex-col gap-1">
        {groups.map(g => (
          <div
            key={g.id}
            className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white border border-border
                       hover:border-primary/25 transition-colors duration-150 group"
          >
            {editingId === g.id ? (
              <>
                <input
                  autoFocus
                  value={editName}
                  onChange={e => setEditName(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter') handleSaveEdit(g.id)
                    if (e.key === 'Escape') cancelEditing()
                  }}
                  className="flex-1 min-w-0 text-sm px-2 py-1 rounded border border-primary/40
                             outline-none focus:border-primary focus:ring-1 focus:ring-primary/20
                             bg-bg"
                  disabled={editSaving}
                />
                <button
                  onClick={() => handleSaveEdit(g.id)}
                  disabled={editSaving || !editName.trim()}
                  className="text-xs text-primary hover:text-primary-hover disabled:opacity-40
                             px-1.5 py-0.5 rounded hover:bg-primary/5 transition-colors"
                >
                  保存
                </button>
                <button
                  onClick={cancelEditing}
                  disabled={editSaving}
                  className="text-xs text-text-secondary hover:text-text disabled:opacity-40
                             px-1.5 py-0.5 rounded hover:bg-black/5 transition-colors"
                >
                  取消
                </button>
              </>
            ) : (
              <>
                <span className="flex-1 min-w-0 text-sm text-text truncate">{g.name}</span>
                <button
                  onClick={() => startEditing(g)}
                  className="text-xs text-text-secondary hover:text-primary opacity-0 group-hover:opacity-100
                             px-1.5 py-0.5 rounded hover:bg-primary/5 transition-all"
                >
                  编辑
                </button>
                <button
                  onClick={() => setDeleteTarget(g)}
                  className="text-xs text-text-secondary hover:text-danger opacity-0 group-hover:opacity-100
                             px-1.5 py-0.5 rounded hover:bg-danger/5 transition-all"
                >
                  删除
                </button>
              </>
            )}
          </div>
        ))}

        {groups.length === 0 && !creating && (
          <div className="text-xs text-text-secondary text-center py-4">
            暂无分组
          </div>
        )}
      </div>

      {/* Create section */}
      {creating ? (
        <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white border border-primary/25">
          <input
            autoFocus
            value={newName}
            onChange={e => setNewName(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') handleCreate()
              if (e.key === 'Escape') { setCreating(false); setNewName('') }
            }}
            placeholder="输入分组名称"
            className="flex-1 min-w-0 text-sm px-2 py-1 rounded border border-primary/40
                       outline-none focus:border-primary focus:ring-1 focus:ring-primary/20
                       bg-bg placeholder:text-text-secondary/60"
            disabled={createSaving}
          />
          <button
            onClick={handleCreate}
            disabled={createSaving || !newName.trim()}
            className="text-xs text-primary hover:text-primary-hover disabled:opacity-40
                       px-1.5 py-0.5 rounded hover:bg-primary/5 transition-colors"
          >
            保存
          </button>
          <button
            onClick={() => { setCreating(false); setNewName('') }}
            disabled={createSaving}
            className="text-xs text-text-secondary hover:text-text disabled:opacity-40
                       px-1.5 py-0.5 rounded hover:bg-black/5 transition-colors"
          >
            取消
          </button>
        </div>
      ) : (
        <button
          onClick={() => setCreating(true)}
          className="flex items-center justify-center gap-1 w-full py-2 rounded-lg
                     text-xs text-primary border border-dashed border-primary/30
                     hover:border-primary/50 hover:bg-primary/[0.03] transition-colors"
        >
          <span className="text-sm leading-none">＋</span>
          <span>创建分组</span>
        </button>
      )}

      {/* Delete confirmation dialog */}
      {deleteTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <div className="bg-white rounded-xl shadow-xl border border-border p-6 max-w-sm w-full mx-4">
            <p className="text-sm text-text mb-1">确认删除</p>
            <p className="text-xs text-text-secondary mb-5">
              确定要删除分组「{deleteTarget.name}」吗？此操作不可撤销。
            </p>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setDeleteTarget(null)}
                disabled={deleteSaving}
                className="text-xs text-text-secondary hover:text-text px-3 py-1.5 rounded-lg
                           hover:bg-bg transition-colors"
              >
                取消
              </button>
              <button
                onClick={handleDelete}
                disabled={deleteSaving}
                className="text-xs text-white bg-danger hover:opacity-90 px-3 py-1.5 rounded-lg
                           transition-opacity disabled:opacity-50"
              >
                {deleteSaving ? '删除中...' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
