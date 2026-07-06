import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { getHosts, connectHost } from '../lib/api'
import { useDash } from '../lib/dash'
import { toConnState } from '../lib/conn'
import { Constellation } from '../components/Constellation'
import { RegisterModal } from '../components/RegisterModal'
import type { Host } from '../lib/types'

export function Home() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { state } = useDash()

  const [modalOpen, setModalOpen] = useState(false)

  const { data: hosts = [] } = useQuery<Host[]>({
    queryKey: ['hosts'],
    queryFn: () => getHosts(),
  })

  /**
   * Prefer live WS status from state.statuses; fall back to the host's
   * own `status` field from the REST list.
   */
  function connOf(id: string) {
    const live = state.statuses[id]
    if (live !== undefined) return toConnState(live)
    const h = hosts.find((host) => host.id === id)
    return toConnState(h?.status)
  }

  function onSelectHost(id: string) {
    const c = connOf(id)
    if (c === 'connected') { navigate('/host/' + id); return }
    if (c === 'connecting') return
    connectHost(id).catch(() => {})   // unconnected or failed → (re)connect; status updates live via WS
  }

  function onOpenOverview() {
    navigate('/overview')
  }

  function onRegister() {
    setModalOpen(true)
  }

  function onRegistered(host: Host) {
    queryClient.invalidateQueries({ queryKey: ['hosts'] })
    setModalOpen(false)
    // Optionally navigate to the new host's workspace:
    // navigate('/host/' + host.id)
    void host // suppress unused warning
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-canvas">
      <Constellation
        hosts={hosts}
        connOf={connOf}
        onSelectHost={onSelectHost}
        onOpenOverview={onOpenOverview}
        onRegister={onRegister}
        className="flex-1"
      />

      <RegisterModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        onRegistered={onRegistered}
      />
    </div>
  )
}
