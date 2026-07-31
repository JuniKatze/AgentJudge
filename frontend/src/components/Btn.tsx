import type { ReactNode } from 'react'
import Icon from './Icon'
import type { IconName } from './Icon'

interface BtnProps { children: ReactNode; onClick?: () => void; variant?: 'outline' | 'solid' | 'ghost'; disabled?: boolean; className?: string; icon?: IconName; size?: 'sm' | 'md' }

export default function Btn({ children, onClick, variant = 'outline', disabled, className = '', icon, size = 'md' }: BtnProps) {
  const sz = size === 'sm' ? 'min-h-[32px] px-3 py-1.5 text-xs' : 'min-h-[38px] px-4 py-2 text-[13px]'
  const base = `inline-flex items-center justify-center gap-2 ${sz} font-medium rounded-md transition-colors duration-150 disabled:opacity-40 disabled:cursor-not-allowed`
  const v = variant === 'solid'
    ? 'border border-accent bg-accent text-white hover:bg-accent-hover'
    : variant === 'ghost'
      ? 'text-text-secondary hover:text-accent hover:bg-accent-soft'
      : 'border border-border bg-card text-text-secondary hover:border-accent hover:text-accent hover:bg-accent-soft'
  return <button type="button" onClick={onClick} disabled={disabled} className={`${base} ${v} ${className}`}>{icon && <Icon name={icon} size={size === 'sm' ? 14 : 16} />}{children}</button>
}
