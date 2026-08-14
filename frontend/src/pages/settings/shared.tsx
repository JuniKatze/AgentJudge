import { useState, type ReactNode } from 'react'
import Icon from '../../components/Icon'
import type { DiagnosticsEntry as WatcherDiagnosticsEntry } from '../../lib/api-generated'

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="text-sm text-text-secondary">
      <span className="mb-2 block font-medium text-text">{label}</span>
      {children}
    </label>
  )
}

export function PasswordField({ label, value, onChange, autoComplete }: { label: string; value: string; onChange: (value: string) => void; autoComplete: string }) {
  const [visible, setVisible] = useState(false)
  return (
    <label className="text-sm text-text-secondary">
      <span className="mb-2 block font-medium text-text">{label}</span>
      <div className="relative">
        <input type={visible ? 'text' : 'password'} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} className="field pr-10" />
        <button type="button" onClick={() => setVisible((current) => !current)} className="absolute right-1 top-1 flex h-9 w-9 items-center justify-center rounded text-text-muted hover:bg-bg-subtle hover:text-primary" aria-label={visible ? '隐藏密码' : '显示密码'}><Icon name={visible ? 'eye-off' : 'eye'} size={15} /></button>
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

const DIAGNOSIS_LABEL: Record<string, string> = {
  healthy: '正常',
  fallback_recovered: '备用模型恢复',
  queue_contention: '并发排队',
  provider_timeout: '供应商 SDK 超时',
  provider_network: '供应商网络错误',
  provider_http: '供应商限流/HTTP 错误',
  response_parse: '终判解析失败',
  disabled: 'Watcher 未启用',
}

const ATTEMPT_STATUS: Record<string, string> = {
  ok: '成功',
  timeout: '超时',
  llm_error: '调用错误',
  error: '错误',
  parse_failure: '解析失败',
}

function DegradationBadge({ degradation }: { degradation: string }) {
  const meta = DEGRADATION_META[degradation] || { label: degradation, className: 'bg-surface-2 text-text-muted' }
  return <span className={`rounded px-1.5 py-0.5 text-[14px] font-semibold ${meta.className}`}>{meta.label}</span>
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
              <span className="text-[14px] text-text-muted">{entry.decision} · {entry.tool_name}</span>
            </div>
            <span className="text-[14px] text-text-muted">{entry.ts.replace('T', ' ').slice(0, 19)}</span>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-0.5 text-[14px] text-text-secondary">
            <span>实际耗时 {entry.latency_ms != null ? `${entry.latency_ms}ms` : '—'}</span>
            <span>排队 {entry.queue_ms ?? 0}ms</span>
            {entry.attempted_models.length > 1 && <span>尝试：{entry.attempted_models.join(' → ')}</span>}
          </div>
          {entry.diagnosis && (
            <div className={`mt-2 rounded border px-2.5 py-2 text-[14px] leading-5 ${entry.diagnosis.category === 'healthy' || entry.diagnosis.category === 'fallback_recovered' ? 'border-success/20 bg-success-light/40 text-signal-green' : 'border-danger/20 bg-danger-light/50 text-signal-red'}`}>
              <span className="font-semibold">归因：{DIAGNOSIS_LABEL[entry.diagnosis.category] || entry.diagnosis.category}</span>
              <span className="ml-2">{entry.diagnosis.summary}</span>
            </div>
          )}
          {!!entry.attempts?.length && (
            <details className="mt-2 rounded border border-border bg-bg-subtle px-2.5 py-2 text-[14px] text-text-secondary">
              <summary className="cursor-pointer font-semibold text-text-secondary">查看逐模型耗时（{entry.attempts.length} 次尝试）</summary>
              <div className="mt-2 space-y-1.5">
                {entry.attempts.map((attempt, index) => (
                  <div key={`${attempt.model}-${index}`} className="rounded border border-border bg-card px-2 py-1.5">
                    <div className="flex flex-wrap justify-between gap-2">
                      <span className="font-mono font-semibold">{attempt.model}</span>
                      <span>{ATTEMPT_STATUS[attempt.status] || attempt.status} · {attempt.latency_ms}ms</span>
                    </div>
                    <div className="mt-1 text-text-muted">
                      原因 {DIAGNOSIS_LABEL[attempt.cause] || attempt.cause} · LLM 往返 {attempt.llm_call_count} 次（成功 {attempt.successful_llm_calls}）· 调查轮次 {attempt.tool_rounds} · 本地工具 {attempt.tool_latency_ms}ms
                    </div>
                    {!!attempt.llm_calls.length && <div className="mt-1 font-mono text-text-muted">{attempt.llm_calls.map((call) => `#${call.iteration} ${call.phase} ${call.status} ${call.latency_ms}ms`).join(' · ')}</div>}
                  </div>
                ))}
              </div>
            </details>
          )}
          {entry.reason && <p className="mt-1 text-[14px] leading-5 text-text-secondary">{entry.reason}</p>}
          {entry.error && <p className="mt-1 break-all font-mono text-[14px] leading-4 text-signal-red">{entry.error}</p>}
          {entry.sent && (
            <div className="mt-1.5 border-t border-border pt-1.5 text-[14px] leading-4 text-text-muted">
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
