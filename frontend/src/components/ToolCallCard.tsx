import { useState } from 'react'
import type { ToolEvent } from '../lib/types'
import { fmtRelative, fmtTime } from '../lib/format'
import { Block } from './Block'
import Icon from './Icon'

const sevBorder = (s?: string) => s === 'high' || s === 'critical' ? 'border-l-2 border-signal-red' : s === 'medium' ? 'border-l-2 border-signal-amber' : 'border-l-2 border-offline'

const DECIDED: Record<string, { label: string; cls: string }> = {
  rules: { label: '规则', cls: 'text-signal-red' }, watcher: { label: 'AI', cls: 'text-accent' },
  policy: { label: '策略', cls: 'text-signal-amber' }, operator: { label: '人工(兼容)', cls: 'text-text' },
  scanner: { label: '扫描', cls: 'text-signal-red' }, dataflow: { label: '数据流', cls: 'text-accent' },
  contract: { label: '契约', cls: 'text-accent' }, honeytoken: { label: '诱捕', cls: 'text-signal-red' },
  operator_logout: { label: '退出保护', cls: 'text-signal-red' },
}

const VIO: Record<string, string> = { ghost_capability: '越权·幽灵能力', obligation_violation: '违反规范·跳步', honeytoken: '诱捕命中·铁证' }

function argPreview(p: unknown): string {
  if (p == null) return ''
  try { return JSON.stringify(p).slice(0, 160) } catch { return String(p).slice(0, 160) }
}

export function ToolCallCard({ ev, onDecision }: { ev: ToolEvent; onDecision?: (d: 'allow' | 'refuse') => void }) {
  const [open, setOpen] = useState(false)
  const bar = ev.status === 'pending' ? 'bg-accent' : ev.status === 'analyzed' ? 'bg-signal-amber' : ev.decision === 'allow' ? 'bg-signal-green' : ev.decision === 'deny' || ev.decision === 'refuse' ? 'bg-signal-red' : 'bg-border-strong'
  const dim = ev.status === 'resolved' && ev.decision !== 'allow' ? 'opacity-60' : ''
  const sev = ev.analysis?.severity

  return (
    <div className={`relative mb-3 overflow-hidden rounded-xl border border-border bg-surface-1 transition-all duration-200 hover:border-accent/20 ${dim}`}>
      <div className={`absolute inset-x-0 top-0 h-[2px] ${bar}`} />
      <button type="button" onClick={() => setOpen(!open)} className="w-full text-left px-4 py-3">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <span className={`text-[13px] font-semibold text-text truncate ${ev.toolKind === 'exec' ? 'font-mono' : ''}`}>{ev.toolName}</span>
            {sev && <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${sevBorder(sev)}`}>{sev}</span>}
          </div>
          <div className="flex items-center gap-3 shrink-0">
            {ev.hostName && <span className="text-[11px] text-text-muted hidden sm:inline">{ev.hostName}</span>}
            {ev.intent && <span className="text-[11px] text-text-secondary text-right max-w-[160px] truncate hidden sm:inline">{String(ev.intent).slice(0, 60)}</span>}
            {ev.status === 'pending' && <span className="text-[11px] font-semibold text-signal-amber animate-dot-pulse">待分析</span>}
            {ev.status === 'analyzed' && ev.analysis && (
              <span className={`text-[11px] font-semibold ${ev.analysis.decision === 'deny' ? 'text-signal-red' : ev.analysis.decision === 'ask' ? 'text-signal-amber' : 'text-signal-green'}`}>
                {ev.analysis.decision === 'allow' ? 'AI:放行' : ev.analysis.decision === 'deny' ? 'AI:拒绝' : 'AI:需复核'}
              </span>
            )}
            {ev.status === 'resolved' && ev.decision === 'allow' && <span className="text-[11px] font-semibold text-signal-green">已放行</span>}
            {ev.status === 'resolved' && (ev.decision === 'deny' || ev.decision === 'refuse') && <span className="text-[11px] font-semibold text-signal-red">已拦截</span>}
            <span className="text-[10px] text-text-muted tabular-nums">{fmtRelative(ev.timestamp) || fmtTime(ev.timestamp)}</span>
          </div>
        </div>
      </button>

      {open && (
        <div className="px-4 pb-4 border-t border-border pt-3 space-y-3">
          {ev.violation && (
            <div className="flex items-center gap-2 rounded-lg border border-signal-red/30 bg-signal-red/5 px-3 py-2 text-[11px] font-semibold text-signal-red">
              <Icon name="warning" size={13} /> {VIO[ev.violation.kind] || ev.violation.kind} — {ev.violation.reason}
            </div>
          )}
          {ev.intent && <Block label="意图">{String(ev.intent)}</Block>}
          {ev.params != null && <Block label="参数">{argPreview(ev.params)}</Block>}
          {ev.analysis && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
              <div><span className="text-text-muted">决策</span><br /><span className="font-semibold text-text">{ev.analysis.decision}</span></div>
              <div><span className="text-text-muted">严重度</span><br /><span className={`font-semibold ${ev.analysis.severity === 'critical' || ev.analysis.severity === 'high' ? 'text-signal-red' : ev.analysis.severity === 'medium' ? 'text-signal-amber' : 'text-text'}`}>{ev.analysis.severity}</span></div>
              <div><span className="text-text-muted">置信度</span><br /><span className="font-semibold text-text">{(ev.analysis.confidence ?? 0).toFixed(2)}</span></div>
              <div><span className="text-text-muted">裁定方</span><br /><span className={`font-semibold ${(DECIDED[ev.decidedBy || ''] || DECIDED[ev.analysis.watcherDecision || ''] || {}).cls || 'text-text'}`}>{(DECIDED[ev.decidedBy || ''] || { label: ev.decidedBy || '—' }).label}</span></div>
              {ev.analysis.reasoning && <div className="col-span-full"><span className="text-text-muted">分析</span><br /><span className="text-text-secondary text-xs">{ev.analysis.reasoning}</span></div>}
            </div>
          )}
          {ev.status === 'analyzed' && onDecision && (
            <div className="flex items-center justify-end gap-2.5 border-t border-border pt-3">
              <button onClick={() => onDecision('refuse')} className="rounded-lg border border-border bg-surface-1 px-5 py-2 text-[11px] font-bold uppercase tracking-wider text-text-secondary hover:border-signal-red hover:bg-signal-red/5 hover:text-signal-red transition-all duration-200">拦截</button>
              <button onClick={() => onDecision('allow')} className="rounded-md bg-accent px-5 py-2 text-[11px] font-semibold text-white hover:bg-accent-hover transition-colors duration-150">放行</button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
