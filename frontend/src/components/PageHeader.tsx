import type { ReactNode } from 'react'

export default function PageHeader({
  code,
  title,
  children,
}: {
  code: string
  title: string
  ref?: string
  ruler?: boolean
  children?: ReactNode
}) {
  return (
    <div className="mb-8 pt-2">
      <div className="mb-2.5 flex items-center gap-2.5">
        <span aria-hidden className="h-[14px] w-[3px] rounded-full bg-primary" />
        <span className="text-[11px] font-semibold uppercase tracking-wider text-text-secondary">{code}</span>
      </div>
      <h2 className="text-[clamp(34px,4.4vw,56px)] font-bold leading-[1.05] tracking-[-0.02em] text-text">{title}</h2>
      {children && <p className="mt-3.5 max-w-2xl text-[15px] leading-7 text-text-secondary">{children}</p>}
    </div>
  )
}
