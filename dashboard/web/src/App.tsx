import { useEffect, useReducer, useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { authHeaders } from './lib/api'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { useWebSocket } from './lib/useWebSocket'
import { initialState, reduce } from './lib/store'
import { DashContext } from './lib/dash'
import { Toaster } from './lib/toast'
import { WatcherBanner } from './components/WatcherBanner'
import { Audit } from './pages/Audit'
import { Home } from './pages/Home'
import { HostWorkspace } from './pages/HostWorkspace'
import { Overview } from './pages/Overview'
import { Skills } from './pages/Skills'
import { Monitor } from './pages/Monitor'
import { Govern } from './pages/Govern'

const qc = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } })

/**
 * AppRoutes — the three-layer route table, separated from providers so tests
 * can mount it with MemoryRouter + stub context without opening a real WebSocket.
 *
 * Layer 1: /           → <Home/>            (full-bleed, no sidebar)
 * Layer 2: /overview   → <Overview/>        (global aggregate, full-bleed)
 * Layer 3: /host/:id/* → <HostWorkspace/>   (per-host workspace with nested Outlet)
 *            index     → <Skills/>          (技能体检)
 *            monitor   → <Monitor/>         (运行防护:实时流/时间轴)
 *            review    → <Audit/>           (审计追溯)
 *            govern    → <Govern/>          (安全策略:规则/主机配置)
 */
export function AppRoutes() {
  return (
    <>
      <WatcherBanner />
      <Routes>
        {/* Layer 1 — Home (constellation) */}
        <Route path="/" element={<Home />} />

        {/* Layer 2 — Global overview */}
        <Route path="/overview" element={<Overview />} />

        {/* Layer 3 — Per-host workspace with nested child routes
            (体检/告警 属于"连上某台 agent 之后"的视图,故放在工作区内) */}
        <Route path="/host/:id" element={<HostWorkspace />}>
          <Route index element={<Skills />} />
          <Route path="monitor" element={<Monitor />} />
          <Route path="review" element={<Audit />} />
          <Route path="govern" element={<Govern />} />
        </Route>

        {/* Fallback */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </>
  )
}

function Shell() {
  const [state, dispatch] = useReducer(reduce, initialState)
  const { connected, sendDecision } = useWebSocket(dispatch)

  return (
    <DashContext.Provider value={{ state, connected, sendDecision }}>
      <div className="flex h-screen flex-col bg-canvas">
        <AppRoutes />
      </div>
      <Toaster />
    </DashContext.Provider>
  )
}

// Token gate: probe a protected endpoint. If the backend has auth enabled and we
// lack a valid token it returns 401 → show the token form. Otherwise pass through
// (auth disabled = always 200, so this is invisible for local setups).
function LoginGate({ children }: { children: React.ReactNode }) {
  const [need, setNeed] = useState<boolean | null>(null)
  const [token, setToken] = useState('')
  useEffect(() => {
    fetch('/api/stats', { headers: authHeaders() })
      .then((r) => setNeed(r.status === 401))
      .catch(() => setNeed(false))
  }, [])

  if (need === null) return <div className="h-screen bg-canvas" />
  if (!need) return <>{children}</>

  return (
    <div className="flex h-screen flex-col items-center justify-center gap-5 bg-canvas">
      <span className="block h-[2px] w-20 bg-accent" />
      <div className="text-[15px] font-bold uppercase tracking-[0.06em] text-ink">守约 SkillGuard · 控制台</div>
      <p className="text-[12px] font-light text-mid">此控制台已启用访问令牌</p>
      <div className="flex gap-2">
        <input
          type="password" value={token} onChange={(e) => setToken(e.target.value)}
          placeholder="Access Token" autoFocus
          onKeyDown={(e) => { if (e.key === 'Enter' && token) { localStorage.setItem('dash_token', token); location.reload() } }}
          className="w-64 border border-line bg-surf2 px-3 py-2 text-[13px] text-ink outline-none placeholder:text-low focus:border-ink"
        />
        <button
          onClick={() => { if (token) { localStorage.setItem('dash_token', token); location.reload() } }}
          className="bg-ink px-4 py-2 text-[12px] font-bold uppercase tracking-label text-canvas transition hover:bg-mid"
        >进入</button>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <LoginGate>
          <Shell />
        </LoginGate>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
