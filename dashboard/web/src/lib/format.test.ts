import { describe, expect, it } from 'vitest'
import { fmtBytes, fmtDur, fmtTime, fmtTokens } from './format'

describe('format helpers', () => {
  it('fmtTokens', () => {
    expect(fmtTokens(undefined)).toBe('—')
    expect(fmtTokens(512)).toBe('512')
    expect(fmtTokens(1500)).toBe('1.5k')
  })

  it('fmtBytes', () => {
    expect(fmtBytes(undefined)).toBe('')
    expect(fmtBytes(512)).toBe('512 B')
    expect(fmtBytes(2048)).toBe('2.0 KB')
  })

  it('fmtDur', () => {
    expect(fmtDur(undefined)).toBe('')
    expect(fmtDur(250)).toBe('250ms')
    expect(fmtDur(1500)).toBe('1.50s')
  })

  it('fmtTime returns empty for missing or invalid input', () => {
    expect(fmtTime(undefined)).toBe('')
    expect(fmtTime('')).toBe('')
    expect(fmtTime('not-a-date')).toBe('') // the Invalid-Date guard
  })

  it('fmtTime formats a valid ISO timestamp', () => {
    expect(fmtTime('2026-06-25T10:00:00Z')).not.toBe('')
  })
})
