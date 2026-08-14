export function Metric({ label, value, tone = 'default' }: { label: string; value: number; tone?: 'default' | 'primary' | 'warning' | 'success' | 'danger' }) {
  const color = { default: 'text-text', primary: 'text-primary', warning: 'text-warning', success: 'text-success', danger: 'text-danger' }[tone]
  return <div className="bg-card px-5 py-5 last:col-span-2 sm:last:col-span-1" data-testid={`metric-${label}`}><div className={`font-mono text-3xl font-semibold leading-none tabular-nums ${color}`}>{value}</div><div className="mt-2 text-sm text-text-muted">{label}</div></div>
}
