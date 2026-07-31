import type { ReactNode } from 'react'

export default function PageHeader({ title, children, meta }: { title: string; children?: ReactNode; meta?: ReactNode }) {
  return (
    <header className="mb-5">
      <h1 className="text-[22px] font-semibold leading-tight tracking-[-0.02em] text-text">{title}</h1>
      {children && <p className="mt-1.5 max-w-3xl text-xs leading-5 text-text-secondary">{children}</p>}
      {meta && <div className="mt-1.5 text-[11px] text-text-muted">{meta}</div>}
    </header>
  )
}
