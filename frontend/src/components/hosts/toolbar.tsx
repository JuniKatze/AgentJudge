import Icon from '../Icon'
import type { GroupView as AgentGroup } from '../../lib/api-generated'

export function HostToolbar({ search, statusFilter, groupFilter, groups, onSearch, onStatus, onGroup, onAdd }: {
  search: string
  statusFilter: string
  groupFilter: string
  groups: AgentGroup[]
  onSearch: (value: string) => void
  onStatus: (value: string) => void
  onGroup: (value: string) => void
  onAdd: () => void
}) {
  return (
    <div className="mb-3 flex min-h-9 flex-wrap items-center gap-2">
      <div className="relative w-full sm:w-64 lg:w-72">
        <input
          type="text"
          placeholder="搜索名称或地址..."
          value={search}
          onChange={e => onSearch(e.target.value)}
          className="h-10 w-full rounded-md border border-border bg-surface-1 pl-8 pr-3 text-sm outline-none
                transition-all duration-200 hover:border-border-strong
                focus:border-primary focus:ring-2 focus:ring-primary/10"
        />
        <Icon name="search" size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-muted" />
      </div>
      <select
        value={statusFilter}
        onChange={e => onStatus(e.target.value)}
        className="h-10 rounded-md border border-border bg-surface-1 px-3 text-sm outline-none transition-all duration-200
              hover:border-border-strong focus:border-primary focus:ring-2 focus:ring-primary/10"
      >
        <option value="all">全部状态</option>
        <option value="online">在线</option>
        <option value="offline">离线</option>
      </select>
      <select
        value={groupFilter}
        onChange={e => onGroup(e.target.value)}
        className="h-10 rounded-md border border-border bg-surface-1 px-3 text-sm outline-none transition-all duration-200
              hover:border-border-strong focus:border-primary focus:ring-2 focus:ring-primary/10"
      >
        <option value="all">全部分组</option>
        {groups.map(g => (
          <option key={g.id} value={g.id}>{g.name}</option>
        ))}
      </select>
      <button
        onClick={onAdd}
        className="ml-auto flex h-10 items-center gap-1.5 rounded-md bg-primary px-4 text-sm font-medium text-root
              transition-all duration-200 hover:bg-primary-hover "
      >
        <Icon name="plus" size={14} />
        注册主机
      </button>
    </div>
  )
}
