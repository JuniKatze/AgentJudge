import { createContext, useContext, useReducer, useCallback, useRef } from 'react'
import type { ReactNode } from 'react'
import type { EventState } from './store'
import { initialState, reduce } from './store'
import { useWebSocket } from './ws'
import type { WsMessage } from './types'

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

export function DashProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reduce, initialState)
  const wsRef = useRef<WebSocket | null>(null)

  const connected = typeof window !== 'undefined' && !!wsRef.current && wsRef.current.readyState === WebSocket.OPEN

  useWebSocket(useCallback((msg: WsMessage) => {
    dispatch(msg)
  }, []))

  const sendDecision = useCallback((_toolCallId: string, _hostId: string, _decision: 'allow' | 'refuse') => {
    // Stub: decision sending is handled elsewhere in v2
  }, [])

  return (
    <DashContext.Provider value={{ state, connected, sendDecision }}>
      {children}
    </DashContext.Provider>
  )
}
