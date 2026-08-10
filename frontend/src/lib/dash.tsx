import { useReducer, useCallback } from 'react'
import type { ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { initialState, reduce } from './store'
import { useWebSocket } from './ws'
import type { WsMessage } from './types'
import { DashContext } from './dash-context'

export function DashProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reduce, initialState)
  const queryClient = useQueryClient()

  // WS 只负责事件推送与通知；审批/复核决策走 HTTP API。
  const { connected, protocolError } = useWebSocket(useCallback((msg: WsMessage) => {
    if (msg.type === 'skill_synced' || msg.type === 'skill_removed') {
      void queryClient.invalidateQueries({ queryKey: ['skills'] })
    }
    dispatch(msg)
  }, [queryClient]))

  return (
    <DashContext.Provider value={{ state, connected, protocolError }}>
      {children}
    </DashContext.Provider>
  )
}
