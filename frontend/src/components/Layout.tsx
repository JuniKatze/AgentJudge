import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import Icon, { type IconName } from './Icon'
import { useDash } from '../lib/dash-context'
import { useAuth } from '../lib/auth-context'
import { adminAvatarUrl, getSkillScan } from '../lib/api'
import { toast } from '../lib/toast-store'
import brandLogo from '../assets/brand-logo.jpg'

type NavGroupId = 'tracking' | 'governance' | 'connections' | 'system'

const NAV_GROUPS: Array<{
  id: NavGroupId
  label: string
  icon: IconName
  pathPrefix: string
  firstTo: string
  items: Array<{ to: string; label: string; icon: IconName }>
}> = [
  {
    id: 'tracking',
    label: '追踪',
    icon: 'audit',
    pathPrefix: '/',
    firstTo: '/events',
    items: [
      { to: '/events', label: '事件台账', icon: 'overview' },
      { to: '/sessions', label: '会话审计', icon: 'audit' },
    ],
  },
  {
    id: 'governance',
    label: '治理',
    icon: 'rules',
    pathPrefix: '/governance',
    firstTo: '/governance/rules',
    items: [
      { to: '/governance/rules', label: '规则与策略', icon: 'rules' },
      { to: '/governance/skills', label: 'Skill 治理', icon: 'skills' },
    ],
  },
  {
    id: 'connections',
    label: '接入管理',
    icon: 'hosts',
    pathPrefix: '/connections',
    firstTo: '/connections/hosts',
    items: [
      { to: '/connections/hosts', label: '主机', icon: 'hosts' },
      { to: '/connections/groups', label: '主机组', icon: 'groups' },
      { to: '/connections/models', label: '模型服务', icon: 'database' },
    ],
  },
  {
    id: 'system',
    label: '系统',
    icon: 'settings',
    pathPrefix: '/system',
    firstTo: '/system/protection',
    items: [
      { to: '/system/protection', label: '防护设置', icon: 'shield' },
      { to: '/system/notifications', label: '通知集成', icon: 'bell' },
      { to: '/system/users', label: '用户权限', icon: 'user' },
      { to: '/system/status', label: '运行状态', icon: 'pulse' },
    ],
  },
]

const NAV_GROUP_STORAGE_KEY = 'agentjudge.nav-groups.v1'

function initialNavGroups(): Record<NavGroupId, boolean> {
  const fallback = { tracking: false, governance: false, connections: false, system: false }
  if (typeof window === 'undefined') return fallback
  try {
    return { ...fallback, ...JSON.parse(window.localStorage.getItem(NAV_GROUP_STORAGE_KEY) || '{}') }
  } catch {
    return fallback
  }
}

type BreadcrumbItem = { label: string; to?: string; title?: string }

const BREAD: Record<string, BreadcrumbItem[]> = {
  '/events': [{ label: '追踪' }, { label: '事件台账' }],
  '/sessions': [{ label: '追踪' }, { label: '会话审计' }],
  '/governance/rules': [{ label: '治理' }, { label: '规则与策略' }],
  '/governance/trial': [{ label: '治理' }, { label: '规则与策略', to: '/governance/rules' }, { label: '策略试运行' }],
  '/governance/skills': [{ label: '治理' }, { label: 'Skill 治理' }],
  '/connections/hosts': [{ label: '接入管理' }, { label: '主机' }],
  '/connections/groups': [{ label: '接入管理' }, { label: '主机组' }],
  '/connections/models': [{ label: '接入管理' }, { label: '模型服务' }],
  '/system/protection': [{ label: '系统' }, { label: '防护设置' }],
  '/system/notifications': [{ label: '系统' }, { label: '通知集成' }],
  '/system/users': [{ label: '系统' }, { label: '用户权限' }],
  '/system/status': [{ label: '系统' }, { label: '运行状态' }],
}

