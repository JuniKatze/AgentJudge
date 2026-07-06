import { NavLink } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { MStripe, StatusPlate } from './bmw'
import { getHosts } from '../lib/api'
import { useDash } from '../lib/dash'

const TABS = [
  { to: '/cluster', label: '集群总览' },
  { to: '/', label: '实时流', end: true },
  { to: '/audit', label: '审计统计' },
  { to: '/rules', label: '规则管理' },
  { to: '/policy', label: '策略仲裁' },
  { to: '/settings', label: '设置' },
]

function tab({ isActive }: { isActive: boolean }) {
  return `relative py-2 text-[13px] transition-colors ${isActive ? 'text-ink' : 'text-mid hover:text-ink'}`
}

export function Header({ connected }: { connected: boolean; toolCount: number; apiCount: number }) {
  const { state } = useDash()
  const { data: hosts = [] } = useQuery({ queryKey: ['hosts'], queryFn: getHosts })
  const enabledHosts = hosts.filter((h) => h.enabled !== false)
  const online = enabledHosts.filter((h) => (state.statuses[h.id] ?? h.status) === 'connected').length

  // Two distinct links: browser↔dashboard (console) and dashboard↔hosts (cluster).
  const consoleStatus = connected
    ? { label: '控制台在线', dot: 'sgreen' as const }
    : { label: '后台离线', dot: 'sred' as const }
  const clusterStatus =
    enabledHosts.length === 0
      ? { label: '无主机', dot: 'low' as const }
      : online > 0
        ? { label: `集群 ${online}/${enabledHosts.length}`, dot: 'sgreen' as const }
        : { label: '主机离线', dot: 'samber' as const }

  return (
    <header className="flex h-16 shrink-0 items-center justify-between gap-6 border-b border-line bg-canvas px-8">
      {/* Wordmark + M block-mark (wide enough for 3 visible tricolor bands) */}
      <div className="flex items-center gap-3.5">
        <div className="leading-none">
          <div className="text-[15px] font-bold uppercase tracking-[0.06em] text-ink">守约 SkillGuard</div>
          <div className="mt-1 text-[9px] font-medium uppercase tracking-eyebrow text-low">Agent Skill Security</div>
        </div>
        <MStripe className="h-4 w-16" />
      </div>

      {/* Nav tabs */}
      <nav className="hidden items-center gap-7 md:flex">
        {TABS.map((t) => (
          <NavLink key={t.to} to={t.to} end={t.end} className={tab}>
            {({ isActive }) => (
              <>
                {t.label}
                {isActive && <MStripe className="absolute -bottom-[1px] left-0 h-[2px] w-full" />}
              </>
            )}
          </NavLink>
        ))}
      </nav>

      {/* Right cluster — two-layer link status */}
      <div className="flex items-center gap-3">
        <StatusPlate label={consoleStatus.label} dot={consoleStatus.dot} />
        <StatusPlate label={clusterStatus.label} dot={clusterStatus.dot} />
        <span className="flex h-8 w-8 items-center justify-center rounded-full border border-line text-mid" aria-hidden>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6">
            <circle cx="12" cy="8" r="4" /><path d="M4 20c0-4 4-6 8-6s8 2 8 6" />
          </svg>
        </span>
      </div>
    </header>
  )
}
