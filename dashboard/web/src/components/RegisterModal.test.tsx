import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import { RegisterModal } from './RegisterModal'
import type { Host } from '../lib/types'

// Mock api module
vi.mock('../lib/api', () => ({
  addHost: vi.fn(),
}))

import * as api from '../lib/api'

const mockHost: Host = {
  id: 'h1',
  name: 'My Server',
  address: 'localhost:8080',
}

beforeEach(() => {
  vi.clearAllMocks()
})

function typeInto(el: HTMLElement, value: string) {
  fireEvent.change(el, { target: { value } })
}

describe('RegisterModal', () => {
  it('renders nothing when open=false', () => {
    render(<RegisterModal open={false} onClose={() => {}} onRegistered={() => {}} />)
    expect(screen.queryByText('注册主机')).toBeNull()
  })

  it('renders fields when open=true', () => {
    render(<RegisterModal open={true} onClose={() => {}} onRegistered={() => {}} />)
    expect(screen.getByText('注册主机')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('my-server')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('host:port')).toBeInTheDocument()
  })

  it('shows validation error when name is empty and submit is clicked', async () => {
    render(<RegisterModal open={true} onClose={() => {}} onRegistered={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: /注册$/i }))
    await waitFor(() => {
      expect(screen.getByText('名称不能为空')).toBeInTheDocument()
    })
    expect(api.addHost).not.toHaveBeenCalled()
  })

  it('shows validation error when address has no colon', async () => {
    render(<RegisterModal open={true} onClose={() => {}} onRegistered={() => {}} />)
    typeInto(screen.getByPlaceholderText('my-server'), 'My Server')
    typeInto(screen.getByPlaceholderText('host:port'), 'localhost')
    fireEvent.click(screen.getByRole('button', { name: /注册$/i }))
    await waitFor(() => {
      expect(screen.getByText(/必须包含/)).toBeInTheDocument()
    })
    expect(api.addHost).not.toHaveBeenCalled()
  })

  it('calls addHost and onRegistered on valid submit', async () => {
    const onRegistered = vi.fn()
    vi.mocked(api.addHost).mockResolvedValue(mockHost)
    render(<RegisterModal open={true} onClose={() => {}} onRegistered={onRegistered} />)

    typeInto(screen.getByPlaceholderText('my-server'), 'My Server')
    typeInto(screen.getByPlaceholderText('host:port'), 'localhost:8080')

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /注册$/i }))
    })

    await waitFor(() => {
      expect(api.addHost).toHaveBeenCalledWith('My Server', 'localhost:8080', '')
      expect(onRegistered).toHaveBeenCalledWith(mockHost)
    })
  })

  it('calls addHost with token when token is provided', async () => {
    const onRegistered = vi.fn()
    vi.mocked(api.addHost).mockResolvedValue(mockHost)
    render(<RegisterModal open={true} onClose={() => {}} onRegistered={onRegistered} />)

    typeInto(screen.getByPlaceholderText('my-server'), 'My Server')
    typeInto(screen.getByPlaceholderText('host:port'), 'localhost:8080')
    typeInto(screen.getByPlaceholderText('token (可选)'), 'secret-token')

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /注册$/i }))
    })

    await waitFor(() => {
      expect(api.addHost).toHaveBeenCalledWith('My Server', 'localhost:8080', 'secret-token')
    })
  })

  it('calls onClose when scrim is clicked', () => {
    const onClose = vi.fn()
    const { container } = render(
      <RegisterModal open={true} onClose={onClose} onRegistered={() => {}} />,
    )
    const scrim = container.querySelector('[data-scrim]')
    expect(scrim).toBeTruthy()
    fireEvent.click(scrim!)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('calls onClose when ESC is pressed', () => {
    const onClose = vi.fn()
    render(<RegisterModal open={true} onClose={onClose} onRegistered={() => {}} />)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('does not call addHost when address is empty', async () => {
    render(<RegisterModal open={true} onClose={() => {}} onRegistered={() => {}} />)
    typeInto(screen.getByPlaceholderText('my-server'), 'My Server')
    fireEvent.click(screen.getByRole('button', { name: /注册$/i }))
    await waitFor(() => {
      expect(screen.getByText('地址不能为空，格式 host:port')).toBeInTheDocument()
    })
    expect(api.addHost).not.toHaveBeenCalled()
  })
})
