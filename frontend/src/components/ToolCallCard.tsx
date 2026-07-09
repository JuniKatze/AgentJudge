import { useState } from 'react'
import type { ToolEvent } from '../lib/store'
import { fmtRelative, fmtTime } from '../lib/format'
import { Block } from './Block'

// literal class strings so Tailwind's content scanner keeps them
const sevBar = (sev?: string) =>
  sev === 'low' ? 'bg-surf3'
    : sev === 'medium' ? 'bg-low'
      : sev === 'high' || sev === 'critical' ? 'bg-sred'
        : 'bg-surf3'

const sevBorder = (sev?: string) =>
  sev === 'high' || sev === 'critical' ? 'border-l-2 border-sred'
    : sev === 'medium' ? 'border-l-2 border-low'
      : 'border-l-2 border-surf3'

// Which decision layer settled this call — restrained colored text on a neutral plate.
const DECIDED_BY: Record<string, { label: string; cls: string }> = {
  rules: { label: '规则', cls: 'text-mred' },
  watcher: { label: 'AI', cls: 'text-mblue' },
  policy: { label: '策略', cls: 'text-samber' },
  operator: { label: '人工', cls: 'text-ink' },
  scanner: { label: '扫描', cls: 'text-mred' },
  dataflow: { label: '数据流', cls: 'text-mviolet' },
  contract: { label: '契约', cls: 'text-accent' },
  honeytoken: { label: '诱捕', cls: 'text-sred' },
}

// AgentJudge 违规类别 → 中文标签
const VIOLATION_CN: Record<string, string> = {
  ghost_capability: '越权 · 幽灵能力',
  obligation_violation: '违反规范 · 跳步',
  honeytoken: '诱捕命中 · 铁证',
}

function DecidedByChip({ by, adjusted }: { by: string; adjusted?: boolean }) {
  const m = DECIDED_BY[by] ?? { label: by, cls: 'text-mid' }
  return (
    <span
      className={`border border-line px-2 py-0.5 rounded-pill text-[10px] font-semibold uppercase tracking-eyebrow ${m.cls}`}
      title={adjusted ? '策略收紧了 Watcher 的判定' : `判定来源: ${m.label}`}
    >
      {m.label}{adjusted ? ' +' : ''}
    </span>
  )
}

export function ToolCallCard({ ev, onDecision, compact = false }: { ev: ToolEvent; onDecision: (d: 'allow' | 'refuse') => void; compact?: boolean }) {
  // 速览档默认折叠(一行一动作),点开看详情
  const [open, setOpen] = useState(!compact)

  let bar = 'bg-samber'
  if (ev.status === 'resolved') bar = ev.decision === 'allow' ? 'bg-surf3' : 'bg-sred'
  else if (ev.status === 'analyzed') bar = sevBar(ev.analysis?.severity)

  const params = (() => {
    try { return JSON.stringify(ev.params, null, 2) } catch { return String(ev.params ?? '') }
  })()
  const dim = ev.status === 'resolved' && ev.decision !== 'allow' ? 'opacity-60' : ''

  return (
    <div className={`raised relative mb-3 overflow-hidden border border-line bg-surf1 transition-colors hover:bg-surf2 ${dim}`}>
      <span className={`absolute inset-y-0 left-0 w-[2px] ${bar}`} />
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center justify-between gap-3 px-4 py-3 pl-5 text-left"
      >
        <span className="font-mono text-[13px] text-ink">{ev.toolName}</span>
        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-low">
          {ev.hostName && <span className="border border-line px-2 py-0.5 rounded-pill text-[10px] font-semibold uppercase tracking-eyebrow text-mid">{ev.hostName}</span>}
          <span title={fmtTime(ev.timestamp)}>{fmtRelative(ev.timestamp)}</span>
          {ev.toolKind && <span>{ev.toolKind}</span>}
          <span>#{ev.toolCallId.slice(0, 8)}</span>
          {ev.status === 'pending' && <span className="text-samber">研判中…</span>}
        </div>
      </button>

      {/* AgentJudge 运行时违规横幅 —— 契约越界 / 跳步 / 诱捕 */}
      {ev.violation && (
        <div className="flex items-start gap-2.5 border-t border-sred/30 bg-sred/5 px-5 py-2.5">
          <span className="mt-[1px] shrink-0 rounded-pill bg-sred px-2 py-0.5 text-[10px] font-bold uppercase tracking-eyebrow text-white">
            {VIOLATION_CN[ev.violation.kind] ?? ev.violation.kind}
          </span>
          <div className="min-w-0 text-[12px] leading-5">
            <span className="text-ink">{ev.violation.reason}</span>
            {ev.violation.skill && <span className="ml-1.5 text-low">· {ev.violation.skill}</span>}
            {ev.violation.evidence && <span className="ml-1.5 font-mono text-[11px] text-low">{ev.violation.evidence.slice(0, 60)}</span>}
          </div>
        </div>
      )}

      {open && (
        <div className="border-t border-line px-5 py-4">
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
        <div className="flex items-center justify-end gap-2.5 border-t border-line bg-canvas px-5 py-3">
          <button onClick={() => onDecision('refuse')} className="border border-line px-5 py-2 text-[11px] font-bold uppercase tracking-label text-mid transition-colors hover:border-sred hover:text-sred">Refuse</button>
          <button onClick={() => onDecision('allow')} className="bg-ink px-5 py-2 text-[11px] font-bold uppercase tracking-label text-canvas transition-colors hover:bg-mid">Allow</button>
        </div>
      )}

      {ev.status === 'resolved' && (
        <div className="flex items-center justify-between gap-3 border-t border-line bg-canvas px-5 py-3">
          <span className="truncate font-mono text-[11px] text-mid">{ev.decisionReason}</span>
          <div className="flex shrink-0 items-center gap-2">
            {ev.decidedBy && <DecidedByChip by={ev.decidedBy} adjusted={ev.adjusted} />}
            <span className={`inline-flex items-center gap-1.5 border px-2.5 py-0.5 rounded-pill text-[10px] font-semibold uppercase tracking-eyebrow ${ev.decision === 'allow' ? 'border-line text-mid' : 'border-sred/40 text-sred'}`}>
              {ev.decision !== 'allow' && <span className="h-2 w-[2px] bg-sred" />}
              {ev.decision === 'allow' ? 'Allowed' : 'Refused'}{ev.auto ? ' · auto' : ''}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
