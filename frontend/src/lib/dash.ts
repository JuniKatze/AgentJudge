import { createContext, useContext } from 'react'
import type { EventState } from './store'

export interface Dash {
  state: EventState
  connected: boolean
  sendDecision: (toolCallId: string, hostId: string, decision: 'allow' | 'refuse') => void
}

export const DashContext = createContext<Dash | null>(null)

export function useDash(): Dash {
  const c = useContext(DashContext)
  if (!c) throw new Error('useDash must be used within DashContext')
  return c
}
