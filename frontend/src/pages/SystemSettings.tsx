import { Navigate, NavLink, Outlet } from 'react-router-dom'
import PageHeader from '../components/PageHeader'
import { useAuth } from '../lib/auth-context'

const TABS = [
  {
    to: '/settings/system/watcher',
    label: 'Watcher 与策略',
    desc: '服务配置 · 失效保护 · 诊断',
  },
  {
    to: '/settings/system/notify',
    label: '通知与集成',
    desc: '邮件 · 飞书 · 审批链接',
  },
  {
    to: '/settings/system/account',
    label: '管理员账户',
    desc: '用户名 · 头像 · 密码',
  },
]

export default function SystemSettings() {
  const { user } = useAuth()
  if (user && user.role && user.role !== 'admin') {
    return <Navigate to="/supervision/approvals" replace />
  }
  return (
    <div className="p-5 md:p-7" data-testid="page-system-settings">
      <PageHeader title="系统">
        配置全局 Watcher、通知集成与管理员账户；各分区独立保存。
      </PageHeader>

      <div className="grid gap-6 lg:grid-cols-[220px_minmax(0,1fr)]">
        <nav
          aria-label="系统设置分区"
          className="flex gap-1 overflow-x-auto border-b border-border pb-1 lg:flex-col lg:gap-1.5 lg:border-b-0 lg:border-r lg:pb-0 lg:pr-2"
        >
          {TABS.map((tab) => (
            <NavLink
              key={tab.to}
              to={tab.to}
              className={({ isActive }) =>
                `flex shrink-0 flex-col gap-0.5 rounded-lg border px-3 py-2 transition-colors lg:shrink ${
                  isActive
                    ? 'border-primary/40 bg-primary-pale text-primary'
                    : 'border-transparent text-text-secondary hover:bg-surface-1 hover:text-text'
                }`
              }
            >
              <span className="text-xs font-semibold">{tab.label}</span>
              <span className="hidden text-[10px] text-text-muted lg:block">{tab.desc}</span>
            </NavLink>
          ))}
        </nav>

        <div className="min-w-0">
          <Outlet />
        </div>
      </div>
    </div>
  )
}