function useBreadcrumb() {
  const { pathname } = useLocation()
  const skillMatch = pathname.match(/^\/governance\/skills\/([^/]+)$/)
  const skillScanId = skillMatch ? decodeURIComponent(skillMatch[1]) : ''
  const { data: skillScan } = useQuery({
    queryKey: ['skill-scan', skillScanId],
    queryFn: () => getSkillScan(skillScanId),
    enabled: Boolean(skillScanId),
    staleTime: 30_000,
  })

  return useMemo(() => {
    if (skillScanId) {
      const identity = skillScan ? `${skillScan.name} · ${skillScan.hash}` : `扫描 #${skillScanId}`
      return [
        { label: '治理' },
        { label: 'Skill 治理', to: '/governance/skills' },
        { label: identity, title: identity },
      ]
    }
    const auditMatch = pathname.match(/^\/sessions\/([^/]+)$/)
    if (auditMatch) {
      const sessionId = decodeURIComponent(auditMatch[1])
      return [
        { label: '追踪' },
        { label: '会话审计', to: '/sessions' },
        { label: sessionId, title: sessionId },
      ]
    }
    return BREAD[pathname]
      || Object.entries(BREAD).find(([path]) => pathname.startsWith(path))?.[1]
      || BREAD['/events']
  }, [pathname, skillScan, skillScanId])
}

