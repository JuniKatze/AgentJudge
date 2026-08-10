import { lazy, Suspense, type ReactNode } from 'react'
import { Navigate, Outlet, Routes, Route, useLocation } from 'react-router-dom'
import Layout from './components/Layout'
import PageHeader from './components/PageHeader'
import { DashProvider } from './lib/dash'
import { useAuth } from './lib/auth-context'

const HostList = lazy(() => import('./pages/HostList'))
const Audit = lazy(() => import('./pages/Audit'))
const EventLedger = lazy(() => import('./pages/EventLedger'))
const RuleGovernance = lazy(() => import('./pages/RuleGovernance'))
const TrialRun = lazy(() => import('./pages/TrialRun'))
const SkillReports = lazy(() => import('./pages/SkillReports'))
const SkillReportDetail = lazy(() => import('./pages/SkillReportDetail'))
const GroupSettings = lazy(() => import('./pages/GroupSettings'))
const WatcherSettings = lazy(() => import('./pages/settings/WatcherSettings'))
const ModelProviders = lazy(() => import('./pages/settings/ModelProviders'))
const NotifySettings = lazy(() => import('./pages/settings/NotifySettings'))
const AccountSettings = lazy(() => import('./pages/settings/AccountSettings'))
const Login = lazy(() => import('./pages/Login'))
const SelfCheck = lazy(() => import('./pages/SelfCheck'))

function RouteFallback() {
  return <main className="flex min-h-screen items-center justify-center text-sm text-text-secondary">正在加载页面</main>
}

function ProtectedShell() {
  const { loading, user } = useAuth()
  const location = useLocation()

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-card" aria-label="正在验证管理员会话">
        <div className="flex items-center gap-3 text-sm text-text-secondary">
          <span className="h-2 w-2 animate-pulse rounded-full bg-primary" />
          正在验证管理员会话
        </div>
      </main>
    )
  }

  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />

  return (
    <DashProvider>
      <Layout><Outlet /></Layout>
    </DashProvider>
  )
}

export function AdminPage({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  const { user } = useAuth()
  if (user?.role && user.role !== 'admin') return <Navigate to="/events" replace />
  return (
    <div className="p-5 md:p-7">
      <PageHeader title={title}>{description}</PageHeader>
      {children}
    </div>
  )
}

export function AdminOnly({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  return user?.role === 'admin' ? children : <Navigate to="/events" replace />
}

function PrefixRedirect({ from, to }: { from: string; to: string }) {
  const { pathname, search, hash } = useLocation()
  return <Navigate to={`${to}${pathname.slice(from.length)}${search}${hash}`} replace />
}

export default function App() {
  return (
    <Suspense fallback={<RouteFallback />}><Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<ProtectedShell />}>
        <Route path="/" element={<Navigate to="/events" replace />} />
        <Route path="/events" element={<EventLedger />} />
        <Route path="/sessions" element={<Audit />} />
        <Route path="/sessions/:sessionId" element={<Audit />} />
        <Route path="/governance/rules" element={<RuleGovernance />} />
        <Route path="/governance/trial" element={<AdminOnly><TrialRun /></AdminOnly>} />
        <Route path="/governance/skills" element={<SkillReports />} />
        <Route path="/governance/skills/:scanId" element={<SkillReportDetail />} />
        <Route path="/connections/hosts" element={<AdminOnly><HostList /></AdminOnly>} />
        <Route path="/connections/hosts/:id" element={<Navigate to="/connections/hosts" replace />} />
        <Route path="/connections/groups" element={<AdminOnly><GroupSettings /></AdminOnly>} />
        <Route path="/connections/models" element={<AdminOnly><ModelProviders /></AdminOnly>} />
        <Route path="/system/protection" element={<AdminPage title="防护设置" description="配置自动裁决边界、Watcher 模型与敏感数据保护。"><WatcherSettings /></AdminPage>} />
        <Route path="/system/notifications" element={<AdminPage title="通知集成" description="配置复核提醒、邮件和飞书通知；各通道独立启用。"><NotifySettings /></AdminPage>} />
        <Route path="/system/users" element={<AdminPage title="用户权限" description="管理账户资料、安全审计员和管理员权限。"><AccountSettings /></AdminPage>} />
        <Route path="/system/status" element={<SelfCheck />} />

        <Route path="/supervision/approvals" element={<Navigate to="/events" replace />} />
        <Route path="/audit/sessions/*" element={<PrefixRedirect from="/audit/sessions" to="/sessions" />} />
        <Route path="/supervision/rules" element={<Navigate to="/governance/rules" replace />} />
        <Route path="/supervision/trial" element={<Navigate to="/governance/trial" replace />} />
        <Route path="/reports/skills/*" element={<PrefixRedirect from="/reports/skills" to="/governance/skills" />} />
        <Route path="/supervision/providers" element={<Navigate to="/connections/models" replace />} />
        <Route path="/settings/hosts/*" element={<PrefixRedirect from="/settings/hosts" to="/connections/hosts" />} />
        <Route path="/settings/groups" element={<Navigate to="/connections/groups" replace />} />
        <Route path="/settings/system/*" element={<Navigate to="/system/protection" replace />} />
        <Route path="/settings/selfcheck" element={<Navigate to="/system/status" replace />} />
        <Route path="/traffic" element={<Navigate to="/events" replace />} />
        <Route path="/skills" element={<Navigate to="/governance/skills" replace />} />
        <Route path="/audit" element={<Navigate to="/sessions" replace />} />
        <Route path="/rules" element={<Navigate to="/governance/rules" replace />} />
        <Route path="/hosts/*" element={<PrefixRedirect from="/hosts" to="/connections/hosts" />} />
        <Route path="*" element={<Navigate to="/events" replace />} />
      </Route>
    </Routes></Suspense>
  )
}
