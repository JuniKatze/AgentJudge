import { useState, type ReactNode } from 'react'
import type { ApiEvent } from '../lib/store'
import { fmtBytes, fmtDur, fmtRelative, fmtTime, fmtTokens } from '../lib/format'
import { Block } from './Block'

function Badge({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 border border-line px-2.5 py-1 rounded-pill font-mono text-[11px] text-mid">
      {children}
    </span>
  )
}

export function ApiCallCard({ ev }: { ev: ApiEvent }) {
  const [open, setOpen] = useState(true)
  const bar = ev.outcome ? (ev.outcome === 'completed' ? 'bg-surf3' : 'bg-sred') : 'bg-mblue'
  const u = ev.usage

  return (
    <div className="raised relative mb-3 overflow-hidden border border-line bg-surf1 transition-colors hover:bg-surf2">
      <span className={`absolute inset-y-0 left-0 w-[2px] ${ev.hiddenAlert ? 'bg-sred' : bar}`} />
      {ev.hiddenAlert && (
        <div className="flex items-start gap-2 border-b border-sred/40 bg-sred/10 px-5 py-2 pl-5">
          <span className="mt-[2px] text-[11px] font-bold uppercase tracking-eyebrow text-sred">⚠ 隐写注入</span>
          <span className="font-mono text-[11px] leading-5 text-mid">
            检测到不可见 Unicode 注入(已记录告警，内容已入 Agent 上下文、无法拦截)：<span className="text-ink">{ev.hiddenAlert}</span>
          </span>
        </div>
      )}
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center justify-between gap-3 px-4 py-3 pl-5 text-left"
      >
        <span className="font-mono text-[13px] text-ink">{ev.provider} / {ev.model}</span>
        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-low">
          {ev.hostName && <span className="border border-line px-2 py-0.5 rounded-pill text-[10px] font-semibold uppercase tracking-eyebrow text-mid">{ev.hostName}</span>}
          <span title={fmtTime(ev.timestamp)}>{fmtRelative(ev.timestamp)}</span>
          <span>#{ev.runId.slice(0, 8)}</span>
          {ev.outcome ? (
            <span className={ev.outcome === 'completed' ? 'text-mid' : 'text-sred'}>{ev.outcome === 'completed' ? 'completed' : ev.outcome}</span>
          ) : (
            <span className="text-samber">等待响应…</span>
          )}
        </div>
      </button>

      {open && (
        <div className="border-t border-line px-5 py-4">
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
