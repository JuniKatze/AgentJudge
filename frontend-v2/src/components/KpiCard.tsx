interface KpiCardProps {
  label: string
  value: string | number
  sub?: string
  trend?: 'up' | 'down'
}

export default function KpiCard({ label, value, sub, trend }: KpiCardProps) {
  return (
    <div className="bg-card rounded-lg shadow-sm border border-border p-5">
      <div className="text-xs text-text-secondary mb-2">{label}</div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-semibold text-primary">{value}</span>
        {trend && (
          <span className={`text-xs ${trend === 'up' ? 'text-danger' : 'text-success'}`}>
            {trend === 'up' ? '↑' : '↓'}
          </span>
        )}
      </div>
      {sub && <div className="text-xs text-text-secondary mt-1">{sub}</div>}
    </div>
  )
}
