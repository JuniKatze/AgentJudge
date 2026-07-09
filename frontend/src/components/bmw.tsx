import type { ReactNode } from 'react'

// MStripe：单条 Action Blue 装饰线，替代原三色条（彩虹已移除）
export function MStripe({ className = 'h-[2px] w-8', vertical: _vertical = false }: { className?: string; vertical?: boolean }) {
  return <span aria-hidden className={`block bg-accent ${className}`} />
}

// Eyebrow：小眉标签，可选前置装饰线
export function Eyebrow({ children, mark = false, tone = 'low' }: { children: ReactNode; mark?: boolean; tone?: 'low' | 'mid' | 'ink' }) {
  const c = tone === 'ink' ? 'text-ink' : tone === 'mid' ? 'text-mid' : 'text-low'
  return (
    <div className="flex items-center gap-2.5">
      {mark && <MStripe className="h-[2px] w-11" />}
      <span className={`text-[11px] font-semibold uppercase tracking-eyebrow ${c}`}>{children}</span>
    </div>
  )
}

// SectionTag：编号小标签（No.0X）
export function SectionTag({ n }: { n: number }) {
  return (
    <span className="rounded-pill border border-line bg-surf3 px-2 py-[3px] font-mono text-[10px] font-semibold uppercase tracking-label text-mid">
      No.{String(n).padStart(2, '0')}
    </span>
  )
}

// StatusPlate：状态徽章 — 圆点 + 标签
export function StatusPlate({ label, dot = 'sgreen' }: { label: string; dot?: 'sgreen' | 'samber' | 'sred' | 'low' }) {
  const dotCls = dot === 'sgreen' ? 'bg-sgreen' : dot === 'samber' ? 'bg-samber' : dot === 'sred' ? 'bg-sred' : 'bg-low'
  return (
    <span className="inline-flex items-center gap-2 border border-line bg-surf2 px-2.5 py-1 rounded-pill">
      <span className={`h-2 w-2 rounded-full ${dotCls} ${dot === 'sgreen' ? 'animate-dot-pulse' : ''}`} />
      <span className="text-[10px] font-semibold uppercase tracking-eyebrow text-mid">{label}</span>
    </span>
  )
}

// SectionHead：章节头部 — Apple 风,中文为主标题 + 安静英文眉标 + Action Blue 竖条(无编号)
export function SectionHead({ en, cn, meta }: { n?: number; en: string; cn?: string; meta?: ReactNode }) {
  return (
    <div className="mb-5 flex items-end justify-between gap-4">
      <div className="flex items-center gap-3">
        <span aria-hidden className="h-5 w-[3px] rounded-full bg-accent" />
        <div>
          {cn && <div className="text-[17px] font-bold tracking-[-0.01em] text-ink">{cn}</div>}
          <div className="mt-0.5 text-[11px] font-semibold uppercase tracking-eyebrow text-low">{en}</div>
        </div>
      </div>
      {meta && <div className="text-[11px] font-medium text-mid">{meta}</div>}
    </div>
  )
}

// Panel：卡片容器 — 白底、圆角、阴影；accent='tricolor'/'blue' 均渲染 2px Action Blue 侧条
export function Panel({ n, en, cn, meta, accent, children, className = '' }: {
  n?: number; en?: string; cn?: string; meta?: ReactNode
  accent?: 'tricolor' | 'blue' | 'none'; children: ReactNode; className?: string
}) {
  const hasAccent = accent && accent !== 'none'
  return (
    <div className={`raised relative p-6 ${hasAccent ? 'pl-7' : ''} ${className}`}>
      {/* tricolor 模式改为单条 Action Blue，保持调用兼容 */}
      {(accent === 'tricolor' || accent === 'blue') && (
        <span className="absolute inset-y-0 left-0 w-[3px] rounded-l-lg bg-accent" />
      )}
      {en && <SectionHead n={n ?? 1} en={en} cn={cn} meta={meta} />}
      {children}
    </div>
  )
}

