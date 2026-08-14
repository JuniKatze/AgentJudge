import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AuthContext, type AuthState } from '../lib/auth-context'
import { DashContext } from '../lib/dash-context'
import { initialState } from '../lib/store'
import EventLedger from './EventLedger'

const api = vi.hoisted(() => ({
  cancelApproval: vi.fn(),
  getRuntimeEvents: vi.fn(),
  resolveReview: vi.fn(),
}))

const toast = vi.hoisted(() => vi.fn())

vi.mock('../lib/api', () => api)
vi.mock('../lib/toast-store', () => ({ toast }))

const auth: AuthState = {
  loading: false,
  initialized: true,
  error: '',
  user: { username: 'auditor', role: 'auditor', hasAvatar: false, avatarVersion: '' },
  login: vi.fn(),
  logout: vi.fn(),
  refresh: vi.fn(),
}

function snapshot(events: Record<string, unknown>[] = [], reviews: Record<string, unknown>[] = [], overrides: Record<string, unknown> = {}) {
  return {
    events,
    reviews,
    summary: {
      pending_reviews: 1,
      resolved_reviews: 0,
      blocked_events: 0,
      model_observations: 0,
    },
    totals: { all: events.length, pending: 0, resolved: 0 },
    facets: { hosts: ['host-1'], groups: ['未分组'], sources: ['Watcher'] },
    total: events.length,
    count: events.length,
    available: events.length,
    range: 'all',
    since: new Date().toISOString(),
    generated_at: new Date().toISOString(),
    snapshot_until: new Date().toISOString(),
    ...overrides,
  }
}

function baseEvent(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    kind: 'tool',
    toolCallId: 'call-review-1',
    hostId: 'host-1',
    hostName: '生产主机',
    toolName: 'exec',
    params: { command: 'systemctl restart nginx' },
    sessionId: 'session-1',
    timestamp: new Date().toISOString(),
    createdAt: 1,
    status: 'resolved',
    decision: 'allow',
    decidedBy: 'watcher',
    analysis: { decision: 'allow', severity: 'medium', confidence: 0.71 },
    ...overrides,
  }
}

