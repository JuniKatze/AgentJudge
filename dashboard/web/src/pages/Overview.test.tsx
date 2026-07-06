import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DashContext } from '../lib/dash'
import type { Dash } from '../lib/dash'
import { initialState } from '../lib/store'
import { Overview } from './Overview'

// ── Mock navigate ──────────────────────────────────────────────────────────
const mockNavigate = vi.fn()
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>()
  return { ...actual, useNavigate: () => mockNavigate }
})

// ── Mock api module ────────────────────────────────────────────────────────
vi.mock('../lib/api', () => ({
  getStats: vi.fn(),
  getHosts: vi.fn(),
  getAuditSessions: vi.fn(),
  getAuditSession: vi.fn(),
  getConfig: vi.fn(),
  getPolicy: vi.fn(),
  putConfig: vi.fn(),
  putPolicy: vi.fn(),
  listModels: vi.fn(),
  testConnection: vi.fn(),
  authHeaders: () => ({}),
}))

import * as api from '../lib/api'

function makeQC() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } },
  })
}

function stubDash(): Dash {
  return { state: { ...initialState, statuses: {} }, connected: true, sendDecision: vi.fn() }
}

function Wrapper({ children, qc }: { children: React.ReactNode; qc: QueryClient }) {
  return (
    <QueryClientProvider client={qc}>
      <DashContext.Provider value={stubDash()}>
        <MemoryRouter initialEntries={['/overview']}>{children}</MemoryRouter>
      </DashContext.Provider>
    </QueryClientProvider>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.getStats).mockResolvedValue({
    total: 0, allowed: 0, denied: 0, escalated: 0, interceptionRate: 0, sessions: 0,
    bySeverity: {}, byDecidedBy: {}, byHost: [],
  })
  vi.mocked(api.getHosts).mockResolvedValue([])
  vi.mocked(api.getAuditSessions).mockResolvedValue([])
  vi.mocked(api.getAuditSession).mockResolvedValue({ session: { session_id: '', host_id: '', tool_total: 0, denied: 0, allowed: 0, escalated: 0 }, calls: [] })
  vi.mocked(api.getConfig).mockResolvedValue({
    watcher: { enabled: false, baseUrl: '', apiKey: '', apiFormat: 'openai', model: '', concurrency: 5 },
    dlp: { enabled: false, trustedHosts: [] },
    ops: { noViewerGraceSeconds: 20 },
  })
  vi.mocked(api.getPolicy).mockResolvedValue({
    maxAutoAllowSeverity: 'low', minAllowConfidence: 0.6, fallbackAction: 'ask', denyDowngrade: false, denyDowngradeBelow: 0.4,
  })
})

describe('Overview page (F11)', () => {
  it('has data-testid="page-overview" on the root', async () => {
    const qc = makeQC()
    render(<Wrapper qc={qc}><Overview /></Wrapper>)
    expect(await screen.findByTestId('page-overview')).toBeInTheDocument()
  })

  it('renders a 全局默认配置 section heading', async () => {
    const qc = makeQC()
    render(<Wrapper qc={qc}><Overview /></Wrapper>)
    const headings = await screen.findAllByText(/全局默认配置/)
    expect(headings.length).toBeGreaterThanOrEqual(1)
  })

  it('renders a ‹ 返回 link pointing to "/"', async () => {
    const qc = makeQC()
    render(<Wrapper qc={qc}><Overview /></Wrapper>)
    // The back link should have text matching 返回 and be navigable
    const backLink = await screen.findByRole('link', { name: /返回/ })
    expect(backLink).toBeInTheDocument()
    expect(backLink).toHaveAttribute('href', '/')
  })

  it('calls getStats() with NO host_id (global aggregate)', async () => {
    const qc = makeQC()
    render(<Wrapper qc={qc}><Overview /></Wrapper>)
    await screen.findByTestId('page-overview')
    // getStats must have been called without arguments (global)
    expect(api.getStats).toHaveBeenCalledWith()
    expect(api.getStats).not.toHaveBeenCalledWith(expect.anything())
  })

  it('renders Watcher defaults panel with API Key field', async () => {
    const qc = makeQC()
    render(<Wrapper qc={qc}><Overview /></Wrapper>)
    // The watcher panel has an API Key field label
    expect(await screen.findByText(/API Key/i)).toBeInTheDocument()
  })

  it('renders Policy defaults panel with a save button', async () => {
    const qc = makeQC()
    render(<Wrapper qc={qc}><Overview /></Wrapper>)
    // Policy save button
    const saveBtns = await screen.findAllByRole('button', { name: /保存/i })
    expect(saveBtns.length).toBeGreaterThanOrEqual(1)
  })
})
