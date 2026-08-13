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
    api.getRuntimeEvents.mockReset().mockResolvedValue({
      events: [{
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
        reviewPriority: 'urgent',
        analysis: { decision: 'allow', severity: 'medium', confidence: 0.71 },
      }],
      reviews: [{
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
      }],
      count: 1,
      available: 1,
      truncated: false,
      next_cursor: null,
      range: '1h',
      since: new Date().toISOString(),
      generated_at: new Date().toISOString(),
      snapshot_until: new Date().toISOString(),
    })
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

  it('loads an older cursor page without replacing the current events', async () => {
    const user = userEvent.setup()
    const first = await api.getRuntimeEvents()
    api.getRuntimeEvents.mockReset()
      .mockResolvedValueOnce({ ...first, truncated: true, next_cursor: 'older-page' })
      .mockResolvedValueOnce({
        ...first,
        events: [{
          ...first.events[0],
          toolCallId: 'call-review-older',
          params: { command: 'journalctl --since yesterday' },
          createdAt: 0,
        }],
        reviews: [],
        truncated: false,
        next_cursor: null,
      })

    renderLedger()
    await user.click(await screen.findByRole('button', { name: '加载更多' }))

    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      '1h', 200, 'older-page',
    ))
    expect(screen.getAllByText('systemctl restart nginx').length).toBeGreaterThan(0)
    expect(screen.getAllByText('journalctl --since yesterday').length).toBeGreaterThan(0)
  })

  it('recovers automatically when the pagination cursor expires', async () => {
    // 游标过期(页面停留/切走标签页超过后端宽限期)时:自动重建首屏快照并提示,
    // 而不是让陈旧的英文错误卡住「加载更多」。
    const user = userEvent.setup()
    const first = await api.getRuntimeEvents()
    api.getRuntimeEvents.mockReset()
      .mockResolvedValueOnce({ ...first, truncated: true, next_cursor: 'stale-page' })
      .mockRejectedValueOnce(new Error('cursor is expired or does not match the requested range'))
      .mockResolvedValueOnce({ ...first, truncated: true, next_cursor: 'fresh-page' })
      .mockResolvedValueOnce({
        ...first,
        events: [{
          ...first.events[0],
          toolCallId: 'call-recovered-older',
          params: { command: 'journalctl --since last-week' },
          createdAt: 0,
        }],
        reviews: [],
        truncated: false,
        next_cursor: null,
      })

    renderLedger()
    await user.click(await screen.findByRole('button', { name: '加载更多' }))

    // 过期错误被识别:重建首屏(不带 cursor)并提示重试
    await waitFor(() => expect(toast).toHaveBeenCalledWith(
      '数据已更新，请再点一次「加载更多」查看更早事件', 'ok',
    ))
    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith('1h'))

    // 重建后使用新游标可以正常翻页
    await user.click(await screen.findByRole('button', { name: '加载更多' }))
    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith(
      '1h', 200, 'fresh-page',
    ))
    expect(screen.getAllByText('journalctl --since last-week').length).toBeGreaterThan(0)
  })

  it('sends the selected time window to the backend instead of filtering a 1h page locally', async () => {
    // 回归防护：时间窗选择必须通过 range 参数传给服务端（曾有 range_key 参数
    // 名漂移，后端恒按默认 1h 出数、翻页游标够不到更早数据）。
    const user = userEvent.setup()
    renderLedger()
    await screen.findByText('systemctl restart nginx')

    await user.selectOptions(screen.getByLabelText('时间范围'), '24h')
    await user.click(screen.getByRole('button', { name: '筛选' }))

    await waitFor(() => expect(api.getRuntimeEvents).toHaveBeenLastCalledWith('24h'))
  })

  it('shows a visible failure state instead of an empty table when the ledger query fails', async () => {
    api.getRuntimeEvents.mockReset().mockRejectedValue(new Error('连接数据库失败'))
    renderLedger()

    expect(await screen.findByText(/历史事件加载失败/)).toBeTruthy()
    // 失败状态可见：同步指示灯进入异常，而不是悄悄呈现空表。
    expect(screen.getByText('同步异常')).toBeTruthy()
  })
})
