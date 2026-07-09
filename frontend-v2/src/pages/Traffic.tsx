import { useCallback, useRef, useState } from 'react'
import { useWebSocket } from '../lib/ws'
import type {
  ApprovalRequestMsg,
  ApprovalResolvedMsg,
  LlmInputMsg,
  LlmOutputMsg,
  ModelCallEndedMsg,
  ToolCallEvent,
  LlmCallEvent,
  TrafficEvent,
} from '../lib/types'

const MAX_EVENTS = 200

export default function Traffic() {
  const [events, setEvents] = useState<TrafficEvent[]>([])
  const [paused, setPaused] = useState(false)
  const [filter, setFilter] = useState<'all' | 'tool' | 'llm'>('all')
  const pausedRef = useRef(false)
  const eventsRef = useRef<TrafficEvent[]>([])

  useWebSocket(useCallback((msg) => {
    if (pausedRef.current) return

    let ev: TrafficEvent | null = null

    if (msg.type === 'approval_request') {
      const m = msg as ApprovalRequestMsg
      ev = {
        kind: 'tool_call',
        id: m.toolCallId,
        hostName: m.hostName || m.hostId,
        toolName: m.toolName,
        args: JSON.stringify(m.params || {}).slice(0, 200),
        intent: m.intent,
        ts: Date.now(),
      }
    }

    if (msg.type === 'approval_resolved') {
      const m = msg as ApprovalResolvedMsg
      const updated = eventsRef.current.map(e =>
        e.kind === 'tool_call' && e.id === m.toolCallId
          ? { ...e, decision: m.finalAction, decidedBy: m.decidedBy, reason: m.finalReason }
          : e
      ) as TrafficEvent[]
      eventsRef.current = updated.slice(0, MAX_EVENTS)
      setEvents([...eventsRef.current])
      return
    }

    if (msg.type === 'llm_input') {
      const m = msg as LlmInputMsg
      ev = {
        kind: 'llm_call',
        id: m.runId,
        hostName: m.hostId,
        model: m.model,
        tokens: 0,
        durationMs: 0,
        outcome: 'running',
        ts: Date.now(),
      }
    }

    if (msg.type === 'model_call_ended') {
      const m = msg as ModelCallEndedMsg
      // Update matching llm_call with outcome + duration
      const llo = msg as LlmOutputMsg
      const updated = eventsRef.current.map(e =>
        e.kind === 'llm_call' && e.id === m.runId
          ? { ...e, outcome: m.outcome, durationMs: m.durationMs }
          : e
      ) as TrafficEvent[]
      eventsRef.current = updated.slice(0, MAX_EVENTS)
      setEvents([...eventsRef.current])
      return
    }

    if (msg.type === 'llm_output') {
      const m = msg as LlmOutputMsg
      // Update token count on matching llm_call
      const updated = eventsRef.current.map(e =>
        e.kind === 'llm_call' && e.id === m.runId
          ? { ...e, tokens: (e as LlmCallEvent).tokens || (m.usage?.input_tokens || 0) + (m.usage?.output_tokens || 0) }
          : e
      ) as TrafficEvent[]
      eventsRef.current = updated.slice(0, MAX_EVENTS)
      setEvents([...eventsRef.current])
      return
    }

    if (ev) {
      eventsRef.current = [ev, ...eventsRef.current].slice(0, MAX_EVENTS)
      setEvents([...eventsRef.current])
    }
  }, []))

  const filtered = events.filter(e => {
    if (filter === 'tool') return e.kind === 'tool_call'
    if (filter === 'llm') return e.kind === 'llm_call'
    return true
  })

  const decisionColor = (d?: string) => {
    if (!d) return 'text-text-secondary'
    if (d === 'allow') return 'text-success'
    if (d === 'deny') return 'text-danger'
    return 'text-warning'
  }

  const decisionLabel = (d?: string) => {
    if (!d) return '等待中'
    if (d === 'allow') return '放行'
    if (d === 'deny') return '拒绝'
    return '转人工'
  }

  return (
    <div className="flex flex-col h-full">
      {/* Top bar */}
      <div className="flex items-center gap-3 mb-4 flex-wrap">
        <div className="flex items-center gap-1 bg-card border border-border rounded-md p-0.5">
          {(['all', 'tool', 'llm'] as const).map(f => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={`px-3 py-1 text-xs rounded transition-colors ${
                filter === f ? 'bg-primary text-white' : 'text-text-secondary hover:text-text'
              }`}
            >
              {f === 'all' ? '全部' : f === 'tool' ? '工具调用' : 'LLM 调用'}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-2 text-xs text-text-secondary">
          <span>事件 {events.length}</span>
          <button
            onClick={() => { setPaused(!paused); pausedRef.current = !paused }}
            className={`px-2 py-1 rounded border transition-colors ${
              paused
                ? 'bg-warning/10 border-warning/30 text-warning'
                : 'border-border hover:bg-black/5'
            }`}
          >
            {paused ? '▶ 继续' : '⏸ 暂停'}
          </button>
        </div>
      </div>

      {/* Stream */}
      <div className="flex-1 overflow-y-auto space-y-2">
        {filtered.length === 0 ? (
          <div className="text-center text-text-secondary text-sm py-16">等待事件...</div>
        ) : (
          filtered.map((event, i) => (
            <div
              key={`${event.kind}-${event.id}-${i}`}
              className="bg-card rounded-md border border-border px-4 py-3 text-sm hover:border-primary/20 transition-colors"
            >
              {event.kind === 'tool_call' ? (
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 mb-1">
                      <span className="text-xs font-mono text-primary bg-primary/8 px-1.5 py-0.5 rounded">
                        {event.toolName}
                      </span>
                      <span className="text-xs text-text-secondary">{event.hostName}</span>
                      {event.intent && (
                        <span className="text-xs text-text-secondary truncate max-w-60">意图: {event.intent}</span>
                      )}
                    </div>
                    <div className="text-xs text-text-secondary font-mono truncate">
                      {event.args}
                    </div>
                  </div>
                  <div className="shrink-0 flex flex-col items-end gap-1">
                    <span className={`text-xs font-medium ${decisionColor(event.decision)}`}>
                      {decisionLabel(event.decision)}
                    </span>
                    {event.decidedBy && (
                      <span className="text-[10px] text-text-secondary">由 {event.decidedBy}</span>
                    )}
                    <span className="text-[10px] text-text-secondary">
                      {new Date(event.ts).toLocaleTimeString('zh-CN')}
                    </span>
                  </div>
                </div>
              ) : (
                <div className="flex items-center justify-between gap-4">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-xs font-mono text-success bg-success/8 px-1.5 py-0.5 rounded">
                      LLM
                    </span>
                    <span className="text-xs text-text-secondary">{event.hostName}</span>
                    <span className="text-xs text-text-secondary">{event.model}</span>
                  </div>
                  <div className="flex items-center gap-3 text-xs text-text-secondary shrink-0">
                    {event.tokens > 0 && <span>{event.tokens} tokens</span>}
                    {event.durationMs > 0 && <span>{event.durationMs}ms</span>}
                    <span className={event.outcome === 'success' ? 'text-success' : event.outcome === 'error' ? 'text-danger' : ''}>
                      {event.outcome}
                    </span>
                    <span>{new Date(event.ts).toLocaleTimeString('zh-CN')}</span>
                  </div>
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  )
}
