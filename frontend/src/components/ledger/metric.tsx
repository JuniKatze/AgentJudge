export function Metric({ label, value, tone = 'default' }: { label: string; value: number; tone?: 'default' | 'primary' | 'warning' | 'success' | 'danger' }) {
  const color = { default: 'text-text', primary: 'text-primary', warning: 'text-warning', success: 'text-success', danger: 'text-danger' }[tone]
  return <div className="bg-card px-4 py-4 last:col-span-2 sm:last:col-span-1" data-testid={`metric-${label}`}><div className={`font-mono text-2xl font-semibold leading-none tabular-nums ${color}`}>{value}</div><div className="mt-2 text-[13px] text-text-muted">{label}</div></div>
}
