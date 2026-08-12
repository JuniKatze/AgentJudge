import StatusDot from '../StatusDot'
import Icon from '../Icon'
import type { HostView as Host } from '../../lib/api-generated'

export function HostTable({ loading, filtered, emptyText, selectedIds, getGroupName, onToggle, onToggleAll, onConnect, onDisconnect, onEdit, onDelete }: {
  loading: boolean
  filtered: Host[]
  emptyText: string
  selectedIds: Set<string>
  getGroupName: (host: Host) => string
  onToggle: (id: string) => void
  onToggleAll: () => void
  onConnect: (id: string) => void
  onDisconnect: (id: string) => void
  onEdit: (host: Host) => void
  onDelete: (id: string) => void
}) {
  return (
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
                onChange={onToggleAll}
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
                <p className="text-xs text-text-secondary">{emptyText}</p>
              </td>
            </tr>
          ) : (
            filtered.map(h => (
              <tr key={h.id} className="border-b border-border last:border-0 transition-colors hover:bg-surface-2">
                <td className="px-3 py-2.5">
                  <input
                    type="checkbox"
                    checked={selectedIds.has(h.id)}
                    onChange={() => onToggle(h.id)}
                    aria-label={`选择主机 ${h.name}`}
                    className="rounded border-border text-primary focus:ring-primary/20"
                  />
                </td>
                <td className="px-3 py-2.5 font-medium text-text">{h.name}</td>
                <td className="px-3 py-2.5 font-mono text-[13px] text-text-secondary">{h.address}</td>
                <td className="px-3 py-2.5 text-text-secondary">{getGroupName(h)}</td>
                <td className="px-3 py-2.5"><StatusDot state={h.status || 'unconnected'} /></td>
                <td className="px-3 py-2.5 text-right">
                  <div className="flex items-center justify-end gap-1.5">
                    {h.status === 'connected' ? (
                      <button
                        onClick={() => onDisconnect(h.id)}
                        className="rounded border border-warning/30 px-2 py-1 text-[13px] font-medium text-signal-amber transition-all duration-200 hover:bg-signal-amber/10"
                      >
                        断开
                      </button>
                    ) : (
                      <button
                        onClick={() => onConnect(h.id)}
                        className="rounded border border-accent/30 px-2 py-1 text-[13px] font-medium text-primary transition-all duration-200 hover:bg-accent/10"
                      >
                        连接
                      </button>
                    )}
                    <button
                      onClick={() => onEdit(h)}
                      className="rounded border border-border px-2 py-1 text-[13px] font-medium text-text-secondary transition-all duration-200 hover:border-border-strong hover:text-text"
                    >
                      编辑
                    </button>
                    <button
                      onClick={() => onDelete(h.id)}
                      className="rounded border border-danger/30 px-2 py-1 text-[13px] font-medium text-signal-red transition-all duration-200 hover:bg-signal-red/10"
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
  )
}
