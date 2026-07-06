import { useState, useRef, useEffect } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { MStripe } from './bmw'
import { getHosts } from '../lib/api'
import type { Host, ConnState } from '../lib/types'

// ── Connection state metadata ──────────────────────────────────────────────
const CONN_META: Record<ConnState, { label: string; dotCls: string; labelCls: string }> = {
  connected: {
    label: '已连接',
    dotCls: 'bg-mblue animate-dot-pulse',
    labelCls: 'text-mblue',
  },
  connecting: {
    label: '连接中',
    dotCls: 'bg-mblue animate-dot-pulse opacity-70',
    labelCls: 'text-mblue opacity-70',
  },
  unconnected: {
    label: '未连接',
    dotCls: 'bg-low',
    labelCls: 'text-low',
  },
  failed: {
    label: '连接失败',
    dotCls: 'bg-low',
    labelCls: 'text-sred',
  },
}

// ── Tab definition ─────────────────────────────────────────────────────────
// Using relative paths so they resolve under /host/:id/*
const WORKSPACE_TABS = [
  { to: '.', label: '技能体检', end: true },
  { to: 'monitor', label: '运行防护' },
  { to: 'review', label: '审计追溯' },
  { to: 'govern', label: '安全策略' },
]

// ── Tab NavLink class helper ───────────────────────────────────────────────
function tabCls({ isActive }: { isActive: boolean }) {
  return `relative py-2 text-[13px] font-medium tracking-wide transition-colors ${
    isActive ? 'text-ink' : 'text-mid hover:text-ink'
  }`
}

// ── Host switcher dropdown ─────────────────────────────────────────────────
interface SwitcherProps {
  currentId: string
  hosts: Host[]
  onSelect: (id: string) => void
}

function HostSwitcher({ currentId, hosts, onSelect }: SwitcherProps) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const others = hosts.filter((h) => h.id !== currentId)

  // Close on outside click
  useEffect(() => {
    if (!open) return
    function handleClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [open])

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => { if (e.key === 'Escape') setOpen(false) }}
        className="flex items-center gap-1.5 border border-line bg-surf2 px-3 py-1.5 text-[11px] font-semibold uppercase tracking-label text-mid transition-colors hover:border-ink hover:text-ink"
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <span>切换主机</span>
        {/* Chevron */}
        <svg
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          className={`transition-transform ${open ? 'rotate-180' : ''}`}
          aria-hidden
        >
          <path d="M2 3.5l3 3 3-3" />
        </svg>
      </button>

      {open && (
        <div
          className="absolute left-0 top-full z-50 mt-1 min-w-[160px] border border-line bg-surf2 overscroll-contain"
          role="menu"
          aria-label="选择主机"
        >
          {others.length === 0 ? (
            <div className="px-3 py-2.5 text-[11px] text-low">无其他主机</div>
          ) : (
            others.map((h) => (
              <button
                key={h.id}
                type="button"
                role="menuitem"
                onClick={() => { onSelect(h.id); setOpen(false) }}
                className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-[12px] text-mid transition-colors hover:bg-surf3 hover:text-ink"
              >
                {h.name}
              </button>
            ))
          )}
        </div>
      )}
    </div>
  )
}

// ── WorkspaceHeader ────────────────────────────────────────────────────────
export interface WorkspaceHeaderProps {
  host: Host | undefined
  conn: ConnState
}

export function WorkspaceHeader({ host, conn }: WorkspaceHeaderProps) {
  const navigate = useNavigate()
  const { data: hosts = [] } = useQuery({ queryKey: ['hosts'], queryFn: getHosts })
  const meta = CONN_META[conn]

  return (
    <header className="shrink-0 border-b border-line bg-canvas">
      {/* ── Row 1: nav + host identity + switcher + disconnect ── */}
      <div className="flex h-14 items-center justify-between gap-4 px-8">
        {/* LEFT — back navigation */}
        <a
          href="/"
          onClick={(e) => { e.preventDefault(); navigate('/') }}
          className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-label text-mid transition-colors hover:text-ink"
          aria-label="返回总览"
        >
          {/* Left chevron */}
          <svg
            width="12"
            height="12"
            viewBox="0 0 12 12"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            aria-hidden
          >
            <path d="M8 2L4 6l4 4" />
          </svg>
          <span>返回总览</span>
        </a>

        {/* CENTER — host name + conn state + switcher */}
        <div className="flex items-center gap-5">
          {/* Host name + connection indicator */}
          <div className="flex items-center gap-3">
            <span className="text-[15px] font-bold tracking-tight text-ink">
              {host?.name ?? '—'}
            </span>
            {/* Connection dot + label */}
            <span className="flex items-center gap-1.5">
              <span
                className={`h-2 w-2 rounded-full ${meta.dotCls}`}
                aria-hidden
              />
              {/* Failed state gets a visible sred indicator alongside grey dot */}
              {conn === 'failed' && (
                <span
                  className="h-1.5 w-1.5 rounded-full bg-sred"
                  data-red-dot
                  aria-hidden
                />
              )}
              <span
                className={`text-[11px] font-semibold uppercase tracking-eyebrow ${meta.labelCls}`}
                aria-live="polite"
                aria-atomic="true"
              >
                {meta.label}
              </span>
            </span>
          </div>

          {/* Host switcher */}
          <HostSwitcher
            currentId={host?.id ?? ''}
            hosts={hosts}
            onSelect={(id) => navigate(`/host/${id}`)}
          />
        </div>

        {/* RIGHT — disconnect */}
        <button
          type="button"
          onClick={() => navigate('/')}
          className="border border-line px-4 py-1.5 text-[11px] font-bold uppercase tracking-label text-mid transition-colors hover:border-sred hover:text-sred"
        >
          断开
        </button>
      </div>

      {/* ── M-tricolor hairline (full-width) ── */}
      <MStripe className="h-[2px] w-full" />

      {/* ── Row 2: 5 workspace tabs ── */}
      <nav
        className="flex items-center gap-7 px-8"
        aria-label="工作区导航"
      >
        {WORKSPACE_TABS.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            end={t.end}
            className={tabCls}
            relative="path"
          >
            {({ isActive }) => (
              <>
                {t.label}
                {isActive && (
                  <MStripe className="absolute -bottom-[1px] left-0 h-[2px] w-full" />
                )}
              </>
            )}
          </NavLink>
        ))}
      </nav>
    </header>
  )
}
