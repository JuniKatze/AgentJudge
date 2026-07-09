import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render } from '@testing-library/react'
import { useHostConnection } from './useHostConnection'

vi.mock('./api', () => ({
  connectHost: vi.fn().mockResolvedValue(undefined),
  disconnectHost: vi.fn().mockResolvedValue(undefined),
}))

import * as api from './api'

function TestComponent({ hostId }: { hostId: string }) {
  useHostConnection(hostId)
  return <div data-testid="test-component">{hostId}</div>
}

describe('useHostConnection', () => {
  beforeEach(() => {
    vi.mocked(api.connectHost).mockClear()
    vi.mocked(api.disconnectHost).mockClear()
  })

  it('calls connectHost with hostId on mount', () => {
    const { unmount } = render(<TestComponent hostId="h1" />)
    expect(api.connectHost).toHaveBeenCalledOnce()
    expect(api.connectHost).toHaveBeenCalledWith('h1')
    unmount()
  })

  it('calls disconnectHost with hostId on unmount', () => {
    const { unmount } = render(<TestComponent hostId="h1" />)
    unmount()
    expect(api.disconnectHost).toHaveBeenCalledOnce()
    expect(api.disconnectHost).toHaveBeenCalledWith('h1')
  })

  it('disconnects previous and connects new hostId when hostId changes', () => {
    const { rerender, unmount } = render(<TestComponent hostId="h1" />)
    expect(api.connectHost).toHaveBeenCalledWith('h1')

    vi.mocked(api.connectHost).mockClear()
    vi.mocked(api.disconnectHost).mockClear()

    rerender(<TestComponent hostId="h2" />)
    expect(api.disconnectHost).toHaveBeenCalledWith('h1')
    expect(api.connectHost).toHaveBeenCalledWith('h2')

    unmount()
  })
})
