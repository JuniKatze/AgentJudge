import { Navigate, Outlet, Routes, Route, useLocation } from 'react-router-dom'
import Layout from './components/Layout'
import { DashProvider } from './lib/dash'
import { useAuth } from './lib/auth-context'
import HostList from './pages/HostList'
import Audit from './pages/Audit'
import Approvals from './pages/Approvals'
import RuleGovernance from './pages/RuleGovernance'
import TrialRun from './pages/TrialRun'
import SkillReports from './pages/SkillReports'
import SkillReportDetail from './pages/SkillReportDetail'
import GroupSettings from './pages/GroupSettings'
import SystemSettings from './pages/SystemSettings'
import WatcherSettings from './pages/settings/WatcherSettings'
import NotifySettings from './pages/settings/NotifySettings'
import AccountSettings from './pages/settings/AccountSettings'
import Login from './pages/Login'
import SelfCheck from './pages/SelfCheck'
import SignedApprove from './pages/SignedApprove'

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
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/approve/:hostId/:toolCallId" element={<SignedApprove />} />
      <Route element={<ProtectedShell />}>
        <Route path="/" element={<Navigate to="/supervision/approvals" replace />} />
        <Route path="/reports/skills" element={<SkillReports />} />
        <Route path="/reports/skills/:scanId" element={<SkillReportDetail />} />
        <Route path="/supervision/approvals" element={<Approvals />} />
        <Route path="/supervision/rules" element={<RuleGovernance />} />
        <Route path="/supervision/trial" element={<TrialRun />} />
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
    </Routes>
  )
}
