import { afterEach, describe, expect, it, vi } from 'vitest'

import { getRuntimeEvents } from './api'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('getRuntimeEvents', () => {
  it('sends the selected time window as the `range` query parameter', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ events: [], reviews: [], count: 0 }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ))
    vi.stubGlobal('fetch', fetchMock)

    await getRuntimeEvents('24h')

    const url = String(fetchMock.mock.calls[0]?.[0] ?? '')
    expect(url).toContain('range=24h')
    // 曾误发 range_key，被后端静默忽略；回归防护。
    expect(url).not.toContain('range_key')
  })

  it('passes offset pagination and filters through to the backend', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ events: [], reviews: [], count: 0 }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ))
    vi.stubGlobal('fetch', fetchMock)

    await getRuntimeEvents('all', 50, 100, { view: 'pending', host: 'host-1', query: 'nginx' })

    const url = String(fetchMock.mock.calls[0]?.[0] ?? '')
    expect(url).toContain('range=all')
    expect(url).toContain('limit=50')
    expect(url).toContain('offset=100')
    expect(url).toContain('view=pending')
    expect(url).toContain('host=host-1')
    expect(url).toContain('query=nginx')
  })
})