function renderLedger() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AuthContext.Provider value={auth}>
          <DashContext.Provider value={{ state: initialState, connected: true, protocolError: false }}>
            <EventLedger />
          </DashContext.Provider>
        </AuthContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('event ledger review flow', () => {
  beforeEach(() => {
    toast.mockReset()
    api.cancelApproval.mockReset().mockResolvedValue({ ok: true })
    api.resolveReview.mockReset().mockResolvedValue({ ok: true })
    api.getRuntimeEvents.mockReset().mockResolvedValue(snapshot([baseEvent()], [{
      id: 1,
      tool_call_id: 'call-review-1',
      host_id: 'host-1',
      session_id: 'session-1',
      priority: 'urgent',
      state: 'pending',
      decision: 'allow',
      reason: '需要核对变更单',
      severity: 'medium',
      confidence: 0.71,
      agent_trace: [],
      precontext: {},
      created_at: new Date().toISOString(),
      due_at: new Date().toISOString(),
    }], { totals: { all: 1, pending: 1, resolved: 0 } }))
  })

  it('records a human review without removing the event ledger row', async () => {
    const user = userEvent.setup()
    renderLedger()

    await user.click(await screen.findByText('systemctl restart nginx'))
    await user.click(screen.getByRole('button', { name: '处理复核' }))
    const dialog = screen.getByRole('dialog', { name: '记录复核结论' })
    expect(document.activeElement).toBe(screen.getByLabelText('复核结论'))
    await user.tab({ shift: true })
    expect(document.activeElement).toBe(screen.getByRole('button', { name: '记录复核' }))
    await user.selectOptions(
      screen.getByLabelText('复核结论'),
      'false_positive',
    )
    await user.type(screen.getByLabelText('复核备注'), '已核对变更单')
    await user.click(screen.getByRole('button', { name: '记录复核' }))

    await waitFor(() => expect(api.resolveReview).toHaveBeenCalledWith(
      'call-review-1', 'false_positive', '已核对变更单',
    ))
    await waitFor(() => expect(document.body.contains(dialog)).toBe(false))
    expect(screen.getAllByText('systemctl restart nginx').length).toBeGreaterThan(0)
  })

  it('lets an auditor cancel a live Watcher decision', async () => {
    const user = userEvent.setup()
    const current = await api.getRuntimeEvents()
    api.getRuntimeEvents.mockReset().mockResolvedValue({
      ...current,
      events: [{
        ...current.events[0],
        status: 'pending',
        decision: undefined,
        params: { command: 'sleep 300' },
        progress: {
          sequence: 4,
          phase: 'watcher_reasoning',
          model: 'primary',
          iteration: 3,
          elapsedMs: 72_000,
          modelElapsedMs: 70_000,
          lastHeartbeatAt: new Date().toISOString(),
        },
      }],
      reviews: [],
    })

    renderLedger()
    await user.click(await screen.findByText('sleep 300'))
    await user.click(screen.getByRole('button', { name: '取消研判并拒绝' }))

    await waitFor(() => expect(api.cancelApproval).toHaveBeenCalledWith(
      'host-1', 'call-review-1',
    ))
  })

  it('defaults to the all-time window and page 1 (offset 0, size 20)', async () => {
    renderLedger()
    await screen.findByText('systemctl restart nginx')

    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      'all', 20, 0, expect.objectContaining({ view: 'all' }),
    ))
    expect(screen.getByText('第 1 / 1 页')).toBeTruthy()
    // 顶部统计仍是整窗汇总，与分页无关。
    expect(screen.getByTestId('metric-范围内事件').textContent).toContain('1')
  })

  it('requests the next page from the backend with a new offset', async () => {
    const user = userEvent.setup()
    const current = await api.getRuntimeEvents()
    api.getRuntimeEvents.mockReset()
      .mockResolvedValueOnce({
        ...current,
        events: Array.from({ length: 20 }, (_, index) => baseEvent({
          toolCallId: `call-page-${index}`,
          params: { command: `current-page-${index}` },
          createdAt: 100 - index,
        })),
        total: 21,
        count: 20,
        totals: { all: 21, pending: 0, resolved: 0 },
      })
      .mockResolvedValueOnce({
        ...current,
        events: [baseEvent({ toolCallId: 'call-older', params: { command: 'older-page-row' }, createdAt: 0 })],
        total: 21,
        count: 1,
        totals: { all: 21, pending: 0, resolved: 0 },
      })

    renderLedger()
    await screen.findByText('current-page-0')
    expect(screen.getByText('第 1 / 2 页')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '下一页' }))

    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      'all', 20, 20, expect.objectContaining({ view: 'all' }),
    ))
    expect(await screen.findByText('older-page-row')).toBeTruthy()
    expect(screen.getByText('第 2 / 2 页')).toBeTruthy()
  })

  it('refetches the most recent rows when the page size changes', async () => {
    const user = userEvent.setup()
    const current = await api.getRuntimeEvents()
    api.getRuntimeEvents.mockReset()
      .mockResolvedValueOnce({
        ...current,
        events: Array.from({ length: 20 }, (_, index) => baseEvent({
          toolCallId: `call-page-${index}`,
          params: { command: `current-page-${index}` },
          createdAt: 100 - index,
        })),
        total: 60,
        count: 20,
        totals: { all: 60, pending: 0, resolved: 0 },
      })
      .mockResolvedValueOnce({
        ...current,
        events: Array.from({ length: 50 }, (_, index) => baseEvent({
          toolCallId: `call-size-${index}`,
          params: { command: `fifty-page-${index}` },
          createdAt: 100 - index,
        })),
        total: 60,
        count: 50,
        totals: { all: 60, pending: 0, resolved: 0 },
      })

    renderLedger()
    await screen.findByText('current-page-0')

    await user.selectOptions(screen.getByLabelText('每页'), '50')

    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      'all', 50, 0, expect.objectContaining({ view: 'all' }),
    ))
    expect(await screen.findByText('fifty-page-0')).toBeTruthy()
  })

  it('sends the tab view and the selected time window to the backend', async () => {
    const user = userEvent.setup()
    renderLedger()
    await screen.findByText('systemctl restart nginx')

    await user.selectOptions(screen.getByLabelText('时间范围'), '24h')
    await user.click(screen.getByRole('button', { name: '筛选' }))

    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      '24h', 20, 0, expect.objectContaining({ view: 'all' }),
    ))

    await user.click(screen.getByRole('button', { name: /^待复核/ }))
    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      '24h', 20, 0, expect.objectContaining({ view: 'pending' }),
    ))
  })

  it('shows backend totals on the tab badges and whole-window metric cards', async () => {
    const current = await api.getRuntimeEvents()
    api.getRuntimeEvents.mockReset().mockResolvedValue({
      ...current,
      events: Array.from({ length: 20 }, (_, index) => baseEvent({
        toolCallId: `call-page-${index}`,
        params: { command: `current-page-${index}` },
        createdAt: 100 - index,
      })),
      reviews: [],
      summary: {
        pending_reviews: 17,
        resolved_reviews: 13,
        blocked_events: 11,
        model_observations: 7,
      },
      totals: { all: 48, pending: 17, resolved: 13 },
      total: 48,
      count: 20,
      available: 48,
    })

    renderLedger()
    await screen.findByText('current-page-0')
    expect(screen.getByTestId('metric-待复核').textContent).toContain('17')
    expect(screen.getByTestId('metric-已复核').textContent).toContain('13')
    expect(screen.getByTestId('metric-自动阻断').textContent).toContain('11')
    expect(screen.getByTestId('metric-模型观察').textContent).toContain('7')
    // tab 徽标来自后端 totals，而不是当前页长度。
    expect(screen.getByText('第 1 / 3 页')).toBeTruthy()
  })

  it('shows a visible failure state instead of an empty table when the ledger query fails', async () => {
    api.getRuntimeEvents.mockReset().mockRejectedValue(new Error('连接数据库失败'))
    renderLedger()

    expect(await screen.findByText(/历史事件加载失败/)).toBeTruthy()
    // 失败状态可见：同步指示灯进入异常，而不是悄悄呈现空表。
    expect(screen.getByText('同步异常')).toBeTruthy()
  })
})
