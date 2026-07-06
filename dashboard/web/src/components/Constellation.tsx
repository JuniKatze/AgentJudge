/**
 * Constellation — BMW-M landing visual.
 *
 * Layout semantics (ported from approved mockup landing-ondemand.html):
 *   • Black canvas arena with a faint radial mblue glow from the top.
 *   • Center 总览 hub: dark surf3 radial-gradient circle, single mblue ring
 *     (::before mask trick), faint blue breathing glow (::after keyframe).
 *   • One orbit ring (.ring) + one inner decorative ring (.ring.r2).
 *   • Host nodes orbit the hub via slow CSS rotation; labels kept upright by
 *     a counter-rotation wrapper (.upr / .satpos).
 *   • Data-flow pulse travels spoke ONLY for connected hosts (spoke hidden
 *     otherwise).
 *   • Hovering the arena pauses all rotation (animation-play-state:paused
 *     via arena-hover class on the arena element).
 *   • Bottom-center circular "+ 注册主机" button with mblue dashed outline.
 *   • Entrance stagger on mount.
 *
 * CSS-only animations (no Motion library).
 * All tokens from tailwind.config.ts (canvas/surf1/surf3/line/mblue etc.).
 */

import { useState, useEffect } from 'react'
import type { Host, ConnState } from '../lib/types'
import { HostNode } from './HostNode'
import { MStripe } from './bmw'

interface ConstellationProps {
  hosts: Host[]
  connOf: (id: string) => ConnState
  onSelectHost: (id: string) => void
  onOpenOverview: () => void
  onRegister: () => void
  className?: string
}

/** How far from centre each node sits (px). Matches the approved mockup's 122px arm. */
const ORBIT_RADIUS = 128

/**
 * Distribute N nodes evenly around a circle, starting at top.
 * Returns angles in degrees.
 */
function spreadAngles(n: number): number[] {
  if (n === 0) return []
  return Array.from({ length: n }, (_, i) => (360 / n) * i - 90)
}

