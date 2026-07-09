import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { HostNode } from './HostNode'
import type { Host } from '../lib/types'

function makeHost(overrides: Partial<Host> = {}): Host {
  return {
    id: 'h1',
    name: 'test-host',
    address: 'localhost:8080',
    ...overrides,
  }
}

describe('HostNode', () => {
  it('renders 未连接 sub-label when unconnected', () => {
    render(<HostNode host={makeHost()} conn="unconnected" onSelect={() => {}} />)
    expect(screen.getByText('未连接')).toBeInTheDocument()
  })

  it('renders 连接中 sub-label when connecting', () => {
    render(<HostNode host={makeHost()} conn="connecting" onSelect={() => {}} />)
    expect(screen.getByText('连接中')).toBeInTheDocument()
  })

  it('renders 已连接 sub-label when connected', () => {
    render(<HostNode host={makeHost()} conn="connected" onSelect={() => {}} />)
    expect(screen.getByText('已连接')).toBeInTheDocument()
  })

  it('renders 连接失败 sub-label when failed', () => {
    render(<HostNode host={makeHost()} conn="failed" onSelect={() => {}} />)
    expect(screen.getByText('连接失败')).toBeInTheDocument()
  })

  it('connected node has a glow indicator element', () => {
    const { container } = render(
      <HostNode host={makeHost()} conn="connected" onSelect={() => {}} />,
    )
    // The glow indicator should exist: either a class containing 'glow' or a [data-glow] element
    const glowEl =
      container.querySelector('[data-glow]') ??
      container.querySelector('.node-glow') ??
      container.querySelector('[class*="glow"]')
    expect(glowEl).toBeTruthy()
  })

  it('failed node renders a red dot indicator', () => {
    const { container } = render(
      <HostNode host={makeHost()} conn="failed" onSelect={() => {}} />,
    )
    const redDot =
      container.querySelector('[data-red-dot]') ??
      container.querySelector('.node-red-dot') ??
      container.querySelector('[class*="sred"]') ??
      container.querySelector('[class*="red-dot"]')
    expect(redDot).toBeTruthy()
  })

  it('calls onSelect when clicked', () => {
    const onSelect = vi.fn()
    render(<HostNode host={makeHost()} conn="unconnected" onSelect={onSelect} />)
    screen.getByText('test-host').closest('button')?.click()
    expect(onSelect).toHaveBeenCalledTimes(1)
  })

  it('displays the host name', () => {
    render(<HostNode host={makeHost({ name: 'my-server' })} conn="unconnected" onSelect={() => {}} />)
    expect(screen.getByText('my-server')).toBeInTheDocument()
  })
})
