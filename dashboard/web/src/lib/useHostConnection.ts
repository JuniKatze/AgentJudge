import { useEffect } from 'react'
import { connectHost, disconnectHost } from './api'

export function useHostConnection(hostId: string): void {
  useEffect(() => {
    connectHost(hostId).catch(() => {})
    return () => {
      disconnectHost(hostId).catch(() => {})
    }
  }, [hostId])
}
