import { createContext, useContext } from 'react'
import type { EventState } from './store'

export interface Dash {
  state: EventState
  connected: boolean
  sendDecision: (toolCallId: string, decision: 'allow' | 'refuse', reason?: string, allowSession?: boolean) => void
}

export const DashContext = createContext<Dash | null>(null)

export function useDash(): Dash {
  const context = useContext(DashContext)
  if (!context) throw new Error('useDash must be used within DashContext')
  return context
}
