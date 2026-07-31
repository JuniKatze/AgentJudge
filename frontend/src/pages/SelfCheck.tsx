import { useEffect, useState } from 'react'
import PageHeader from '../components/PageHeader'
import Btn from '../components/Btn'
import Icon from '../components/Icon'
import { runSelfCheck } from '../lib/api'
import type { SelfCheckResult } from '../lib/types'
import { toast } from '../lib/toast-store'

const STATUS_META: Record<string, { label: string; className: string; icon: 'check' | 'warning' | 'close' }> = {
  ok: { label: '正常', className: 'bg-success-light text-signal-green', icon: 'check' },
  warn: { label: '注意', className: 'bg-warning-light text-signal-amber', icon: 'warning' },
  fail: { label: '异常', className: 'bg-danger-light text-signal-red', icon: 'close' },
}

export default function SelfCheck() {
  const [result, setResult] = useState<SelfCheckResult | null>(null)
  const [running, setRunning] = useState(false)

  const run = async () => {
    setRunning(true)
    try {
      setResult(await runSelfCheck())
    } catch (error) {
      toast(error instanceof Error ? error.message : '自检失败', 'error')
    } finally {
      setRunning(false)
    }
  }

  useEffect(() => {
    void run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div className="p-5 md:p-7" data-testid="page-self-check">
      <PageHeader title="系统自检" meta={result ? `最近检查：${result.checked_at.replace('T', ' ').slice(0, 19)}` : undefined}>
        集中检查 PostgreSQL、时间偏移、Watcher、Pointer、协议版本、审批积压、未确认裁决与审计完整性。
      </PageHeader>

      <div className="mb-5 flex items-center gap-3">
        <Btn variant="solid" icon="refresh" onClick={() => void run()} disabled={running}>
          {running ? '检查中…' : '重新自检'}
        </Btn>
        {result && (
          <div className="flex items-center gap-2 text-xs">
            {(['ok', 'warn', 'fail'] as const).map((status) => (
              <span key={status} className={`rounded px-2 py-1 font-semibold ${STATUS_META[status].className}`}>
                {STATUS_META[status].label} {result.summary[status]}
              </span>
            ))}
          </div>
        )}
      </div>

      {!result && (
        <div className="flex min-h-[200px] items-center justify-center rounded-lg border border-dashed border-border text-sm text-text-muted">
          正在运行自检…
        </div>
      )}
      {result && (
        <div className="grid gap-3 sm:grid-cols-2">
          {result.checks.map((check) => {
            const meta = STATUS_META[check.status]
            return (
              <div key={check.key} className="rounded-lg border border-border bg-card p-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Icon name={meta.icon} size={15} className={meta.className} />
                    <span className="text-xs font-semibold text-text">{check.name}</span>
                  </div>
                  <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${meta.className}`}>{meta.label}</span>
                </div>
                <p className="mt-2 break-all text-xs leading-5 text-text-secondary">{check.detail}</p>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
