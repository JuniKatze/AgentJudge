import { useEffect, useRef, useCallback, useState } from 'react'
import type { WsMessage } from './types'
import { WS_RECONNECT_MS } from './time-budget'

export function useWebSocket(onMessage: (msg: WsMessage) => void) {
  const [connected, setConnected] = useState(false)
  const [protocolError, setProtocolError] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const onMessageRef = useRef(onMessage)
  onMessageRef.current = onMessage

  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout>

    function connect() {
      if (stopped) return
      setProtocolError(false)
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
          // A malformed supervision message is a contract failure, not an
          // event that can safely disappear from the operator's view.
          setProtocolError(true)
          setConnected(false)
          ws.close(4000, 'invalid supervision message')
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

  return { connected, protocolError, send }
}
