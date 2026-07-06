import type { ConnState } from './types'

/**
 * Maps backend host_status strings to the ConnState enum.
 * 'connected'  → 'connected'
 * 'connecting' → 'connecting'
 * 'error'      → 'failed'
 * 'failed'     → 'failed'
 * else (undefined / 'disconnected' / 'offline' / unknown) → 'unconnected'
 */
export function toConnState(status: string | undefined): ConnState {
  switch (status) {
    case 'connected':
      return 'connected'
    case 'connecting':
      return 'connecting'
    case 'error':
    case 'failed':
      return 'failed'
    default:
      return 'unconnected'
  }
}
