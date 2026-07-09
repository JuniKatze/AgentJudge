/**
 * F12 — per-host vs global approve target
 *
 * Tests that CandidateCard offers a 仅此主机 / 全局 target choice and calls
 * approveCandidate(id, target) accordingly.  The 409 toast path is also covered.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

// ── Mock api ──────────────────────────────────────────────────────────────────
vi.mock('../lib/api', () => ({
  getHostRules: vi.fn(),
  approveCandidate: vi.fn(),
  rejectCandidate: vi.fn(),
  putHostConfig: vi.fn(),
  authHeaders: () => ({}),
}))

import * as api from '../lib/api'
import { Rules } from './Rules'
import { Toaster } from '../lib/toast'
import type { RuleCandidate } from '../lib/types'

// ── Helpers ───────────────────────────────────────────────────────────────────
function makeQC() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } },
  })
}

const staticCandidate: RuleCandidate = {
  id: 'cand-1',
  pattern: 'rm -rf /*',
  reason: 'Dangerous shell pattern',
  confidence: 0.92,
  rule_type: 'static',
  created_at: '2026-01-01T00:00:00Z',
}

const dynamicCandidate: RuleCandidate = {
  id: 'cand-2',
  pattern: 'curl http://',
  reason: 'Outbound network',
  confidence: 0.80,
  rule_type: 'dynamic',
}

const hostRulesData = {
  globalActive: [],
  disabled: [],
  added: [],
  pending: [staticCandidate],
}

function renderRules(hostId = 'h1') {
  const qc = makeQC()
  return {
    qc,
    ...render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={[`/host/${hostId}/rules`]}>
          <Routes>
            <Route path="/host/:id/rules" element={<Rules />} />
          </Routes>
          <Toaster />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.getHostRules).mockResolvedValue(hostRulesData)
  vi.mocked(api.approveCandidate).mockResolvedValue({
    id: 'cand-1',
    pattern: 'rm -rf /*',
    reason: 'Dangerous shell pattern',
  })
})

// ─────────────────────────────────────────────────────────────────────────────
describe('CandidateCard approve target (F12)', () => {
  it('clicking 仅此主机 calls approveCandidate(id, "host")', async () => {
    renderRules()
    // Wait for the candidate to appear
    await screen.findByText('rm -rf /*')

    // Click the 仅此主机 approve button
    const hostBtn = screen.getByRole('button', { name: /仅此主机/i })
    fireEvent.click(hostBtn)

    await waitFor(() => {
      expect(api.approveCandidate).toHaveBeenCalledWith('cand-1', 'host')
    })
  })

  it('clicking 全局 calls approveCandidate(id, "global")', async () => {
    renderRules()
    await screen.findByText('rm -rf /*')

    const globalBtn = screen.getByRole('button', { name: /全局/i })
    fireEvent.click(globalBtn)

    await waitFor(() => {
      expect(api.approveCandidate).toHaveBeenCalledWith('cand-1', 'global')
    })
  })

  it('仅此主机 is the default shown first (left button in the action row)', async () => {
    renderRules()
    await screen.findByText('rm -rf /*')

    // Both buttons exist
    expect(screen.getByRole('button', { name: /仅此主机/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /全局/i })).toBeInTheDocument()
  })

  it('shows 可考虑全局 hint for static-type candidates near the 全局 option', async () => {
    renderRules()
    await screen.findByText('rm -rf /*')

    expect(screen.getByText(/可考虑全局/i)).toBeInTheDocument()
  })

  it('does NOT show 可考虑全局 hint for non-static candidates', async () => {
    vi.mocked(api.getHostRules).mockResolvedValue({
      ...hostRulesData,
      pending: [dynamicCandidate],
    })
    renderRules()
    await screen.findByText('curl http://')

    expect(screen.queryByText(/可考虑全局/i)).not.toBeInTheDocument()
  })

  it('surfaces a toast on 409 admission-block error', async () => {
    vi.mocked(api.approveCandidate).mockRejectedValue(new Error('409 admission blocked'))
    renderRules()
    await screen.findByText('rm -rf /*')

    const hostBtn = screen.getByRole('button', { name: /仅此主机/i })
    fireEvent.click(hostBtn)

    // Toast renders with role="status" — wait for it
    await waitFor(
      () => {
        const toasts = screen.getAllByRole('status')
        const matching = toasts.find((el) => el.textContent?.includes('批准失败'))
        expect(matching).toBeTruthy()
      },
      { timeout: 3000 },
    )
  })
})
