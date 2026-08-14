import type { ReactNode } from 'react'

export default function PageHeader({ title, children, meta }: { title: string; children?: ReactNode; meta?: ReactNode }) {
  return (
    <header className="mb-6">
      <h1 className="text-[26px] font-semibold leading-tight tracking-[-0.02em] text-text">{title}</h1>
      {children && <p className="mt-2 max-w-3xl text-sm leading-6 text-text-secondary">{children}</p>}
      {meta && <div className="mt-2 text-sm text-text-muted">{meta}</div>}
    </header>
  )
}
