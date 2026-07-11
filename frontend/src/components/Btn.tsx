import type { ReactNode } from 'react'

export default function Btn({
  children,
  onClick,
  variant = 'outline',
  disabled,
  className = '',
}: {
  children: ReactNode
  onClick?: () => void
  variant?: 'outline' | 'solid'
  disabled?: boolean
  className?: string
}) {
  const base =
    'min-h-[44px] px-5 py-2.5 text-[11px] font-bold uppercase tracking-label rounded-full transition-all disabled:opacity-40 active:scale-[0.97]'
  const v =
    variant === 'solid'
      ? 'bg-primary text-white hover:bg-primary-hover'
      : 'border border-border bg-transparent text-text-secondary hover:border-primary hover:text-primary'
  return (
    <button type="button" onClick={onClick} disabled={disabled} className={`${base} ${v} ${className}`}>
      {children}
    </button>
  )
}