export default function Layout({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(() => typeof window !== 'undefined' && window.innerWidth < 900)
  const [navGroupsCollapsed, setNavGroupsCollapsed] = useState(initialNavGroups)
  const [noticeOpen, setNoticeOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [signingOut, setSigningOut] = useState(false)
  const { connected, protocolError } = useDash()
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const bc = useBreadcrumb()
  const canAdmin = !user?.role || user.role === 'admin'
  const visibleGroups = NAV_GROUPS
    .filter((group) => group.id !== 'connections' || canAdmin)
    .map((group) => (
      group.id === 'system' && !canAdmin
        ? { ...group, firstTo: '/system/status', items: group.items.filter((item) => item.to === '/system/status') }
        : group
    ))

  useEffect(() => {
    const onResize = () => {
      if (window.innerWidth < 720) setCollapsed(true)
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  useEffect(() => {
    window.localStorage.setItem(NAV_GROUP_STORAGE_KEY, JSON.stringify(navGroupsCollapsed))
  }, [navGroupsCollapsed])

  const toggleNavGroup = (id: NavGroupId) => {
    setNavGroupsCollapsed((value) => ({ ...value, [id]: !value[id] }))
  }

  const signOut = async () => {
    if (signingOut) return
    setSigningOut(true)
    setAccountOpen(false)
    try {
      await logout()
      navigate('/login', { replace: true })
    } catch (error) {
      toast(error instanceof Error ? error.message : '退出失败', 'error')
    } finally {
      setSigningOut(false)
    }
  }

  const initial = user?.username.trim().charAt(0).toUpperCase() || 'A'

  return (
    <div className="flex h-screen min-h-0 overflow-hidden bg-bg text-text">
      <aside
        className="relative z-20 flex h-full shrink-0 flex-col border-r border-sidebar-border bg-surface-0 transition-[width] duration-200 ease-out"
        style={{ width: collapsed ? 68 : 232 }}
      >
        <div className={`flex h-[52px] shrink-0 items-center border-b border-sidebar-border ${collapsed ? 'justify-center px-2' : 'px-3.5'}`}>
          {collapsed ? (
            <button
              type="button"
              onClick={() => setCollapsed(false)}
              className="flex h-8 w-8 items-center justify-center rounded-full border border-sidebar-border bg-card text-primary transition-colors hover:border-border-strong"
              aria-label="展开目录"
            >
              <img src={brandLogo} alt="" className="h-6 w-6 rounded-md object-cover" />
            </button>
          ) : (
            <>
              <NavLink to="/events" className="flex min-w-0 flex-1 items-center gap-2.5">
                <img src={brandLogo} alt="" className="h-7 w-7 shrink-0 rounded-md object-cover" />
                <span className="truncate text-[15px] font-bold tracking-[-0.02em] text-text">AgentJudge</span>
              </NavLink>
              <button
                type="button"
                onClick={() => setCollapsed(true)}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-sidebar-border bg-card text-sidebar-muted transition-colors hover:border-border-strong hover:text-primary"
                aria-label="收起目录"
              >
                <Icon name="left" size={13} />
              </button>
            </>
          )}
        </div>

        <nav className="flex-1 overflow-y-auto px-2.5 py-3.5" aria-label="主导航">
          {visibleGroups.map((group, index) => {
            const visibleItems = group.items
            const groupActive = group.id === 'tracking'
              ? pathname === '/events' || pathname.startsWith('/sessions')
              : pathname.startsWith(group.pathPrefix)
            const groupCollapsed = navGroupsCollapsed[group.id]

            if (collapsed) {
              return (
                <NavLink
                  key={group.id}
                  to={visibleItems[0]?.to || group.firstTo}
                  title={group.label}
                  aria-label={group.label}
                  className={`mb-1.5 flex h-10 items-center justify-center rounded-lg border transition-colors duration-150 ${
                    groupActive
                      ? 'border-primary/40 bg-primary-pale text-primary'
                      : 'border-transparent text-sidebar-text hover:bg-card hover:text-text'
                  }`}
                >
                  <Icon name={group.icon} size={17} />
                </NavLink>
              )
            }

            return (
              <section key={group.id} className={index > 0 ? 'mt-2.5' : ''} aria-label={group.label}>
                <button
                  type="button"
                  onClick={() => toggleNavGroup(group.id)}
                  className="flex h-7 w-full items-center px-2.5 text-[10px] font-bold tracking-[0.1em] text-sidebar-text transition-colors duration-150 hover:text-text"
                  aria-expanded={!groupCollapsed}
                  aria-controls={`nav-group-${group.id}`}
                >
                  <span className="min-w-0 flex-1 truncate text-left">{group.label}</span>
                  <Icon
                    name="chevron-down"
                    size={9}
                    className={`shrink-0 text-sidebar-muted transition-transform duration-150 ${groupCollapsed ? '-rotate-90' : ''}`}
                  />
                </button>

                {!groupCollapsed && (
                  <div id={`nav-group-${group.id}`} className="mt-0.5 space-y-0.5">
                    {visibleItems.map((item) => (
                      <NavLink
                        key={item.to}
                        to={item.to}
                        className={({ isActive }) => `flex h-10 items-center gap-2.5 rounded-lg border px-2.5 text-[13px] transition-colors duration-150 ${
                          isActive
                            ? 'border-primary/40 bg-primary-pale font-semibold text-primary'
                            : 'border-transparent text-sidebar-text hover:bg-card hover:text-text'
                        }`}
                      >
                        <Icon name={item.icon} size={15} className="shrink-0" />
                        <span className="truncate">{item.label}</span>
                      </NavLink>
                    ))}
                  </div>
                )}
              </section>
            )
          })}
        </nav>

        <div className={`shrink-0 p-2.5 ${collapsed ? 'px-2' : ''}`}>
          <div className={`flex h-10 items-center rounded-full border border-sidebar-border bg-card px-3 ${collapsed ? 'justify-center px-0' : 'justify-between'}`}>
            <div className="flex min-w-0 items-center gap-2">
              <span className={`h-2 w-2 shrink-0 rounded-full ${connected ? 'bg-success' : 'bg-danger'}`} />
              {!collapsed && <span className="truncate text-[11px] text-sidebar-text">{protocolError ? '实时消息协议异常' : connected ? '实时通道已连接' : '实时通道断开'}</span>}
            </div>
            {!collapsed && <span className="text-[9px] font-semibold tracking-[0.08em] text-sidebar-muted">{protocolError ? 'ERROR' : connected ? 'OPEN' : 'CLOSED'}</span>}
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col bg-bg">
        <header className="relative z-20 flex h-[52px] shrink-0 items-center justify-between border-b border-border bg-card px-5 md:px-6">
          <nav className="flex min-w-0 flex-1 items-center gap-2 overflow-hidden pr-5 text-[13px]" aria-label="面包屑">
            {bc.map((item, index) => (
              <div key={`${item.label}-${index}`} className={`flex min-w-0 items-center gap-2 ${index === bc.length - 1 ? 'flex-1' : 'shrink-0'}`}>
                {index > 0 && <span className="shrink-0 text-text-muted">/</span>}
                {item.to ? (
                  <NavLink to={item.to} className="truncate text-text-secondary transition-colors hover:text-primary" title={item.title}>{item.label}</NavLink>
                ) : (
                  <span className={`truncate ${index === bc.length - 1 ? 'font-semibold text-text' : 'text-text-secondary'}`} title={item.title}>{item.label}</span>
                )}
              </div>
            ))}
          </nav>
          <div className="flex shrink-0 items-center gap-4">
            <div className="relative">
              <button type="button" onClick={() => { setNoticeOpen((value) => !value); setAccountOpen(false) }} className="relative flex h-8 w-8 items-center justify-center rounded-full text-text-secondary hover:bg-bg-subtle hover:text-primary" aria-label="通知" aria-expanded={noticeOpen}>
                <Icon name="bell" size={17} />
              </button>
              {noticeOpen && <div className="absolute right-0 top-10 w-64 rounded-md border border-border bg-card p-4 text-xs text-text-secondary shadow-lg"><div className="font-semibold text-text">通知</div><div className="mt-4 text-center text-text-muted">暂无未读通知</div></div>}
            </div>
            <div className="relative">
              <button type="button" onClick={() => { setAccountOpen((value) => !value); setNoticeOpen(false) }} className="flex items-center gap-2 text-[13px] text-text-secondary" aria-label="管理员菜单" aria-expanded={accountOpen}>
                {user?.hasAvatar
                  ? <img src={adminAvatarUrl(user)} alt="" className="h-7 w-7 rounded-full border border-border object-cover" />
                  : <span className="flex h-7 w-7 items-center justify-center rounded-full bg-primary text-xs font-semibold text-white">{initial}</span>}
                <span className="hidden max-w-32 truncate sm:inline">{user?.username || 'admin'}</span>
                <Icon name="chevron-down" size={11} />
              </button>
              {accountOpen && <div className="absolute right-0 top-10 w-52 rounded-md border border-border bg-card p-2 text-xs shadow-lg"><div className="border-b border-border px-2 py-2"><div className="truncate font-semibold text-text">{user?.username || 'admin'}</div><div className="mt-0.5 truncate text-[10px] text-text-muted">{user?.role === 'auditor' ? '安全审计员' : '管理员'}</div></div>{canAdmin && <NavLink to="/system/users" onClick={() => setAccountOpen(false)} className="mt-1 flex items-center gap-2 rounded px-2 py-2 text-text-secondary hover:bg-primary-pale hover:text-primary"><Icon name="settings" size={13} />账户与权限</NavLink>}<button type="button" disabled={signingOut} onClick={() => void signOut()} className="mt-0.5 flex w-full items-center gap-2 rounded px-2 py-2 text-left text-text-secondary hover:bg-danger-light hover:text-danger disabled:opacity-50"><Icon name="disconnect" size={13} />{signingOut ? '正在退出…' : '退出系统'}</button></div>}
            </div>
          </div>
        </header>

        <main className="min-h-0 flex-1 overflow-auto bg-card">
          <div className="page-enter min-h-full">{children}</div>
        </main>
      </div>
    </div>
  )
}
