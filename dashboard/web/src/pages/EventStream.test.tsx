/**
 * F9 TDD — EventStream per-host scoping.
 *
 * Two events exist in state, belonging to different hosts (h1 and h2).
 * When the component is rendered under route /host/h1, only h1's event
 * should appear; h2's event must NOT appear.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DashContext } from '../lib/dash'
import { EventStream } from './EventStream'
import { initialState, type EventState, type ToolEvent } from '../lib/store'

// Suppress notification API which is absent in jsdom
vi.mock('../lib/useNotify', () => ({
  requestNotifyPermission: vi.fn(),
  usePendingNotify: vi.fn(),
}))

function makeToolEvent(id: string, hostId: string): ToolEvent {
  return {
    kind: 'tool',
    toolCallId: id,
    hostId,
    hostName: `Host ${hostId}`,
    toolName: `tool_${id}`,
    timestamp: '2026-06-26T00:00:00Z',
    status: 'resolved',
    decision: 'allow',
    createdAt: 1,
  }
}

function renderEventStream(hostId: string, state: EventState) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const dash = { state, connected: false, sendDecision: vi.fn() }
  return render(
    <QueryClientProvider client={qc}>
      <DashContext.Provider value={dash}>
        <MemoryRouter initialEntries={[`/host/${hostId}`]}>
          <Routes>
            <Route path="/host/:id" element={<EventStream />} />
          </Routes>
        </MemoryRouter>
      </DashContext.Provider>
    </QueryClientProvider>,
  )
}

describe('EventStream — per-host scoping (F9)', () => {
  it('renders only events belonging to the route host id (h1)', () => {
    const state: EventState = {
      ...initialState,
      items: [
        makeToolEvent('tc-h1', 'h1'),
        makeToolEvent('tc-h2', 'h2'),
      ],
      toolCount: 2,
    }

    renderEventStream('h1', state)

    // h1's tool name must appear
    expect(screen.getByText('tool_tc-h1')).toBeInTheDocument()
    // h2's tool name must NOT appear
    expect(screen.queryByText('tool_tc-h2')).not.toBeInTheDocument()
  })

  it('shows "Awaiting Events" empty state when host has no events', () => {
    const state: EventState = {
      ...initialState,
      items: [makeToolEvent('tc-h2', 'h2')],
      toolCount: 1,
    }

    renderEventStream('h1', state)

    // h1 has zero events → empty state message
    expect(screen.getByText(/Awaiting Events/i)).toBeInTheDocument()
    // h2's event must not appear
    expect(screen.queryByText('tool_tc-h2')).not.toBeInTheDocument()
  })
})
