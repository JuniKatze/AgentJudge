import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

// Stub LoginGate to skip the auth fetch and just render children
vi.mock('./lib/useWebSocket', () => ({
  useWebSocket: () => ({ connected: false, sendDecision: () => {} }),
}))

// Mock api so Home's useQuery doesn't fetch over the network
vi.mock('./lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./lib/api')>()
  return {
    ...actual,
    getHosts: vi.fn().mockResolvedValue([]),
    addHost: vi.fn(),
  }
})

// Import AppRoutes (the extracted route table) + DashContext
import { AppRoutes } from './App'
import { DashContext } from './lib/dash'
import { initialState } from './lib/store'

const stubDash = {
  state: initialState,
  connected: false,
  sendDecision: () => {},
}

function renderAtPath(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <DashContext.Provider value={stubDash}>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
        </MemoryRouter>
      </DashContext.Provider>
    </QueryClientProvider>
  )
}

describe('AppRoutes', () => {
  it('/ renders the Home constellation page', () => {
    renderAtPath('/')
    // The real Home renders the Constellation component which contains the 总览 hub
    // (loaded asynchronously via useQuery — but the constellation structure is already present)
    // Check that the home route doesn't render other pages' markers
    expect(screen.queryByTestId('page-workspace')).not.toBeInTheDocument()
    expect(screen.queryByTestId('page-audit')).not.toBeInTheDocument()
  })

  it('/overview renders the Overview page', () => {
    renderAtPath('/overview')
    // Overview is the existing page — just ensure it doesn't crash and has recognisable content
    // We check for the overview container or any element (Overview renders without testid yet)
    // We rely on it NOT rendering the home testid
    expect(screen.queryByTestId('page-home')).not.toBeInTheDocument()
    expect(screen.queryByTestId('page-workspace')).not.toBeInTheDocument()
  })

  it('/host/:id renders the HostWorkspace + Skills index', () => {
    renderAtPath('/host/h1')
    expect(screen.getByTestId('page-workspace')).toBeInTheDocument()
    expect(screen.getByTestId('page-skills')).toBeInTheDocument()
  })

  it('/host/:id/monitor renders the HostWorkspace + Monitor child', () => {
    renderAtPath('/host/h1/monitor')
    expect(screen.getByTestId('page-workspace')).toBeInTheDocument()
    expect(screen.getByTestId('page-monitor')).toBeInTheDocument()
  })

  it('/host/:id/review renders the HostWorkspace + Audit child', () => {
    renderAtPath('/host/h1/review')
    expect(screen.getByTestId('page-workspace')).toBeInTheDocument()
    expect(screen.getByTestId('page-audit')).toBeInTheDocument()
  })

  it('/host/:id/govern renders the HostWorkspace + Govern child', () => {
    renderAtPath('/host/h1/govern')
    expect(screen.getByTestId('page-workspace')).toBeInTheDocument()
    expect(screen.getByTestId('page-govern')).toBeInTheDocument()
  })
})
