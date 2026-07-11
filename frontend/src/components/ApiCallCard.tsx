import { useState, type ReactNode } from 'react'
import type { ApiEvent } from '../lib/types'
import { fmtBytes, fmtDur, fmtRelative, fmtTime, fmtTokens } from '../lib/format'
import { Block } from './Block'

function Badge({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 border border-border px-2.5 py-1 rounded-full font-mono text-[11px] text-text-secondary">
      {children}
    </span>
  )
}

export function ApiCallCard({ ev }: { ev: ApiEvent }) {
  const [open, setOpen] = useState(true)
  const bar = ev.outcome ? (ev.outcome === 'completed' ? 'bg-offline' : 'bg-danger') : 'bg-primary'
  const u = ev.usage

  return (
    <div className="shadow-sm relative mb-3 overflow-hidden border border-border bg-card transition-colors hover:bg-bg">
      <span className={`absolute inset-y-0 left-0 w-[2px] ${ev.hiddenAlert ? 'bg-danger' : bar}`} />
      {ev.hiddenAlert && (
        <div className="flex items-start gap-2 border-b border-danger/40 bg-danger/10 px-5 py-2 pl-5">
          <span className="mt-[2px] text-[11px] font-bold uppercase tracking-wider text-danger">⚠ 隐写注入</span>
          <span className="font-mono text-[11px] leading-5 text-text-secondary">
            检测到不可见 Unicode 注入(已记录告警，内容已入 Agent 上下文、无法拦截)：<span className="text-text">{ev.hiddenAlert}</span>
          </span>
        </div>
      )}
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center justify-between gap-3 px-4 py-3 pl-5 text-left"
      >
        <span className="font-mono text-[13px] text-text">{ev.provider} / {ev.model}</span>
        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-text-secondary">
          {ev.hostName && <span className="border border-border px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase tracking-wider text-text-secondary">{ev.hostName}</span>}
          <span title={fmtTime(ev.timestamp)}>{fmtRelative(ev.timestamp)}</span>
          <span>#{ev.runId.slice(0, 8)}</span>
          {ev.outcome ? (
            <span className={ev.outcome === 'completed' ? 'text-text-secondary' : 'text-danger'}>{ev.outcome === 'completed' ? 'completed' : ev.outcome}</span>
          ) : (
            <span className="text-warning">等待响应…</span>
          )}
        </div>
      </button>

      {open && (
        <div className="border-t border-border px-5 py-4">
          {ev.systemPrompt && <Block label="System Prompt">{ev.systemPrompt}</Block>}
          <Block label="User Prompt">{ev.prompt || '(empty)'}</Block>
          {!!ev.historyMessageCount && <Block label="History">{`${ev.historyMessageCount} messages`}</Block>}
          {ev.tools?.length ? <Block label="Tools">{JSON.stringify(ev.tools, null, 2)}</Block> : null}
          {ev.response != null && <Block label="Response">{ev.response || '(empty response)'}</Block>}
          {(u || ev.outcome) && (
            <div className="mt-3.5 flex flex-wrap gap-2">
              {u?.input != null && <Badge>IN {fmtTokens(u.input)}</Badge>}
              {u?.output != null && <Badge>OUT {fmtTokens(u.output)}</Badge>}
              {u?.cacheRead != null && <Badge>CACHE {fmtTokens(u.cacheRead)}</Badge>}
              {u?.total != null && <Badge>TOTAL {fmtTokens(u.total)}</Badge>}
              {ev.durationMs != null && <Badge>{fmtDur(ev.durationMs)}</Badge>}
              {ev.ttftMs != null && <Badge>TTFT {fmtDur(ev.ttftMs)}</Badge>}
              {ev.reqBytes != null && <Badge>REQ {fmtBytes(ev.reqBytes)}</Badge>}
              {ev.resBytes != null && <Badge>RES {fmtBytes(ev.resBytes)}</Badge>}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
