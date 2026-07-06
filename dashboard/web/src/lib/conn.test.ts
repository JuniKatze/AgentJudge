import { describe, it, expect } from 'vitest'
import { toConnState } from './conn'

describe('toConnState — backend status → ConnState mapping', () => {
  it('maps connected → connected', () => {
    expect(toConnState('connected')).toBe('connected')
  })

  it('maps connecting → connecting', () => {
    expect(toConnState('connecting')).toBe('connecting')
  })

  it('maps error → failed', () => {
    expect(toConnState('error')).toBe('failed')
  })

  it('maps failed → failed', () => {
    expect(toConnState('failed')).toBe('failed')
  })

  it('maps disconnected → unconnected', () => {
    expect(toConnState('disconnected')).toBe('unconnected')
  })

  it('maps offline → unconnected', () => {
    expect(toConnState('offline')).toBe('unconnected')
  })

  it('maps undefined → unconnected', () => {
    expect(toConnState(undefined)).toBe('unconnected')
  })

  it('maps unknown string → unconnected', () => {
    expect(toConnState('someUnknownStatus')).toBe('unconnected')
  })
})
