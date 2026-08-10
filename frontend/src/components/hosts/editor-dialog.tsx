import { useRef } from 'react'
import { useDialogFocus } from '../../lib/dialog'
import type { GroupView as AgentGroup } from '../../lib/api-generated'

export type HostForm = { name: string; address: string; token: string; group_id: string }

export function HostEditorDialog({ open, editing, form, groups, busy, onForm, onSave, onClose }: {
  open: boolean
  editing: boolean
  form: HostForm
  groups: AgentGroup[]
  busy: boolean
  onForm: (form: HostForm) => void
  onSave: () => void
  onClose: () => void
}) {
  const modalRef = useRef<HTMLDivElement>(null)
  useDialogFocus(modalRef, open, onClose, busy)

  if (!open) return null
  const set = (patch: Partial<HostForm>) => onForm({ ...form, ...patch })
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 glass" onClick={() => { if (!busy) onClose() }}>
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="host-dialog-title"
        tabIndex={-1}
        className="w-full max-w-md animate-slide-up rounded-lg border border-border bg-surface-1 p-5 shadow-xl"
        onClick={e => e.stopPropagation()}
      >
        <h3 id="host-dialog-title" className="mb-4 text-base font-semibold text-text">{editing ? '编辑主机' : '注册主机'}</h3>
        <div className="space-y-3.5">
          <div>
            <label className="block text-xs font-medium text-text-secondary mb-1.5">名称</label>
            <input
              type="text"
              autoFocus
              value={form.name}
              onChange={e => set({ name: e.target.value })}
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
              onChange={e => set({ address: e.target.value })}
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
              onChange={e => set({ group_id: e.target.value })}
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
              onChange={e => set({ token: e.target.value })}
              placeholder={editing ? '留空则保留现有令牌' : '认证令牌'}
              className="w-full rounded-md border border-border bg-surface-1 px-3 py-2 text-sm outline-none
                    transition-all duration-200 hover:border-border-strong
                    focus:border-primary focus:ring-2 focus:ring-primary/10"
            />
          </div>
        </div>
        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            disabled={busy}
            onClick={onClose}
            className="rounded-md border border-border bg-surface-1 px-3.5 py-2 text-sm font-medium text-text-secondary
                  transition-all duration-200 hover:border-border-strong hover:text-text"
          >
            取消
          </button>
          <button
            disabled={busy}
            onClick={onSave}
            className="rounded-md bg-primary px-3.5 py-2 text-sm font-medium text-root
                  transition-all duration-200 hover:bg-primary-hover "
          >
            保存
          </button>
        </div>
      </div>
    </div>
  )
}
