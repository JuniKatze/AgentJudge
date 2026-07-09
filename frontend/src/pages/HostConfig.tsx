import { PolicyForm } from './Policy'
import { HostSettings } from './HostSettings'

export function HostConfig() {
  return (
    <div data-testid="page-host-config" className="flex flex-col gap-6">
      <PolicyForm />
      <HostSettings />
    </div>
  )
}
