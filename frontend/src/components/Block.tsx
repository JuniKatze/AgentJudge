import type { ReactNode } from 'react'

export function Block({
  label,
  children,
  borderCls = '',
}: {
  label: string
  children: ReactNode
  borderCls?: string
}) {
  return (
    <div className="mb-3.5 last:mb-0">
      <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-widest text-text-secondary">
        {label}
      </div>
      <div
        className={`max-h-80 overflow-y-auto whitespace-pre-wrap break-words border border-border bg-bg px-3.5 py-2.5 font-mono text-xs leading-relaxed text-text-secondary ${borderCls}`}
      >
        {children}
      </div>
    </div>
  )
}