export function Constellation({
  hosts,
  connOf,
  onSelectHost,
  onOpenOverview,
  onRegister,
  className = '',
}: ConstellationProps) {
  const [mounted, setMounted] = useState(false)
  // Trigger entrance stagger after first paint
  useEffect(() => {
    const id = requestAnimationFrame(() => setMounted(true))
    return () => cancelAnimationFrame(id)
  }, [])

  const angles = spreadAngles(hosts.length)
  // Orbit period — matches approved mockup (46 s)
  const ORBIT_DURATION = 46

  return (
    <div
      className={`relative flex h-full flex-col ${className}`}
      style={{ opacity: mounted ? 1 : 0, transition: 'opacity 0.5s ease' }}
    >
      {/* ── Wordmark + eyebrow strip ─────────────────────────────────────── */}
      <div
        className="flex items-center justify-between border-b border-line px-6 py-[13px]"
        style={{
          opacity: mounted ? 1 : 0,
          animation: mounted
            ? 'constellation-fadein 0.5s cubic-bezier(0.16,1,0.3,1) both'
            : undefined,
        }}
      >
        <div className="flex items-center gap-[13px]">
          <div>
            <div className="text-[14px] font-bold uppercase tracking-[0.06em] text-ink">
              守约 SkillGuard
            </div>
            <div className="mt-[4px] text-[8px] font-normal uppercase tracking-[0.22em] text-low">
              Agent Skill Security
            </div>
          </div>
          <MStripe className="h-[14px] w-[50px]" />
        </div>
        <div className="text-[11px] font-normal uppercase tracking-[0.14em] text-low">
          控制中枢
        </div>
      </div>

      {/* ── Arena ─────────────────────────────────────────────────────────── */}
      <div
        className="constellation-arena relative flex-1 overflow-hidden"
        style={{
          background:
            'radial-gradient(55% 45% at 50% 6%, rgba(0,102,204,0.06), transparent 62%),' +
            'radial-gradient(45% 40% at 88% 82%, rgba(98,84,214,0.05), transparent 60%),' +
            'linear-gradient(180deg, #ffffff 0%, #f3f5f9 100%)',
        }}
      >
        {/* ── Atmospheric aurora —— 缓慢漂移的柔光,营造层次与动态感 ── */}
        <div aria-hidden className="aurora aurora-a" />
        <div aria-hidden className="aurora aurora-b" />
        <div aria-hidden className="aurora aurora-c" />
        {/* Hover-pause: CSS .constellation-arena:hover targets children via global CSS below */}

        {/* ── Decorative orbit rings ──────────────────────────────────────── */}
        <div
          aria-hidden
          className="constellation-ring pointer-events-none absolute left-1/2 top-1/2"
          style={{
            width: 292,
            height: 292,
            marginLeft: -146,
            marginTop: -146,
            border: '1px dashed rgba(0,102,204,0.18)',
            borderRadius: '50%',
            animation: `constellation-spin ${60}s linear infinite`,
          }}
        />
        <div
          aria-hidden
          className="constellation-ring pointer-events-none absolute left-1/2 top-1/2"
          style={{
            width: 208,
            height: 208,
            marginLeft: -104,
            marginTop: -104,
            border: '1px dashed rgba(20,40,80,0.10)',
            borderRadius: '50%',
            animation: `constellation-spin ${42}s linear infinite reverse`,
          }}
        />

        {/* ── Orbit wrapper (rotates all nodes together) ──────────────────── */}
        <div
          className="constellation-orbit absolute"
          style={{
            left: '50%',
            top: '50%',
            width: 0,
            height: 0,
            animation: `constellation-spin ${ORBIT_DURATION}s linear infinite`,
          }}
        >
          {hosts.map((host, i) => {
            const angleDeg = angles[i]
            const isConnected = connOf(host.id) === 'connected'
            const staggerDelay = `${i * 0.12}s`

            return (
              <div
                key={host.id}
                className="constellation-arm absolute"
                style={{
                  left: 0,
                  top: 0,
                  transformOrigin: '0 0',
                  transform: `rotate(${angleDeg}deg)`,
                  opacity: mounted ? 1 : 0,
                  transition: `opacity 0.5s ease ${staggerDelay}`,
                }}
              >
                {/* Data-flow spoke — only visible + animated for connected hosts */}
                <div
                  aria-hidden
                  className="constellation-spoke absolute"
                  style={{
                    left: 0,
                    top: -1,
                    height: 2,
                    width: ORBIT_RADIUS,
                    backgroundSize: '240% 100%',
                    background:
                      'linear-gradient(90deg, rgba(0,102,204,0) 0%, rgba(0,102,204,0) 44%, #0066cc 50%, rgba(0,102,204,0) 56%, rgba(0,102,204,0) 100%)',
                    animation: isConnected
                      ? `constellation-flow 2.8s linear infinite`
                      : undefined,
                    opacity: isConnected ? 1 : 0,
                  }}
                />

                {/* Counter-rotation wrapper keeps the label upright */}
                <div
                  className="constellation-upr absolute"
                  style={{
                    left: ORBIT_RADIUS,
                    top: 0,
                    animation: `constellation-spinrev ${ORBIT_DURATION}s linear infinite`,
                  }}
                >
                  {/* Extra counter-rotate to undo the arm's static offset */}
                  <div style={{ transform: `rotate(${-angleDeg}deg)` }}>
                    <div style={{ transform: 'translate(-50%, -50%)' }}>
                      <HostNode
                        host={host}
                        conn={connOf(host.id)}
                        onSelect={() => onSelectHost(host.id)}
                      />
                    </div>
                  </div>
                </div>
              </div>
            )
          })}
        </div>

        {/* ── Hub — 总览 ───────────────────────────────────────────────────── */}
        <div
          className="absolute left-1/2 top-1/2 z-10"
          style={{ transform: 'translate(-50%, -50%)' }}
        >
          <button
            type="button"
            onClick={onOpenOverview}
            aria-label="总览 — 打开全局概况"
            className="constellation-hub group relative flex cursor-pointer flex-col items-center justify-center rounded-full focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            style={{
              width: 116,
              height: 116,
              background: 'radial-gradient(circle at 42% 30%, #ffffff, #eef1f6)',
              boxShadow: '0 10px 34px rgba(20,40,80,0.12), inset 0 1px 0 rgba(255,255,255,0.9)',
            }}
          >
            {/* mblue ring via mask — brightens on hover */}
            <span
              aria-hidden
              className="pointer-events-none absolute rounded-full bg-mblue transition-opacity duration-300 group-hover:opacity-100 opacity-80"
              style={{
                inset: -6,
                padding: 2,
                WebkitMask:
                  'linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0)',
                WebkitMaskComposite: 'xor',
                maskComposite: 'exclude',
              }}
            />
            {/* Hover glow amplification */}
            <span
              aria-hidden
              className="pointer-events-none absolute rounded-full opacity-0 transition-opacity duration-300 group-hover:opacity-100"
              style={{
                inset: -8,
                boxShadow: '0 0 22px rgba(0,102,204,0.35)',
                borderRadius: '50%',
              }}
            />
            {/* Breathing glow */}
            <span
              aria-hidden
              data-glow
              className="constellation-hub-glow node-glow pointer-events-none absolute rounded-full"
              style={{
                inset: -6,
                animation: 'constellation-glow 4s ease-in-out infinite',
              }}
            />

            <span className="z-10 text-[15px] font-bold tracking-[0.05em] text-ink">
              总览
            </span>
            <span className="z-10 mt-[3px] text-[8px] font-normal tracking-[0.26em] text-mid uppercase">
              OVERVIEW
            </span>
            {/* Affordance hint — visible on hover */}
            <span
              aria-hidden
              className="z-10 mt-[4px] text-[7px] font-normal tracking-[0.16em] text-mblue opacity-0 transition-opacity duration-200 group-hover:opacity-100"
            >
              全局配置 ›
            </span>
          </button>
        </div>

        {/* ── Hover-pause + aurora style injection ──────────────────────────── */}
        <style>{`
          .constellation-arena:hover .constellation-orbit,
          .constellation-arena:hover .constellation-ring,
          .constellation-arena:hover .constellation-upr,
          .constellation-arena:hover .constellation-spoke {
            animation-play-state: paused !important;
          }
          .aurora {
            position: absolute; border-radius: 50%; pointer-events: none;
            filter: blur(60px); opacity: 0.55; mix-blend-mode: multiply;
            will-change: transform;
          }
          .aurora-a { width: 460px; height: 460px; left: 8%;  top: -8%;
            background: radial-gradient(circle, rgba(0,102,204,0.30), transparent 68%);
            animation: aurora-drift-a 26s ease-in-out infinite; }
          .aurora-b { width: 520px; height: 520px; right: 2%; top: 18%;
            background: radial-gradient(circle, rgba(98,84,214,0.22), transparent 68%);
            animation: aurora-drift-b 32s ease-in-out infinite; }
          .aurora-c { width: 400px; height: 400px; left: 30%; bottom: -14%;
            background: radial-gradient(circle, rgba(0,168,150,0.16), transparent 68%);
            animation: aurora-drift-c 30s ease-in-out infinite; }
          @keyframes aurora-drift-a { 0%,100%{transform:translate(0,0)} 50%{transform:translate(60px,40px)} }
          @keyframes aurora-drift-b { 0%,100%{transform:translate(0,0)} 50%{transform:translate(-50px,30px)} }
          @keyframes aurora-drift-c { 0%,100%{transform:translate(0,0)} 50%{transform:translate(40px,-30px)} }
          @media (prefers-reduced-motion: reduce) { .aurora { animation: none !important; } }
        `}</style>
      </div>

      {/* ── Register bar (bottom sibling) ────────────────────────────────── */}
      <div
        className="constellation-regbar flex items-center justify-center gap-[10px] border-t border-line bg-surf1"
        style={{ height: 52 }}
      >
        <button
          type="button"
          onClick={onRegister}
          className="constellation-regbtn group flex items-center gap-[10px] cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
          aria-label="注册主机"
        >
          <span
            className="constellation-regcirc flex h-[30px] w-[30px] items-center justify-center rounded-full border border-dashed border-mblue text-mblue text-[18px] transition-colors transition-transform duration-200 group-hover:bg-mblue group-hover:text-canvas group-hover:rotate-90"
          >
            +
          </span>
          <span className="text-[11px] font-bold uppercase tracking-[0.14em] text-ink">
            注册主机
          </span>
        </button>
      </div>
    </div>
  )
}
