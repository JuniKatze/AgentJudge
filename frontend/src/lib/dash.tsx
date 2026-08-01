import { useReducer, useCallback } from 'react'
import type { ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { initialState, reduce } from './store'
import { useWebSocket } from './ws'
import type { WsMessage } from './types'
import { toast } from './toast-store'
import { DashContext } from './dash-context'
import { useAuth } from './auth-context'

export function DashProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reduce, initialState)
  const queryClient = useQueryClient()
  const { user } = useAuth()

  const { connected, send } = useWebSocket(useCallback((msg: WsMessage) => {
    if (msg.type === 'approval_conflict') {
      toast(msg.resolvedBy ? `该审批已由 ${msg.resolvedBy} 处理` : '该审批已经被处理', 'info')
    }
    if (msg.type === 'approval_error') {
      toast(msg.message || '审批提交失败', 'error')
    }
    if (msg.type === 'approval_escalated') {
      toast('审批 SLA 到期，已升级并再次通知', 'info')
    }
    if (msg.type === 'approval_reviewed') {
      toast(msg.message || `已由 ${msg.reviewer} 预审，等待第二人确认`, 'info')
    }
    if (msg.type === 'approval_resolved' && [user?.username, 'operator', 'local-dashboard', 'dashboard-token'].includes(msg.decidedBy || '')) {
      const action = msg.decision === 'allow' ? '允许' : '拒绝'
      if (msg.deliveryApplied === false) toast(`${action}已提交，但 OpenClaw 未确认应用`, 'error')
      else toast(`${action}已由 OpenClaw 确认应用`, 'ok')
    }
    if (msg.type === 'skill_synced' || msg.type === 'skill_removed') {
      void queryClient.invalidateQueries({ queryKey: ['skills'] })
    }
    dispatch(msg)
  }, [queryClient, user?.username]))

  const sendDecision = useCallback((toolCallId: string, decision: 'allow' | 'refuse', reason?: string, allowSession?: boolean) => {
    // The backend binds transport to the host captured with the original
    // approval request; the browser never supplies a routing target.
    send({ type: 'approval_decision', toolCallId, decision, reason: reason || '', allowSession: Boolean(allowSession) })
  }, [send])

  return (
    <DashContext.Provider value={{ state, connected, sendDecision }}>
      {children}
    </DashContext.Provider>
  )
}
