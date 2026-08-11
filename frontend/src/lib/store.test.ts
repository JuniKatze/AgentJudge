import { describe, expect, it } from 'vitest'
import { initialState, reduce } from './store'
import type { WsMessage } from './types'

const request = (id: string, version = 1): WsMessage => ({
  type: 'approval_request', toolCallId: id, toolName: 'bash',
  params: { command: 'ls' }, runId: `run-${id}`, sessionId: `session-${id}`,
  hostId: 'host-a', hostName: 'Agent A', timestamp: '2026-08-03T00:00:00Z',
  version,
})

describe('approval event reducer', () => {
  it('does not let an older decision overwrite a newer terminal decision', () => {
    let state = reduce(initialState, request('call-1', 5))
    state = reduce(state, {
      type: 'approval_resolved', toolCallId: 'call-1', hostId: 'host-a',
      version: 7, decision: 'deny', reason: 'blocked', decidedBy: 'rules',
    })
    state = reduce(state, {
      type: 'approval_resolved', toolCallId: 'call-1', hostId: 'host-a', version: 6,
      decision: 'allow', reason: 'stale', decidedBy: 'watcher',
    })

    const item = state.items[0]
    expect(item.kind).toBe('tool')
    expect(item).toMatchObject({ status: 'resolved', version: 7, decision: 'deny' })
  })

  it('treats a reconnect snapshot as authoritative and keeps host statuses', () => {
    let state = reduce(initialState, {
      type: 'host_status', hostId: 'host-a', hostName: 'Agent A', status: 'connected',
    })
    state = reduce(state, request('expired-call'))
    state = reduce(state, { type: 'snapshot', events: [request('live-call', 3)] })

    expect(state.statuses).toEqual({ 'host-a': 'connected' })
    expect(state.items).toHaveLength(1)
    expect(state.items[0]).toMatchObject({ kind: 'tool', toolCallId: 'live-call', version: 3 })
  })

  it('deduplicates approval requests and dataflow edges', () => {
    let state = reduce(initialState, request('call-1'))
    state = reduce(state, request('call-1'))
    const edge: WsMessage = {
      type: 'dataflow_edge', hostId: 'host-a', sessionId: 'session-1',
      source_event: { tool_call_id: 'source', kind: 'read', detail: 'a' },
      sink_event: { tool_call_id: 'sink', kind: 'send', detail: 'b' },
      rule: 'cross-boundary', op: 'read-send', action: 'inspect', severity: 'high',
      evidence_level: 'call_provenance',
    }
    state = reduce(state, edge)
    state = reduce(state, edge)

    expect(state.toolCount).toBe(1)
    expect(state.items).toHaveLength(1)
    expect(state.edges).toHaveLength(1)
  })

  it('tracks live Watcher progress and ignores stale or late updates', () => {
    let state = reduce(initialState, request('call-live'))
    state = reduce(state, {
      type: 'approval_progress', toolCallId: 'call-live', hostId: 'host-a',
      sequence: 3, phase: 'watcher_reasoning', model: 'primary', iteration: 2,
      elapsedMs: 75_000, modelElapsedMs: 70_000,
      lastHeartbeatAt: '2026-08-03T00:01:15Z',
    })
    state = reduce(state, {
      type: 'approval_progress', toolCallId: 'call-live', hostId: 'host-a',
      sequence: 2, phase: 'switching_model', model: 'fallback', iteration: 0,
      elapsedMs: 74_000, modelElapsedMs: 0,
      lastHeartbeatAt: '2026-08-03T00:01:14Z',
    })
    expect(state.items[0]).toMatchObject({
      kind: 'tool', progress: { sequence: 3, model: 'primary', iteration: 2 },
      modelAttempts: [{ model: 'primary', elapsedMs: 70_000 }],
    })

    state = reduce(state, {
      type: 'approval_resolved', toolCallId: 'call-live', hostId: 'host-a',
      decision: 'deny', reason: 'cancelled',
      watcherDiagnosis: { category: 'provider_network', summary: '供应商连接失败', queue_ms: 4 },
      modelAttempts: [{ model: 'primary', elapsedMs: 75_500, status: 'llm_error', reason: 'provider_network' }],
    })
    state = reduce(state, {
      type: 'approval_progress', toolCallId: 'call-live', hostId: 'host-a',
      sequence: 4, phase: 'watcher_reasoning', model: 'fallback', iteration: 1,
      elapsedMs: 76_000, modelElapsedMs: 1_000,
      lastHeartbeatAt: '2026-08-03T00:01:16Z',
    })
    expect(state.items[0]).toMatchObject({
      status: 'resolved', decision: 'deny',
      watcherDiagnosis: { category: 'provider_network' },
      modelAttempts: [{ model: 'primary', elapsedMs: 75_500, reason: 'provider_network' }],
    })
  })
})
