import { lazy, Suspense } from 'react'
import { Navigate, Outlet, Routes, Route, useLocation } from 'react-router-dom'
import Layout from './components/Layout'
import { DashProvider } from './lib/dash'
import { useAuth } from './lib/auth-context'

const HostList = lazy(() => import('./pages/HostList'))
const Audit = lazy(() => import('./pages/Audit'))
const Approvals = lazy(() => import('./pages/Approvals'))
const RuleGovernance = lazy(() => import('./pages/RuleGovernance'))
const TrialRun = lazy(() => import('./pages/TrialRun'))
const SkillReports = lazy(() => import('./pages/SkillReports'))
const SkillReportDetail = lazy(() => import('./pages/SkillReportDetail'))
const GroupSettings = lazy(() => import('./pages/GroupSettings'))
const SystemSettings = lazy(() => import('./pages/SystemSettings'))
const WatcherSettings = lazy(() => import('./pages/settings/WatcherSettings'))
const ModelProviders = lazy(() => import('./pages/settings/ModelProviders'))
const NotifySettings = lazy(() => import('./pages/settings/NotifySettings'))
const AccountSettings = lazy(() => import('./pages/settings/AccountSettings'))
const Login = lazy(() => import('./pages/Login'))
const SelfCheck = lazy(() => import('./pages/SelfCheck'))
const WatcherCalibration = lazy(() => import('./pages/WatcherCalibration'))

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

export default function App() {
  return (
    <Suspense fallback={<RouteFallback />}><Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<ProtectedShell />}>
        <Route path="/" element={<Navigate to="/supervision/approvals" replace />} />
        <Route path="/reports/skills" element={<SkillReports />} />
        <Route path="/reports/skills/:scanId" element={<SkillReportDetail />} />
        <Route path="/supervision/approvals" element={<Approvals />} />
        <Route path="/supervision/calibration" element={<WatcherCalibration />} />
        <Route path="/supervision/rules" element={<RuleGovernance />} />
        <Route path="/supervision/trial" element={<TrialRun />} />
        <Route path="/supervision/providers" element={<ModelProviders />} />
        <Route path="/audit/sessions" element={<Audit />} />
        <Route path="/audit/sessions/:sessionId" element={<Audit />} />
        <Route path="/settings/hosts" element={<HostList />} />
        <Route path="/settings/hosts/:id" element={<Navigate to="/settings/hosts" replace />} />
        <Route path="/settings/groups" element={<GroupSettings />} />
        <Route path="/settings/system" element={<SystemSettings />}>
          <Route index element={<Navigate to="/settings/system/watcher" replace />} />
          <Route path="watcher" element={<WatcherSettings />} />
          <Route path="notify" element={<NotifySettings />} />
          <Route path="account" element={<AccountSettings />} />
        </Route>
        <Route path="/settings/selfcheck" element={<SelfCheck />} />

        <Route path="/traffic" element={<Navigate to="/supervision/approvals" replace />} />
        <Route path="/skills" element={<Navigate to="/reports/skills" replace />} />
        <Route path="/audit" element={<Navigate to="/audit/sessions" replace />} />
        <Route path="/rules" element={<Navigate to="/supervision/rules" replace />} />
        <Route path="/hosts" element={<Navigate to="/settings/hosts" replace />} />
        <Route path="/hosts/:id" element={<Navigate to="/settings/hosts" replace />} />
        <Route path="*" element={<Navigate to="/supervision/approvals" replace />} />
      </Route>
    </Routes></Suspense>
  )
}
