import { useEffect, useRef, useCallback, useState } from 'react'
import type { WsMessage } from './types'
import { WS_RECONNECT_MS } from './time-budget'

export function useWebSocket(onMessage: (msg: WsMessage) => void) {
  const [connected, setConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const onMessageRef = useRef(onMessage)
  onMessageRef.current = onMessage

  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout>

    function connect() {
      if (stopped) return
      const protocol = location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${protocol}://${location.host}/ws`)
      wsRef.current = ws

      ws.onopen = () => {
        if (!stopped) setConnected(true)
      }

      ws.onmessage = (e) => {
        try {
          const msg: WsMessage = JSON.parse(e.data)
          onMessageRef.current(msg)
        } catch {
          // ignore malformed messages
        }
      }

      ws.onclose = (event) => {
        if (!stopped) {
          setConnected(false)
          if (event.code === 4001) {
            window.dispatchEvent(new Event('agentjudge:unauthorized'))
            return
          }
          if (event.code === 4000) return
          timer = setTimeout(connect, WS_RECONNECT_MS)
        }
      }

      ws.onerror = () => {
        ws.close()
      }
    }

    connect()

    return () => {
      stopped = true
      clearTimeout(timer)
      wsRef.current?.close()
    }
  }, [])

  const send = useCallback((data: unknown) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(data))
    }
  }, [])

  return { connected, send }
}
