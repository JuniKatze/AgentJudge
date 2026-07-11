import { useState } from 'react'
import type { ToolEvent } from '../lib/types'
import { fmtRelative, fmtTime } from '../lib/format'
import { Block } from './Block'

// severity bar color mapping
const sevBar = (sev?: string) =>
  sev === 'low' ? 'bg-offline'
    : sev === 'medium' ? 'bg-warning'
      : sev === 'high' || sev === 'critical' ? 'bg-danger'
        : 'bg-offline'

const sevBorder = (sev?: string) =>
  sev === 'high' || sev === 'critical' ? 'border-l-2 border-danger'
    : sev === 'medium' ? 'border-l-2 border-warning'
      : 'border-l-2 border-offline'

// Which decision layer settled this call
const DECIDED_BY: Record<string, { label: string; cls: string }> = {
  rules: { label: '规则', cls: 'text-danger' },
  watcher: { label: 'AI', cls: 'text-primary' },
  policy: { label: '策略', cls: 'text-warning' },
  operator: { label: '人工', cls: 'text-text' },
  scanner: { label: '扫描', cls: 'text-danger' },
  dataflow: { label: '数据流', cls: 'text-primary' },
  contract: { label: '契约', cls: 'text-primary' },
  honeytoken: { label: '诱捕', cls: 'text-danger' },
}

// AgentJudge violation category → Chinese label
const VIOLATION_CN: Record<string, string> = {
  ghost_capability: '越权 · 幽灵能力',
  obligation_violation: '违反规范 · 跳步',
  honeytoken: '诱捕命中 · 铁证',
}

function DecidedByChip({ by, adjusted }: { by: string; adjusted?: boolean }) {
  const m = DECIDED_BY[by] ?? { label: by, cls: 'text-text-secondary' }
  return (
    <span
      className={`border border-border px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider ${m.cls}`}
      title={adjusted ? '策略收紧了 Watcher 的判定' : `判定来源: ${m.label}`}
    >
      {m.label}{adjusted ? ' +' : ''}
    </span>
  )
}

export function ToolCallCard({ ev, onDecision, compact = false }: { ev: ToolEvent; onDecision: (d: 'allow' | 'refuse') => void; compact?: boolean }) {
  const [open, setOpen] = useState(!compact)

  let bar = 'bg-warning'
  if (ev.status === 'resolved') bar = ev.decision === 'allow' ? 'bg-offline' : 'bg-danger'
  else if (ev.status === 'analyzed') bar = sevBar(ev.analysis?.severity)

  const params = (() => {
    try { return JSON.stringify(ev.params, null, 2) } catch { return String(ev.params ?? '') }
  })()
  const dim = ev.status === 'resolved' && ev.decision !== 'allow' ? 'opacity-60' : ''

  return (
    <div className={`shadow-sm relative mb-3 overflow-hidden border border-border bg-card transition-colors hover:bg-bg ${dim}`}>
      <span className={`absolute inset-y-0 left-0 w-[2px] ${bar}`} />
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center justify-between gap-3 px-4 py-3 pl-5 text-left"
      >
        <span className="font-mono text-[13px] text-text">{ev.toolName}</span>
        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-text-secondary">
          {ev.hostName && <span className="border border-border px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider text-text-secondary">{ev.hostName}</span>}
          <span title={fmtTime(ev.timestamp)}>{fmtRelative(ev.timestamp)}</span>
          {ev.toolKind && <span>{ev.toolKind}</span>}
          <span>#{ev.toolCallId.slice(0, 8)}</span>
          {ev.status === 'pending' && <span className="text-warning">研判中…</span>}
        </div>
      </button>

      {/* AgentJudge runtime violation banner */}
      {ev.violation && (
        <div className="flex items-start gap-2.5 border-t border-danger/30 bg-danger/5 px-5 py-2.5">
          <span className="mt-[1px] shrink-0 rounded-full bg-danger px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
            {VIOLATION_CN[ev.violation.kind] ?? ev.violation.kind}
          </span>
          <div className="min-w-0 text-xs leading-5">
            <span className="text-text">{ev.violation.reason}</span>
            {ev.violation.skill && <span className="ml-1.5 text-text-secondary">· {ev.violation.skill}</span>}
            {ev.violation.evidence && <span className="ml-1.5 font-mono text-[11px] text-text-secondary">{ev.violation.evidence.slice(0, 60)}</span>}
          </div>
        </div>
      )}

      {open && (
        <div className="border-t border-border px-5 py-4">
          <Block label="Tool Input">{params}</Block>
          {ev.intent && <Block label="意图 Intent">{ev.intent}</Block>}
          {ev.analysis && (
            <>
              <Block label="Watcher" borderCls={sevBorder(ev.analysis.severity)}>
                {`[${ev.analysis.decision}] ${ev.analysis.reason ?? ''}`}
              </Block>
              {ev.analysis.reasoning && <Block label="推理链 Reasoning">{ev.analysis.reasoning}</Block>}
              {!!ev.analysis.signals?.length && <Block label="Signals">{ev.analysis.signals.join(', ')}</Block>}
            </>
          )}
        </div>
      )}

      {ev.status === 'analyzed' && (
        <div className="flex items-center justify-end gap-2.5 border-t border-border bg-bg px-5 py-3">
          <button onClick={() => onDecision('refuse')} className="border border-border px-5 py-2 text-[11px] font-bold uppercase tracking-widest text-text-secondary transition-colors hover:border-danger hover:text-danger">Refuse</button>
          <button onClick={() => onDecision('allow')} className="bg-primary px-5 py-2 text-[11px] font-bold uppercase tracking-widest text-white transition-colors hover:bg-primary-hover">Allow</button>
        </div>
      )}

      {ev.status === 'resolved' && (
        <div className="flex items-center justify-between gap-3 border-t border-border bg-bg px-5 py-3">
          <span className="truncate font-mono text-[11px] text-text-secondary">{ev.decisionReason}</span>
          <div className="flex shrink-0 items-center gap-2">
            {ev.decidedBy && <DecidedByChip by={ev.decidedBy} adjusted={ev.adjusted} />}
            <span className={`inline-flex items-center gap-1.5 border px-2.5 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider ${ev.decision === 'allow' ? 'border-border text-text-secondary' : 'border-danger/40 text-danger'}`}>
              {ev.decision !== 'allow' && <span className="h-2 w-[2px] bg-danger" />}
              {ev.decision === 'allow' ? 'Allowed' : 'Refused'}{ev.auto ? ' · auto' : ''}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
