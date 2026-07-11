import type { ReactNode } from 'react'

type PillVariant = 'neutral' | 'blue' | 'green' | 'amber' | 'red'

const pillVariantCls: Record<PillVariant, string> = {
  neutral: 'bg-bg text-text-secondary border-border',
  blue: 'bg-primary/10 text-primary border-primary/20',
  green: 'bg-success/10 text-success border-success/20',
  amber: 'bg-warning/10 text-warning border-warning/20',
  red: 'bg-danger/10 text-danger border-danger/20',
}

export default function Pill({
  children,
  variant = 'neutral',
  className = '',
  title,
}: {
  children: ReactNode
  variant?: PillVariant
  className?: string
  title?: string
}) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${pillVariantCls[variant]} ${className}`}
    >
      {children}
    </span>
  )
}