// SpecBand：KPI 数据带 — Apple 风独立柔影卡片(无编号、无 Excel 分隔线)
export function SpecBand({ cells }: { cells: { v: ReactNode; sub?: string; en: string; cn?: string; dot?: 'green' | 'red'; red?: boolean }[] }) {
  return (
    <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(${cells.length}, minmax(0,1fr))` }}>
      {cells.map((c, i) => (
        <div key={i} className="rounded-lg border border-line bg-white px-5 py-4 shadow-card">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[34px] font-bold leading-none text-ink tnum">{c.v}</span>
            {c.sub && <span className="text-[16px] text-low tnum">{c.sub}</span>}
            {c.dot && <span className={`ml-auto h-2 w-2 self-center rounded-full ${c.dot === 'green' ? 'bg-sgreen' : 'bg-sred'}`} />}
          </div>
          <div className={`mt-2.5 text-[11px] font-semibold uppercase tracking-label ${c.red ? 'text-sred' : 'text-mid'}`}>{c.en}</div>
          {c.cn && <div className="mt-0.5 text-[11px] text-low">{c.cn}</div>}
        </div>
      ))}
    </div>
  )
}

// Switch：标记式开关 — 圆角轨道，激活时 Action Blue
export function Switch({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) {
  return (
    <button
      type="button" role="switch" aria-checked={on} aria-label={label} onClick={onClick}
      className={`relative inline-flex h-6 w-16 items-center rounded-pill border transition-colors ${on ? 'border-accent bg-accent/10' : 'border-line bg-surf2'}`}
    >
      <span className={`absolute text-[9px] font-bold uppercase tracking-eyebrow ${on ? 'left-2 text-accent' : 'right-2 text-mid'}`}>
        {on ? 'On' : 'Off'}
      </span>
      <span className={`absolute top-1/2 h-4 w-4 -translate-y-1/2 rounded-full transition-[left] ${on ? 'left-[44px] bg-accent' : 'left-[3px] bg-mid'}`} />
    </button>
  )
}

// Segmented：分段控件 — 激活项用 Action Blue 顶边线
export function Segmented<T extends string>({ value, options, onChange }: {
  value: T; options: { v: T; label: string }[]; onChange: (v: T) => void
}) {
  return (
    <div className="flex gap-1.5">
      {options.map((o) => {
        const active = o.v === value
        return (
          <button
            key={o.v} type="button" onClick={() => onChange(o.v)}
            className={`relative flex-1 rounded-md border px-3 py-2.5 text-[11px] font-semibold uppercase tracking-label transition-colors ${
              active ? 'border-accent/30 bg-accent/8 text-accent' : 'border-line bg-surf1 text-mid hover:text-ink'
            }`}
          >
            {active && <span className="absolute left-0 top-0 h-[2px] w-full rounded-t-md bg-accent" />}
            {o.label}
          </button>
        )
      })}
    </div>
  )
}

// Btn：按钮 — primary（Action Blue 胶囊）/ outline（描边胶囊）
export function Btn({ children, onClick, variant = 'outline', disabled, tick: _tick = false, className = '' }: {
  children: ReactNode; onClick?: () => void; variant?: 'outline' | 'solid'; disabled?: boolean; tick?: boolean; className?: string
}) {
  const base = 'min-h-[44px] px-5 py-2.5 text-[11px] font-bold uppercase tracking-label rounded-pill transition-all disabled:opacity-40 active:scale-[0.97]'
  const v = variant === 'solid'
    ? 'bg-accent text-white hover:bg-accent-focus'
    : 'border border-line bg-transparent text-mid hover:border-accent hover:text-accent'
  return (
    <button type="button" onClick={onClick} disabled={disabled} className={`${base} ${v} ${className}`}>
      {children}
    </button>
  )
}

// Field：带标签的控件容器
export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div>
      <label className="mb-2 block text-[10px] font-semibold uppercase tracking-label text-mid">{label}</label>
      {children}
      {hint && <p className="mt-2 text-[11px] leading-5 text-low">{hint}</p>}
    </div>
  )
}

// 共享输入框/下拉框样式（圆角、浅色背景、Action Blue 焦点边）
export const inputCls =
  'w-full rounded-md border border-line bg-surf2 px-3 py-2.5 text-[13px] text-ink outline-none placeholder:text-low focus:border-accent transition-colors'
export const selectCls =
  inputCls + ' appearance-none bg-[length:14px] bg-[right_12px_center] bg-no-repeat ' +
  "bg-[url('data:image/svg+xml;utf8,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%2214%22 height=%2214%22 fill=%22none%22 stroke=%22%236e6e73%22 stroke-width=%221.6%22><path d=%22M4 6l4 4 4-4%22/></svg>')] pr-9"

// Pill：状态小标签 — 用于裁决芯片、严重度、类别等
type PillVariant = 'neutral' | 'blue' | 'green' | 'amber' | 'red'
const pillVariantCls: Record<PillVariant, string> = {
  neutral: 'bg-surf3 text-mid border-line',
  blue:    'bg-accent/10 text-accent border-accent/20',
  green:   'bg-sgreen/10 text-sgreen border-sgreen/20',
  amber:   'bg-samber/10 text-samber border-samber/20',
  red:     'bg-sred/10 text-sred border-sred/20',
}
export function Pill({ children, variant = 'neutral', className = '', title }: {
  children: ReactNode; variant?: PillVariant; className?: string; title?: string
}) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 rounded-pill border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-eyebrow ${pillVariantCls[variant]} ${className}`}>
      {children}
    </span>
  )
}

// Card：Apple 风格白色卡片 — 1px 发丝边、圆角、柔和阴影;可选 onClick 变可点击
export function Card({ children, elevated = false, className = '', onClick }: {
  children: ReactNode; elevated?: boolean; className?: string; onClick?: () => void
}) {
  const base = 'bg-white border border-line rounded-lg overflow-hidden'
  const shadow = elevated ? 'shadow-hover transition-shadow hover:shadow-hover' : 'shadow-card'
  if (onClick) {
    return (
      <button type="button" onClick={onClick} className={`${base} ${shadow} w-full cursor-pointer text-left transition-transform active:scale-[0.99] ${className}`}>
        {children}
      </button>
    )
  }
  return <div className={`${base} ${shadow} ${className}`}>{children}</div>
}
