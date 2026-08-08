import { useQuery } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import { getWatcherCalibration } from '../lib/api'
import type { WatcherCalibrationBucket } from '../lib/types'

function precisionOf(bucket: WatcherCalibrationBucket): number | null {
  const denom = bucket.allowConfirmed + bucket.allowRejected + bucket.allowFalsePositive
  if (!denom) return null
  return bucket.allowConfirmed / denom
}

export default function WatcherCalibration() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['watcher-calibration'],
    queryFn: getWatcherCalibration,
    refetchInterval: 15000,
  })

  if (isLoading) {
    return <div className="p-6 text-sm text-text-muted">正在加载校准数据…</div>
  }
  if (isError || !data) {
    return <div className="p-6 text-sm text-danger">校准数据加载失败</div>
  }

  const suggestion = data.suggestion
  return (
    <div className="p-5 md:p-7">
      <PageHeader title="Watcher 校准">
        基于审计复核结果统计置信度分桶，数据不足时给出采集建议而非猜测阈值。
      </PageHeader>

      <section className="mb-5 rounded-md border border-border bg-card p-4">
        <div className="text-xs font-semibold text-text">阈值建议</div>
        <p className="mt-1 text-[11px] leading-5 text-text-secondary">{suggestion.reason}</p>
        {suggestion.minAllowConfidence != null && (
          <div className="mt-2 flex flex-wrap gap-4 text-[11px] text-text-secondary">
            <span>建议 minAllowConfidence：<strong className="font-mono text-primary">{suggestion.minAllowConfidence.toFixed(1)}</strong></span>
            <span>已复核放行样本：<strong className="font-mono">{suggestion.samples}</strong></span>
            <span>precision：<strong className="font-mono">{((suggestion.precision || 0) * 100).toFixed(1)}%</strong></span>
          </div>
        )}
      </section>

      <section className="rounded-md border border-border bg-card">
        <div className="border-b border-border px-4 py-3 text-xs font-semibold text-text">
          置信度分桶（共 {data.total} 条 watcher 裁决）
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] border-collapse text-left text-[11px]">
            <thead className="bg-bg-subtle text-text-muted">
              <tr>
                <Th>置信度</Th>
                <Th>样本</Th>
                <Th>放行</Th>
                <Th>阻断</Th>
                <Th>已复核</Th>
                <Th>放行 precision</Th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(data.buckets).map(([key, bucket]) => {
                const precision = precisionOf(bucket)
                return (
                  <tr key={key} className="border-t border-border bg-card hover:bg-bg-subtle">
                    <Td mono>{key}</Td>
                    <Td>{bucket.count}</Td>
                    <Td>{bucket.allow}</Td>
                    <Td>{bucket.deny}</Td>
                    <Td>{bucket.reviewed}</Td>
                    <Td mono>{precision == null ? '—' : `${(precision * 100).toFixed(1)}%`}</Td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}

function Th({ children }: { children: React.ReactNode }) {
  return <th className="px-4 py-2 font-medium">{children}</th>
}

function Td({ children, mono = false }: { children: React.ReactNode; mono?: boolean }) {
  return <td className={`px-4 py-2 text-text-secondary ${mono ? 'font-mono' : ''}`}>{children}</td>
}
