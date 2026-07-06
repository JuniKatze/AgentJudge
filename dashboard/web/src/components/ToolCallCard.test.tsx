import { describe, expect, it, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ToolCallCard } from './ToolCallCard'
import type { ToolEvent } from '../lib/store'

function ev(overrides: Partial<ToolEvent> = {}): ToolEvent {
  return {
    kind: 'tool',
    toolCallId: 'tc-abc12345',
    hostId: 'h1',
    hostName: '云Agent',
    toolName: 'exec',
    params: { command: 'cat /etc/shadow' },
    timestamp: '2026-06-25T10:00:00Z',
    status: 'pending',
    createdAt: 1,
    ...overrides,
  }
}

describe('ToolCallCard', () => {
  it('renders a resolved deny card with the decidedBy chip + reason', () => {
    render(
      <ToolCallCard
        ev={ev({ status: 'resolved', decision: 'deny', decisionReason: '[规则拦截] shadow', decidedBy: 'rules', auto: true })}
        onDecision={() => {}}
      />,
    )
    expect(screen.getByText('exec')).toBeInTheDocument()
    expect(screen.getByText(/Refused/i)).toBeInTheDocument()
    expect(screen.getByText('规则')).toBeInTheDocument() // decidedBy chip
    expect(screen.getByText(/规则拦截/)).toBeInTheDocument()
  })

  it('shows ALLOW/REFUSE buttons when analyzed and fires onDecision', () => {
    const onDecision = vi.fn()
    render(
      <ToolCallCard
        ev={ev({ status: 'analyzed', analysis: { decision: 'ask', severity: 'high', reason: 'suspicious' } })}
        onDecision={onDecision}
      />,
    )
    fireEvent.click(screen.getByText('Refuse'))
    expect(onDecision).toHaveBeenCalledWith('refuse')
  })
})
