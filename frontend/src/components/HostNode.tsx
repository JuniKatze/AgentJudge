/**
 * HostNode — circular connection-state node for the Constellation landing.
 *
 * Connection semantics (Global Constraints):
 *   unconnected → grey-dim ring, grey dot outline
 *   connecting  → mblue ring pulse, mblue dot pulse
 *   connected   → mblue solid ring + glow + mblue dot glow
 *   failed      → grey ring + small sred dot
 */

import type { Host, ConnState } from '../lib/types'

interface HostNodeProps {
  host: Host
  conn: ConnState
  onSelect: () => void
}

/** Map ConnState → status sub-label */
const CONN_LABEL: Record<ConnState, string> = {
  unconnected: '未连接',
  connecting:  '连接中',
  connected:   '已连接',
  failed:      '连接失败',
}

/** Map ConnState → subtle affordance hint */
const CONN_HINT: Record<ConnState, string> = {
  unconnected: '点击连接',
  connecting:  '连接中…',
  connected:   '点击进入',
  failed:      '连接失败 · 重试',
}

/**
 * Ring pseudo-element is emulated via an absolutely-positioned ring div
 * (avoids inline SVG while keeping Tailwind-compatible classes).
 * The ring div uses the CSS mask trick: a full-circle padding ring with
 * the inner area masked out → a clean coloured ring border.
 */
export function HostNode({ host, conn, onSelect }: HostNodeProps) {
  const isConnected   = conn === 'connected'
  const isConnecting  = conn === 'connecting'
  const isFailed      = conn === 'failed'
  const isUnconnected = conn === 'unconnected'

  // ── ring styling
  const ringColorCls = isConnected || isConnecting
    ? 'bg-mblue'
    : 'bg-[#5a5a5a]'
  const ringOpacityCls = isUnconnected ? 'opacity-40' : 'opacity-100'
  const ringAnimCls    = isConnecting  ? 'animate-[constellation-ringpulse_1.2s_ease-in-out_infinite]' : ''

  // ── node glow (connected only)
  const glowStyle = isConnected
    ? { boxShadow: '0 0 18px rgba(0,102,204,0.28)' }
    : undefined

  // ── status dot
  const dotEl = isFailed
    ? (
      <span
        data-red-dot
        className="node-red-dot mt-[5px] h-[7px] w-[7px] rounded-full bg-sred"
        style={{ boxShadow: '0 0 7px rgba(226,39,24,0.55)' }}
      />
    )
    : isConnected
      ? (
        <span
          data-glow
          className="node-glow mt-[5px] h-[7px] w-[7px] rounded-full bg-mblue"
          style={{ boxShadow: '0 0 7px rgba(0,102,204,0.5)' }}
        />
      )
      : isConnecting
        ? (
          <span
            className="mt-[5px] h-[7px] w-[7px] rounded-full bg-mblue animate-[constellation-ringpulse_1.2s_ease-in-out_infinite]"
          />
        )
        : (
          /* unconnected: empty outline dot */
          <span
            className="mt-[5px] h-[6px] w-[6px] rounded-full border border-[#666] bg-transparent"
          />
        )

  return (
    <button
      type="button"
      onClick={onSelect}
      className="group relative flex h-[60px] w-[60px] cursor-pointer flex-col items-center justify-center rounded-full border border-line bg-surf2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
      style={glowStyle}
      aria-label={`${host.name} — ${CONN_LABEL[conn]}`}
    >
      {/* Colour ring (inset) */}
      <span
        aria-hidden
        className={`pointer-events-none absolute inset-[-4px] rounded-full ${ringColorCls} ${ringOpacityCls} ${ringAnimCls}`}
        style={{
          WebkitMask: 'linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0)',
          WebkitMaskComposite: 'xor',
          maskComposite: 'exclude',
          padding: '1.5px',
        }}
      />

      {/* Host name */}
      <span
        className={`z-10 max-w-[52px] truncate text-[11px] font-bold leading-none ${isUnconnected ? 'text-mid' : 'text-ink'}`}
      >
        {host.name}
      </span>

      {/* Status dot */}
      {dotEl}

      {/* Sub-label */}
      <span
        className="z-10 mt-[2px] text-[7px] font-normal uppercase tracking-[0.12em] text-low"
      >
        {CONN_LABEL[conn]}
      </span>

      {/* Affordance hint — shown on hover via group-hover */}
      <span
        aria-hidden
        className={`
          pointer-events-none absolute -bottom-[18px] left-1/2 -translate-x-1/2
          whitespace-nowrap text-[7px] font-normal tracking-[0.1em] opacity-0
          transition-opacity duration-200 group-hover:opacity-100
          ${isFailed ? 'text-sred' : 'text-mblue'}
        `}
      >
        {CONN_HINT[conn]}
      </span>
    </button>
  )
}
