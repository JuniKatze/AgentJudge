import type { GroupView as AgentGroup } from '../../lib/api-generated'

export function BatchActionBar({ count, busy, groups, onConnect, onDisconnect, onDelete, onGroup }: {
  count: number
  busy: boolean
  groups: AgentGroup[]
  onConnect: () => void
  onDisconnect: () => void
  onDelete: () => void
  onGroup: (groupId: string) => void
}) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded-md border border-primary/20 bg-accent-soft px-3 py-2">
      <span className="text-xs font-semibold text-primary">已选择 {count} 台</span>
      <button
        onClick={onConnect}
        disabled={busy}
        className="rounded-md border border-accent/30 px-3 py-1 text-xs font-medium text-primary transition-all duration-200 hover:bg-accent/10"
      >
        批量连接
      </button>
      <button
        onClick={onDisconnect}
        disabled={busy}
        className="rounded-md border border-warning/30 px-3 py-1 text-xs font-medium text-signal-amber transition-all duration-200 hover:bg-signal-amber/10"
      >
        批量断开
      </button>
      <button
        onClick={onDelete}
        disabled={busy}
        className="rounded-md border border-danger/30 px-3 py-1 text-xs font-medium text-signal-red transition-all duration-200 hover:bg-signal-red/10"
      >
        批量删除
      </button>
      <select
        onChange={e => { onGroup(e.target.value); e.target.value = '' }}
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
  )
}
