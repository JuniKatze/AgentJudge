import { useEffect } from 'react'
import { Outlet, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { WorkspaceHeader } from '../components/WorkspaceHeader'
import { useDash } from '../lib/dash'
import { toConnState } from '../lib/conn'
import { getHosts, disconnectHost } from '../lib/api'

export function HostWorkspace() {
  const { id = '' } = useParams<{ id: string }>()

  // Connection was established on the home page before entry.
  // Only disconnect when leaving (unmount or host switch).
  useEffect(() => {
    return () => {
      disconnectHost(id).catch(() => {})
    }
  }, [id])

  // Resolve the host object
  const { data: hosts = [] } = useQuery({ queryKey: ['hosts'], queryFn: getHosts })
  const host = hosts.find((h) => h.id === id)

  // Resolve live connection state from dash context, falling back to host.status
  const { state } = useDash()
  const conn = toConnState(state.statuses[id] ?? host?.status)

  return (
    <div data-testid="page-workspace" className="flex h-screen flex-col bg-canvas">
      <WorkspaceHeader host={host} conn={conn} />
      <main className="relative flex-1 overflow-y-auto">
        <div className="relative mx-auto max-w-[1120px] px-8 py-8">
          <Outlet />
        </div>
      </main>
    </div>
  )
}
