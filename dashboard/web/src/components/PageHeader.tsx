import type { ReactNode } from 'react'

// PageHeader：Apple 风页面抬头 —— Action Blue 眉条 + 安静英文眉标 + 大标题 + 副述(无编号标尺)
export function PageHeader({
  code,
  title,
  ref: _ref,
  ruler: _ruler = true,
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
        <span aria-hidden className="h-[14px] w-[3px] rounded-full bg-accent" />
        <span className="text-[11px] font-semibold uppercase tracking-eyebrow text-low">{code}</span>
      </div>
      <h2 className="text-[clamp(34px,4.4vw,56px)] font-bold leading-[1.05] tracking-[-0.02em] text-ink">{title}</h2>
      {children && <p className="mt-3.5 max-w-2xl text-[15px] leading-7 text-mid">{children}</p>}
    </div>
  )
}
