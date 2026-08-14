import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import Btn from '../components/Btn'
import Icon from '../components/Icon'
import { getWatcherDiagnostics, runSelfCheck } from '../lib/api'
import { useDash } from '../lib/dash-context'
import type { SelfCheckView as SelfCheckResult } from '../lib/api-generated'
import { toast } from '../lib/toast-store'
import { DiagnosticsList } from './settings/shared'

const STATUS_META: Record<string, { label: string; className: string; icon: 'check' | 'warning' | 'close' }> = {
  ok: { label: '正常', className: 'bg-success-light text-signal-green', icon: 'check' },
  warn: { label: '注意', className: 'bg-warning-light text-signal-amber', icon: 'warning' },
  fail: { label: '异常', className: 'bg-danger-light text-signal-red', icon: 'close' },
}

const TIMEOUT_CAUSE_LABEL: Record<string, string> = {
  provider_timeout: '供应商 SDK 超时',
  provider_network: '供应商网络错误',
  provider_http: '供应商限流/HTTP 错误',
  queue_contention: '并发排队',
  unclassified: '历史记录未分类',
}

export default function SelfCheck() {
  const { connected, protocolError } = useDash()
  const [result, setResult] = useState<SelfCheckResult | null>(null)
  const [running, setRunning] = useState(false)
  const [checkError, setCheckError] = useState('')
  const { data: diagnostics, isError: diagnosticsError, refetch: refetchDiagnostics } = useQuery({
    queryKey: ['watcher-diagnostics'],
    queryFn: () => getWatcherDiagnostics(100),
    refetchInterval: 15_000,
  })
  const timeoutEntries = diagnostics?.entries.filter((entry) => entry.outcome === 'timeout') || []
  const timeoutCategories = timeoutEntries.reduce<Record<string, number>>((counts, entry) => {
    const category = entry.diagnosis?.category || 'unclassified'
    counts[category] = (counts[category] || 0) + 1
    return counts
  }, {})

  const run = async () => {
    setRunning(true)
    setCheckError('')
    try {
      setResult(await runSelfCheck())
    } catch (error) {
      const message = error instanceof Error ? error.message : '自检失败'
      setCheckError(message)
      toast(message, 'error')
    } finally {
      setRunning(false)
    }
  }

  useEffect(() => {
    void run()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div className="p-6 md:p-8" data-testid="page-self-check">
      <PageHeader title="运行状态" meta={result ? `最近检查：${result.checked_at.replace('T', ' ').slice(0, 19)}` : undefined}>
        查看实时监管通道、Watcher 诊断和关键依赖自检；异常项会说明原因，不用反复打开独立校验页。
      </PageHeader>

      <div className="mb-5 grid overflow-hidden rounded-lg border border-border sm:grid-cols-4">
        <StatusMetric label="实时监管通道" value={protocolError ? '协议异常' : connected ? '已连接' : '重连中'} ok={connected && !protocolError} />
        <StatusMetric label="Watcher 诊断接口" value={diagnosticsError ? '读取失败' : '正常'} ok={!diagnosticsError} />
        <StatusMetric label="最近 Watcher 调用" value={`${diagnostics?.count || 0} 条`} ok={!diagnosticsError} />
        <StatusMetric label="供应商 SDK 超时" value={`${timeoutEntries.length} 条`} ok={!diagnosticsError && timeoutEntries.length === 0} />
      </div>

      <section className="mb-8">
        <div className="mb-3 flex items-end justify-between gap-3">
          <div><h2 className="text-sm font-semibold text-text">Watcher 调用诊断</h2><p className="mt-1 text-xs text-text-muted">展示模型选择、实际耗时、脱敏字段和降级原因；没有调用记录不代表异常。</p></div>
          <button type="button" onClick={() => void refetchDiagnostics()} className="rounded-md border border-border px-3 py-2 text-xs text-text-secondary hover:border-primary hover:text-primary">刷新诊断</button>
        </div>
        {!!timeoutEntries.length && (
          <div className="mb-3 rounded-md border border-danger/25 bg-danger-light/50 px-3 py-2 text-xs leading-5 text-danger">
            最近 {diagnostics?.count || 0} 次研判中有 {timeoutEntries.length} 次供应商明确超时；归因：{Object.entries(timeoutCategories).map(([category, count]) => `${TIMEOUT_CAUSE_LABEL[category] || category} ${count}`).join(' · ')}。这是 SDK 调用错误，不是 Watcher 思考总时限。
          </div>
        )}
        {diagnosticsError
          ? <div className="rounded-md border border-danger/30 bg-danger-light px-4 py-5 text-xs text-danger">诊断数据读取失败。请先检查登录权限和后端连接，再重新刷新。</div>
          : <DiagnosticsList entries={diagnostics?.entries || []} />}
      </section>

      <section>
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <div className="mr-auto"><h2 className="text-sm font-semibold text-text">系统自检</h2><p className="mt-1 text-xs text-text-muted">主动检查 PostgreSQL、时间偏移、Pointer、协议版本、复核积压与审计完整性。</p></div>
          <Btn variant="solid" icon="refresh" onClick={() => void run()} disabled={running}>
          {running ? '检查中…' : '重新自检'}
          </Btn>
          {result && <div className="flex items-center gap-2 text-xs">
            {(['ok', 'warn', 'fail'] as const).map((status) => (
              <span key={status} className={`rounded px-2 py-1 font-semibold ${STATUS_META[status].className}`}>
                {STATUS_META[status].label} {result.summary[status]}
              </span>
            ))}
          </div>}
        </div>

        {checkError && <div role="alert" className="mb-3 flex items-center justify-between gap-3 rounded-md border border-danger/30 bg-danger-light px-4 py-3 text-xs text-danger"><span>系统自检失败：{checkError}</span><button type="button" onClick={() => void run()} className="font-semibold text-primary hover:underline">重试</button></div>}
        {!result && !checkError && (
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
                  <span className={`rounded px-1.5 py-0.5 text-[14px] font-semibold ${meta.className}`}>{meta.label}</span>
                </div>
                <p className="mt-2 break-all text-xs leading-5 text-text-secondary">{check.detail}</p>
              </div>
            )
          })}
        </div>
        )}
      </section>
    </div>
  )
}

function StatusMetric({ label, value, ok }: { label: string; value: string; ok: boolean }) {
  return <div className="border-t border-border px-4 py-4 first:border-t-0 sm:border-l sm:border-t-0 sm:first:border-l-0"><div className="flex items-center gap-2"><span className={`h-2 w-2 rounded-full ${ok ? 'bg-success' : 'bg-danger'}`} /><span className={`text-sm font-semibold ${ok ? 'text-text' : 'text-danger'}`}>{value}</span></div><div className="mt-2 text-[14px] text-text-muted">{label}</div></div>
}
