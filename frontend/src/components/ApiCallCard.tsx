import { useState, type ReactNode } from 'react'
import type { ApiEvent } from '../lib/types'
import { fmtBytes, fmtDur, fmtRelative, fmtTime, fmtTokens } from '../lib/format'
import { Block } from './Block'
import Icon from './Icon'

function Badge({ children }: { children: ReactNode }) {
  return <span className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface-2 px-2.5 py-1 font-mono text-[11px] tabular-nums text-text-secondary">{children}</span>
}

export function ApiCallCard({ ev }: { ev: ApiEvent }) {
  const [open, setOpen] = useState(true)
  const bar = ev.outcome ? (ev.outcome === 'completed' ? 'bg-signal-green' : 'bg-signal-red') : 'bg-accent'
  const u = ev.usage

  return (
    <div className="relative mb-3 overflow-hidden rounded-xl border border-border bg-surface-1 transition-all duration-200 hover:border-accent/20">
      <div className={`absolute inset-x-0 top-0 h-[2px] ${ev.hiddenAlert ? 'bg-signal-red' : bar}`} />
      {ev.hiddenAlert && (
        <div className="flex items-start gap-2 border-b border-signal-red/30 bg-signal-red/5 px-5 py-2.5 pt-3">
          <span className="mt-[2px] inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-signal-red"><Icon name="warning" size={13} />隐写注入</span>
          <span className="font-mono text-[11px] leading-5 text-text-secondary">{ev.hiddenAlert.slice(0, 120)}</span>
        </div>
      )}
      <button type="button" onClick={() => setOpen(!open)} className="w-full text-left px-4 py-3 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <span className="text-[13px] font-semibold text-text">{ev.model || `${ev.provider}`}</span>
          {ev.sessionId && <span className="text-[10px] text-text-muted font-mono hidden sm:inline">{ev.sessionId.slice(0, 10)}</span>}
        </div>
        <div className="flex items-center gap-3 shrink-0">
          {ev.hostName && <span className="text-[11px] text-text-muted hidden sm:inline">{ev.hostName}</span>}
          {u && <span className="text-[11px] text-text-secondary tabular-nums font-mono">{fmtTokens(u.input)}→{fmtTokens(u.output)}</span>}
          {ev.durationMs != null && <span className="text-[11px] text-text-muted tabular-nums">{fmtDur(ev.durationMs)}</span>}
          {ev.outcome && <span className={`text-[11px] font-semibold ${ev.outcome === 'completed' ? 'text-signal-green' : 'text-signal-red'}`}>{ev.outcome === 'completed' ? '完成' : '失败'}</span>}
          <span className="text-[10px] text-text-muted tabular-nums">{fmtRelative(ev.timestamp) || fmtTime(ev.timestamp)}</span>
        </div>
      </button>
      {open && (
        <div className="px-4 pb-4 border-t border-border pt-3 space-y-3">
          {ev.systemPrompt && <Block label="System">{ev.systemPrompt.slice(0, 300)}</Block>}
          {ev.prompt && <Block label="Prompt">{ev.prompt.slice(0, 400)}</Block>}
          {ev.response && <Block label="Response">{ev.response.slice(0, 400)}</Block>}
          <div className="flex flex-wrap gap-2">
            {u && <Badge>{fmtTokens(u.input)} tokens in</Badge>}
            {u && <Badge>{fmtTokens(u.output)} tokens out</Badge>}
            {u?.cacheRead != null && u.cacheRead > 0 && <Badge>{fmtTokens(u.cacheRead)} cache hit</Badge>}
            {u?.cacheWrite != null && u.cacheWrite > 0 && <Badge>+ {fmtTokens(u.cacheWrite)} cache written</Badge>}
            {ev.reqBytes != null && <Badge>↑ {fmtBytes(ev.reqBytes)}</Badge>}
            {ev.resBytes != null && <Badge>↓ {fmtBytes(ev.resBytes)}</Badge>}
            {ev.ttftMs != null && <Badge>TTFT {fmtDur(ev.ttftMs)}</Badge>}
            {ev.historyMessageCount != null && <Badge>{ev.historyMessageCount} messages</Badge>}
          </div>
        </div>
      )}
    </div>
  )
}
