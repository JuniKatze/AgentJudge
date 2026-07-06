import { describe, it, expect, vi, beforeEach } from 'vitest'
import * as api from './api'
function mockFetch(json: unknown, ok = true) {
  return vi.fn().mockResolvedValue({ ok, status: ok ? 200 : 500, json: async () => json, text: async () => '' })
}
beforeEach(() => { localStorage.clear() })
describe('per-host api', () => {
  it('getHostConfig hits /hosts/:id/config', async () => {
    const f = mockFetch({ global: {}, override: {}, effective: {} }); vi.stubGlobal('fetch', f)
    await api.getHostConfig('h1')
    expect(f.mock.calls[0][0]).toBe('/hosts/h1/config')
  })
  it('putHostConfig PUTs override JSON', async () => {
    const f = mockFetch({}); vi.stubGlobal('fetch', f)
    await api.putHostConfig('h1', { policy: { maxAutoAllowSeverity: 'low' } })
    const init = f.mock.calls[0][1]
    expect(init.method).toBe('PUT'); expect(JSON.parse(init.body).policy.maxAutoAllowSeverity).toBe('low')
  })
  it('getStats appends host_id', async () => {
    const f = mockFetch({}); vi.stubGlobal('fetch', f)
    await api.getStats('h1'); expect(f.mock.calls[0][0]).toBe('/api/stats?host_id=h1')
    await api.getStats(); expect(f.mock.calls[1][0]).toBe('/api/stats')
  })
  it('approveCandidate sends target', async () => {
    const f = mockFetch({}); vi.stubGlobal('fetch', f)
    await api.approveCandidate('c1', 'host')
    expect(JSON.parse(f.mock.calls[0][1].body).target).toBe('host')
  })
  it('updateHost PUTs to /hosts/:id', async () => {
    const f = mockFetch({ id: 'h1', name: 'x' }); vi.stubGlobal('fetch', f)
    await api.updateHost('h1', { name: 'x' })
    expect(f.mock.calls[0][0]).toBe('/hosts/h1'); expect(f.mock.calls[0][1].method).toBe('PUT')
  })
  it('getHostRules hits /hosts/:id/rules', async () => {
    const f = mockFetch({ globalActive: [], disabled: [], added: [], pending: [] }); vi.stubGlobal('fetch', f)
    await api.getHostRules('h1')
    expect(f.mock.calls[0][0]).toBe('/hosts/h1/rules')
  })
})
