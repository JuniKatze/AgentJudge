import { useState, type ReactNode } from 'react'
import Icon from '../../components/Icon'
import type { DiagnosticsEntry as WatcherDiagnosticsEntry } from '../../lib/api-generated'

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="text-xs text-text-secondary">
      <span className="mb-2 block">{label}</span>
      {children}
    </label>
  )
}

export function PasswordField({ label, value, onChange, autoComplete }: { label: string; value: string; onChange: (value: string) => void; autoComplete: string }) {
  const [visible, setVisible] = useState(false)
  return (
    <label className="text-xs text-text-secondary">
      <span className="mb-2 block">{label}</span>
      <div className="relative">
        <input type={visible ? 'text' : 'password'} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} className="field pr-10" />
        <button type="button" onClick={() => setVisible((current) => !current)} className="absolute right-1 top-1 flex h-8 w-8 items-center justify-center rounded text-text-muted hover:bg-bg-subtle hover:text-primary" aria-label={visible ? '隐藏密码' : '显示密码'}><Icon name={visible ? 'eye-off' : 'eye'} size={14} /></button>
      </div>
    </label>
  )
}

const DEGRADATION_META: Record<string, { label: string; className: string }> = {
  none: { label: '正常', className: 'bg-success-light text-signal-green' },
  disabled: { label: '未启用', className: 'bg-surface-2 text-text-muted' },
  fallback_used: { label: '已降级', className: 'bg-warning-light text-signal-amber' },
  timeout: { label: '超时', className: 'bg-danger-light text-signal-red' },
  llm_error: { label: '调用错误', className: 'bg-danger-light text-signal-red' },
  parse_failure: { label: '解析失败', className: 'bg-danger-light text-signal-red' },
}

function DegradationBadge({ degradation }: { degradation: string }) {
  const meta = DEGRADATION_META[degradation] || { label: degradation, className: 'bg-surface-2 text-text-muted' }
  return <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${meta.className}`}>{meta.label}</span>
}

export function DiagnosticsList({ entries }: { entries: WatcherDiagnosticsEntry[] }) {
  if (!entries.length) {
    return <div className="rounded-md border border-dashed border-border px-4 py-6 text-center text-xs text-text-muted">暂无诊断记录——Watcher 发生研判后会出现在这里。</div>
  }
  return (
    <div className="space-y-2">
      {entries.map((entry) => (
        <div key={entry.id} className="rounded-md border border-border bg-card p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-semibold text-text">{entry.model || '未配置'}</span>
              <DegradationBadge degradation={entry.degradation} />
              <span className="text-[11px] text-text-muted">{entry.decision} · {entry.tool_name}</span>
            </div>
            <span className="text-[10px] text-text-muted">{entry.ts.replace('T', ' ').slice(0, 19)}</span>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-0.5 text-[11px] text-text-secondary">
            <span>预算 {entry.budget_ms}ms · 实际 {entry.latency_ms != null ? `${entry.latency_ms}ms` : '—'}</span>
            {entry.attempted_models.length > 1 && <span>尝试：{entry.attempted_models.join(' → ')}</span>}
          </div>
          {entry.reason && <p className="mt-1 text-[11px] leading-5 text-text-secondary">{entry.reason}</p>}
          {entry.error && <p className="mt-1 break-all font-mono text-[10px] leading-4 text-signal-red">{entry.error}</p>}
          {entry.sent && (
            <div className="mt-1.5 border-t border-border pt-1.5 text-[10px] leading-4 text-text-muted">
              <span>发送字段（已脱敏）：</span>
              {entry.sent.intent != null && <span>意图「{entry.sent.intent}」· </span>}
              <span>参数「{entry.sent.args || '（空）'}」· 轨迹 {entry.sent.recent_calls} 步</span>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
