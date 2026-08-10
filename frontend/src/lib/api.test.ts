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

  it('passes the pagination cursor through unchanged', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ events: [], reviews: [], count: 0 }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    ))
    vi.stubGlobal('fetch', fetchMock)

    await getRuntimeEvents('7d', 200, 'cursor-42')

    const url = String(fetchMock.mock.calls[0]?.[0] ?? '')
    expect(url).toContain('range=7d')
    expect(url).toContain('cursor=cursor-42')
  })
})
