import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DashContext } from '../lib/dash'
import type { Dash } from '../lib/dash'
import { initialState } from '../lib/store'
import type { EventState } from '../lib/store'
import { Home } from './Home'
import type { Host } from '../lib/types'

// ── Mock react-router navigate ─────────────────────────────────────────────
const mockNavigate = vi.fn()
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>()
  return { ...actual, useNavigate: () => mockNavigate }
})

// ── Mock api module ────────────────────────────────────────────────────────
vi.mock('../lib/api', () => ({
  getHosts: vi.fn(),
  addHost: vi.fn(),
  connectHost: vi.fn().mockResolvedValue(undefined),
  disconnectHost: vi.fn().mockResolvedValue(undefined),
  authHeaders: () => ({}),
}))

import * as api from '../lib/api'

// ── Fixtures ──────────────────────────────────────────────────────────────
const stubHost: Host = { id: 'h1', name: 'Alpha', address: 'localhost:9000', status: 'connected' }

function stubState(statuses: Record<string, string> = {}): EventState {
  return { ...initialState, statuses }
}

function stubDash(statuses: Record<string, string> = {}): Dash {
  return {
    state: stubState(statuses),
    connected: true,
    sendDecision: vi.fn(),
  }
}

function makeQC() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } },
  })
}

function Wrapper({ children, dash, qc }: { children: React.ReactNode; dash: Dash; qc: QueryClient }) {
  return (
    <QueryClientProvider client={qc}>
      <DashContext.Provider value={dash}>
        <MemoryRouter initialEntries={['/']}>{children}</MemoryRouter>
      </DashContext.Provider>
    </QueryClientProvider>
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('Home page wiring', () => {
  it('renders the 总览 hub button', async () => {
    vi.mocked(api.getHosts).mockResolvedValue([])
    const qc = makeQC()
    render(
      <Wrapper dash={stubDash()} qc={qc}>
        <Home />
      </Wrapper>,
    )
    // The hub button is present (text "总览")
    expect(await screen.findByText('总览')).toBeInTheDocument()
  })

  it('renders a HostNode for each host returned by getHosts', async () => {
    vi.mocked(api.getHosts).mockResolvedValue([stubHost])
    const qc = makeQC()
    render(
      <Wrapper dash={stubDash()} qc={qc}>
        <Home />
      </Wrapper>,
    )
    // HostNode renders an aria-label with the host name
    expect(await screen.findByRole('button', { name: /Alpha/i })).toBeInTheDocument()
  })

  it('navigates to /host/:id when a HostNode is clicked and host is connected', async () => {
    // stubHost has status 'connected' and WS statuses also says connected
    vi.mocked(api.getHosts).mockResolvedValue([stubHost])
    const qc = makeQC()
    const dash = stubDash({ h1: 'connected' })
    render(
      <Wrapper dash={dash} qc={qc}>
        <Home />
      </Wrapper>,
    )
    const node = await screen.findByRole('button', { name: /Alpha/i })
    fireEvent.click(node)
    expect(mockNavigate).toHaveBeenCalledWith('/host/h1')
    expect(api.connectHost).not.toHaveBeenCalled()
  })

  it('calls connectHost (not navigate) when an unconnected host node is clicked', async () => {
    const unconnHost: Host = { ...stubHost, status: 'disconnected' }
    vi.mocked(api.getHosts).mockResolvedValue([unconnHost])
    const qc = makeQC()
    // WS says unconnected
    const dash = stubDash({ h1: 'disconnected' })
    render(
      <Wrapper dash={dash} qc={qc}>
        <Home />
      </Wrapper>,
    )
    const node = await screen.findByRole('button', { name: /Alpha/i })
    fireEvent.click(node)
    expect(api.connectHost).toHaveBeenCalledWith('h1')
    expect(mockNavigate).not.toHaveBeenCalledWith('/host/h1')
  })

  it('calls connectHost (retry) when a failed host node is clicked', async () => {
    vi.mocked(api.getHosts).mockResolvedValue([stubHost])
    const qc = makeQC()
    const dash = stubDash({ h1: 'failed' })
    render(
      <Wrapper dash={dash} qc={qc}>
        <Home />
      </Wrapper>,
    )
    const node = await screen.findByRole('button', { name: /Alpha/i })
    fireEvent.click(node)
    expect(api.connectHost).toHaveBeenCalledWith('h1')
    expect(mockNavigate).not.toHaveBeenCalledWith('/host/h1')
  })

  it('does nothing when a connecting host node is clicked', async () => {
    vi.mocked(api.getHosts).mockResolvedValue([stubHost])
    const qc = makeQC()
    const dash = stubDash({ h1: 'connecting' })
    render(
      <Wrapper dash={dash} qc={qc}>
        <Home />
      </Wrapper>,
    )
    const node = await screen.findByRole('button', { name: /Alpha/i })
    fireEvent.click(node)
    expect(api.connectHost).not.toHaveBeenCalled()
    expect(mockNavigate).not.toHaveBeenCalledWith('/host/h1')
  })

  it('navigates to /overview when the 总览 hub is clicked', async () => {
    vi.mocked(api.getHosts).mockResolvedValue([])
    const qc = makeQC()
    render(
      <Wrapper dash={stubDash()} qc={qc}>
        <Home />
      </Wrapper>,
    )
    const hub = await screen.findByRole('button', { name: /总览/i })
    fireEvent.click(hub)
    expect(mockNavigate).toHaveBeenCalledWith('/overview')
  })

  it('opens RegisterModal when the register button is clicked', async () => {
    vi.mocked(api.getHosts).mockResolvedValue([])
    const qc = makeQC()
    render(
      <Wrapper dash={stubDash()} qc={qc}>
        <Home />
      </Wrapper>,
    )
    // Wait for Constellation to mount
    await screen.findByText('总览')

    const regBtn = screen.getByRole('button', { name: /注册主机/i })
    fireEvent.click(regBtn)

    // Modal heading should appear
    await waitFor(() => {
      expect(screen.getByRole('dialog', { name: /注册主机/i })).toBeInTheDocument()
    })
  })

  it('uses live WS status from state.statuses when available', async () => {
    // stubHost.status = 'connected' but WS says 'failed'
    vi.mocked(api.getHosts).mockResolvedValue([stubHost])
    const qc = makeQC()
    const dash = stubDash({ h1: 'failed' })
    render(
      <Wrapper dash={dash} qc={qc}>
        <Home />
      </Wrapper>,
    )
    // HostNode shows '连接失败' for failed state
    expect(await screen.findByText('连接失败')).toBeInTheDocument()
  })

  it('falls back to host.status when WS has no entry for the host', async () => {
    // status='connecting' in host list, nothing in WS statuses
    const host: Host = { ...stubHost, status: 'connecting' }
    vi.mocked(api.getHosts).mockResolvedValue([host])
    const qc = makeQC()
    const dash = stubDash({}) // no live entry
    render(
      <Wrapper dash={dash} qc={qc}>
        <Home />
      </Wrapper>,
    )
    expect(await screen.findByText('连接中')).toBeInTheDocument()
  })
})
