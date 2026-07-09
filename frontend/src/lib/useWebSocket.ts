import { useCallback, useEffect, useRef, useState } from 'react'
import type { WsMessage } from './types'

// Connect to the dashboard's viewer WebSocket, auto-reconnect, and dispatch
// parsed messages to `onMessage`. Returns the live connection state and a
// `sendDecision` helper for operator ALLOW/REFUSE.
export function useWebSocket(onMessage: (m: WsMessage) => void) {
  const [connected, setConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const cbRef = useRef(onMessage)
  cbRef.current = onMessage

  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined

    const connect = () => {
      const tk = localStorage.getItem('dash_token')
      const ws = new WebSocket(`ws://${location.host}/ws${tk ? `?token=${encodeURIComponent(tk)}` : ''}`)
      wsRef.current = ws
      ws.onopen = () => setConnected(true)
      ws.onclose = () => {
        setConnected(false)
        if (!stopped) timer = setTimeout(connect, 3000)
      }
      ws.onerror = () => ws.close()
      ws.onmessage = (e) => {
        try {
          cbRef.current(JSON.parse(e.data) as WsMessage)
        } catch {
          /* ignore malformed frames */
        }
      }
    }
    connect()

    return () => {
      stopped = true
      if (timer) clearTimeout(timer)
      wsRef.current?.close()
    }
  }, [])

  const sendDecision = useCallback((toolCallId: string, hostId: string, decision: 'allow' | 'refuse') => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'approval_decision', toolCallId, hostId, decision }))
    }
  }, [])

  return { connected, sendDecision }
}
