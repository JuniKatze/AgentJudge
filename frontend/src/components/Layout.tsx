import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import Icon, { type IconName } from './Icon'
import { useDash } from '../lib/dash-context'
import { useAuth } from '../lib/auth-context'
import { adminAvatarUrl, getSkillScan } from '../lib/api'
import { toast } from '../lib/toast-store'
import brandLogo from '../assets/brand-logo.jpg'

type NavGroupId = 'supervision' | 'reports' | 'audit' | 'settings'

const NAV_GROUPS: Array<{
  id: NavGroupId
  label: string
  icon: IconName
  pathPrefix: string
  firstTo: string
  items: Array<{ to: string; label: string; icon: IconName }>
}> = [
  {
    id: 'supervision',
    label: '监管',
    icon: 'shield',
    pathPrefix: '/supervision',
    firstTo: '/supervision/approvals',
    items: [
      { to: '/supervision/approvals', label: '自动裁决与复核', icon: 'overview' },
      { to: '/supervision/calibration', label: 'Watcher 校准', icon: 'pulse' },
      { to: '/supervision/rules', label: '规则学习', icon: 'rules' },
      { to: '/supervision/trial', label: '策略试运行', icon: 'bolt' },
      { to: '/supervision/providers', label: '模型服务', icon: 'database' },
    ],
  },
  {
    id: 'reports',
    label: '报告',
    icon: 'skills',
    pathPrefix: '/reports',
    firstTo: '/reports/skills',
    items: [{ to: '/reports/skills', label: 'Skill 报告', icon: 'skills' }],
  },
  {
    id: 'audit',
    label: '审计',
    icon: 'audit',
    pathPrefix: '/audit',
    firstTo: '/audit/sessions',
    items: [{ to: '/audit/sessions', label: '会话审计', icon: 'audit' }],
  },
  {
    id: 'settings',
    label: '设置',
    icon: 'settings',
    pathPrefix: '/settings',
    firstTo: '/settings/hosts',
    items: [
      { to: '/settings/hosts', label: '主机', icon: 'hosts' },
      { to: '/settings/groups', label: '主机组', icon: 'groups' },
      { to: '/settings/system', label: '系统', icon: 'settings' },
      { to: '/settings/selfcheck', label: '系统自检', icon: 'pulse' },
    ],
  },
]

const NAV_GROUP_STORAGE_KEY = 'agentjudge.nav-groups.v1'

function initialNavGroups(): Record<NavGroupId, boolean> {
  const fallback = { supervision: false, reports: false, audit: false, settings: false }
  if (typeof window === 'undefined') return fallback
  try {
    return { ...fallback, ...JSON.parse(window.localStorage.getItem(NAV_GROUP_STORAGE_KEY) || '{}') }
  } catch {
    return fallback
  }
}

type BreadcrumbItem = { label: string; to?: string; title?: string }

const BREAD: Record<string, BreadcrumbItem[]> = {
  '/reports/skills': [{ label: '报告' }, { label: 'Skill 报告' }],
  '/supervision/approvals': [{ label: '监管' }, { label: '自动裁决与复核' }],
  '/supervision/rules': [{ label: '监管' }, { label: '规则学习与治理' }],
  '/supervision/trial': [{ label: '监管' }, { label: '策略试运行' }],
  '/supervision/providers': [{ label: '监管' }, { label: '模型服务' }],
  '/audit/sessions': [{ label: '审计' }, { label: '会话审计' }],
  '/settings/hosts': [{ label: '设置' }, { label: '主机' }],
  '/settings/groups': [{ label: '设置' }, { label: '主机组' }],
  '/settings/system': [{ label: '设置' }, { label: '系统' }],
  '/settings/system/watcher': [{ label: '设置' }, { label: '系统', to: '/settings/system' }, { label: 'Watcher 与策略' }],
  '/settings/system/notify': [{ label: '设置' }, { label: '系统', to: '/settings/system' }, { label: '通知与集成' }],
  '/settings/system/account': [{ label: '设置' }, { label: '系统', to: '/settings/system' }, { label: '管理员账户' }],
  '/settings/selfcheck': [{ label: '设置' }, { label: '系统自检' }],
}

function useBreadcrumb() {
  const { pathname } = useLocation()
  const skillMatch = pathname.match(/^\/reports\/skills\/([^/]+)$/)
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
        { label: '报告' },
        { label: 'Skill 报告', to: '/reports/skills' },
        { label: identity, title: identity },
      ]
    }
    const auditMatch = pathname.match(/^\/audit\/sessions\/([^/]+)$/)
    if (auditMatch) {
      const sessionId = decodeURIComponent(auditMatch[1])
      return [
        { label: '审计' },
        { label: '会话审计', to: '/audit/sessions' },
        { label: sessionId, title: sessionId },
      ]
    }
    return BREAD[pathname]
      || Object.entries(BREAD).find(([path]) => pathname.startsWith(path))?.[1]
      || BREAD['/supervision/approvals']
  }, [pathname, skillScan, skillScanId])
}

export default function Layout({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(() => typeof window !== 'undefined' && window.innerWidth < 900)
  const [navGroupsCollapsed, setNavGroupsCollapsed] = useState(initialNavGroups)
  const [noticeOpen, setNoticeOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [signingOut, setSigningOut] = useState(false)
  const { connected } = useDash()
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const bc = useBreadcrumb()
  const canAdmin = !user?.role || user.role === 'admin'
  const visibleGroups = NAV_GROUPS.filter((group) => group.id !== 'settings' || canAdmin)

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
              <NavLink to="/supervision/approvals" className="flex min-w-0 flex-1 items-center gap-2.5">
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
            const groupActive = pathname.startsWith(group.pathPrefix)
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
              {!collapsed && <span className="truncate text-[11px] text-sidebar-text">{connected ? '系统运行正常' : '监管通道断开'}</span>}
            </div>
            {!collapsed && <span className="text-[9px] font-semibold tracking-[0.08em] text-sidebar-muted">ONLINE</span>}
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
              {accountOpen && <div className="absolute right-0 top-10 w-52 rounded-md border border-border bg-card p-2 text-xs shadow-lg"><div className="border-b border-border px-2 py-2"><div className="truncate font-semibold text-text">{user?.username || 'admin'}</div><div className="mt-0.5 truncate text-[10px] text-text-muted">{user?.role === 'auditor' ? '安全审计员' : '管理员'}</div></div>{canAdmin && <NavLink to="/settings/system" onClick={() => setAccountOpen(false)} className="mt-1 flex items-center gap-2 rounded px-2 py-2 text-text-secondary hover:bg-primary-pale hover:text-primary"><Icon name="settings" size={13} />账户与系统设置</NavLink>}<button type="button" disabled={signingOut} onClick={() => void signOut()} className="mt-0.5 flex w-full items-center gap-2 rounded px-2 py-2 text-left text-text-secondary hover:bg-danger-light hover:text-danger disabled:opacity-50"><Icon name="disconnect" size={13} />{signingOut ? '正在退出…' : '退出系统'}</button></div>}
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
