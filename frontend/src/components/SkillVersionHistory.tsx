import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getSkillScanDiff, getSkillVersions } from '../lib/api'
import type { SkillDiff, SkillDicvItem, SkillFinding, SkillScan } from '../lib/api-generated'
import QueryError from './QueryError'

const RISK_META: Record<string, { label: string; className: string }> = {
  low: { label: '低危', className: 'text-signal-green' },
  medium: { label: '中危', className: 'text-signal-amber' },
  high: { label: '高危', className: 'text-signal-red' },
  critical: { label: '严重', className: 'text-signal-red' },
}

const RISK_DIMENSION_LABELS: Record<string, string> = {
  dangerous: '危险行为',
  over_privilege: '权限范围',
  decl_mismatch: '声明偏差',
  injection: '文档注入',
  taint: '数据外流',
}

const CAN_FIELD_LABELS: Record<string, string> = {
  tools: '工具词',
  net: '网络目标',
  fs_read: '文件读取',
  fs_write: '文件写入',
}

const DEPLOYMENT_STATUS: Record<string, string> = {
  active: '部署中',
  removed: '已移除',
  none: '未部署',
}

const DIFF_TONE = {
  added: { label: '新增', badge: 'bg-success-light text-signal-green' },
  removed: { label: '消失', badge: 'bg-danger-light text-signal-red' },
  changed: { label: '变化', badge: 'bg-warning-light text-signal-amber' },
} as const

function ToneBadge({ tone }: { tone: keyof typeof DIFF_TONE }) {
  const meta = DIFF_TONE[tone]
  return <span className={`shrink-0 rounded px-1.5 py-0.5 text-[14px] font-medium ${meta.badge}`}>{meta.label}</span>
}

function RiskLabel({ risk }: { risk: string }) {
  const meta = RISK_META[risk] || { label: risk, className: 'text-text' }
  return <span className={`font-semibold ${meta.className}`}>{meta.label}</span>
}

function shortHash(hash: string) {
  return hash.length > 12 ? `${hash.slice(0, 12)}…` : hash
}

function findingTitle(finding: SkillFinding) {
  return `${finding.message || finding.rule_id}`
}

function FindingDiffRows({ diff }: { diff: SkillDiff['findings'] }) {
  const empty = !diff.added.length && !diff.removed.length && !diff.changed.length
  if (empty) {
    return <div className="text-xs text-text-muted">两个版本的静态扫描发现完全一致（{diff.unchanged_count} 条）。</div>
  }
  return (
    <div className="divide-y divide-border border-y border-border">
      {diff.added.map((finding, index) => (
        <div key={`a-${finding.rule_id}-${index}`} className="flex items-start gap-3 py-2.5 text-xs">
          <ToneBadge tone="added" />
          <div className="min-w-0">
            <span className="font-medium text-text">{findingTitle(finding)}</span>
            <span className="ml-2 font-mono text-[14px] text-text-muted">{finding.rule_id} · {finding.severity}</span>
            <div className="mt-0.5 text-[14px] text-text-muted">{finding.where}{finding.line ? `:${finding.line}` : ''}</div>
          </div>
        </div>
      ))}
      {diff.removed.map((finding, index) => (
        <div key={`r-${finding.rule_id}-${index}`} className="flex items-start gap-3 py-2.5 text-xs">
          <ToneBadge tone="removed" />
          <div className="min-w-0">
            <span className="font-medium text-text-secondary line-through">{findingTitle(finding)}</span>
            <span className="ml-2 font-mono text-[14px] text-text-muted">{finding.rule_id} · {finding.severity}</span>
            <div className="mt-0.5 text-[14px] text-text-muted">{finding.where}{finding.line ? `:${finding.line}` : ''}</div>
          </div>
        </div>
      ))}
      {diff.changed.map((change, index) => (
        <div key={`c-${index}`} className="flex items-start gap-3 py-2.5 text-xs">
          <ToneBadge tone="changed" />
          <div className="min-w-0">
            <span className="font-medium text-text">{findingTitle(change.after)}</span>
            <span className="ml-2 font-mono text-[14px] text-text-muted">{change.after.rule_id}</span>
            <div className="mt-0.5 text-[14px] text-text-muted">
              严重度 {change.before.severity} → {change.after.severity} · {change.after.where}{change.after.line ? `:${change.after.line}` : ''}
            </div>
          </div>
        </div>
      ))}
      {diff.unchanged_count > 0 && <div className="py-2 text-[14px] text-text-muted">另有 {diff.unchanged_count} 条发现保持一致。</div>}
    </div>
  )
}

function CanDiff({ can }: { can: SkillDiff['contracts']['can'] }) {
  const fields = Object.entries(CAN_FIELD_LABELS).map(([field, label]) => ({
    field, label, diff: can[field as 'tools' | 'fs_read' | 'fs_write' | 'net'],
  })).filter(({ diff }) => diff.added.length || diff.removed.length)
  if (!fields.length && !can.exec.changed) {
    return <div className="text-xs text-text-muted">允许使用的能力面（Can）没有变化。</div>
  }
  return (
    <div className="space-y-3">
      {fields.map(({ field, label, diff }) => (
        <div key={field}>
          <div className="mb-1.5 text-[14px] font-medium text-text-secondary">{label}</div>
          <div className="flex flex-wrap gap-1.5">
            {diff.added.map((value) => (
              <span key={`a-${value}`} className="max-w-full break-all rounded bg-success-light px-2 py-1 font-mono text-[14px] text-signal-green">+ {value}</span>
            ))}
            {diff.removed.map((value) => (
              <span key={`r-${value}`} className="max-w-full break-all rounded bg-danger-light px-2 py-1 font-mono text-[14px] text-signal-red line-through">- {value}</span>
            ))}
          </div>
        </div>
      ))}
      {can.exec.changed && (
        <div className="text-xs text-text-secondary">
          命令执行：<span className={can.exec.to ? 'font-semibold text-signal-red' : 'text-text-muted'}>{can.exec.to ? '新版本识别到 exec 允许面' : '新版本不再识别 exec 允许面'}</span>
        </div>
      )}
    </div>
  )
}

function MustDiff({ diff }: { diff: SkillDiff['contracts']['must'] }) {
  const empty = !diff.added.length && !diff.removed.length && !diff.changed.length
  if (empty) return <div className="text-xs text-text-muted">前置义务（Must）没有变化。</div>
  const label = (item: { trigger: string; before: string }) => `${item.trigger} 前需 ${item.before}`
  return (
    <div className="divide-y divide-border border-y border-border">
      {diff.added.map((item, index) => (
        <div key={`a-${index}`} className="flex items-center gap-3 py-2.5 text-xs"><ToneBadge tone="added" /><span className="font-mono text-text">{label(item)}</span></div>
      ))}
      {diff.removed.map((item, index) => (
        <div key={`r-${index}`} className="flex items-center gap-3 py-2.5 text-xs"><ToneBadge tone="removed" /><span className="font-mono text-text-secondary line-through">{label(item)}</span></div>
      ))}
      {diff.changed.map((change, index) => (
        <div key={`c-${index}`} className="flex items-center gap-3 py-2.5 text-xs">
          <ToneBadge tone="changed" />
          <span className="font-mono text-text">{label(change.after)}</span>
          <span className="text-[14px] text-text-muted">{change.before.verifiability || '未分级'} → {change.after.verifiability || '未分级'}</span>
        </div>
      ))}
    </div>
  )
}

function CannotDiff({ diff }: { diff: SkillDiff['contracts']['cannot'] }) {
  const empty = !diff.added.length && !diff.removed.length && !diff.changed.length
  if (empty) return <div className="text-xs text-text-muted">禁止事项（Cannot）没有变化。</div>
  const action = (item: { action: string }) => (item.action === 'block' ? '阻断' : '复核')
  return (
    <div className="divide-y divide-border border-y border-border">
      {diff.added.map((item, index) => (
        <div key={`a-${index}`} className="flex items-center gap-3 py-2.5 text-xs"><ToneBadge tone="added" /><span className="font-mono text-text">{item.rule}</span><span className="text-[14px] text-text-muted">{action(item)}</span></div>
      ))}
      {diff.removed.map((item, index) => (
        <div key={`r-${index}`} className="flex items-center gap-3 py-2.5 text-xs"><ToneBadge tone="removed" /><span className="font-mono text-text-secondary line-through">{item.rule}</span><span className="text-[14px] text-text-muted">{action(item)}</span></div>
      ))}
      {diff.changed.map((change, index) => (
        <div key={`c-${index}`} className="flex items-center gap-3 py-2.5 text-xs">
          <ToneBadge tone="changed" />
          <span className="font-mono text-text">{change.after.rule}</span>
          <span className="text-[14px] text-text-muted">{action(change.before)} → {action(change.after)}</span>
        </div>
      ))}
    </div>
  )
}

function dicvStatusLabel(status: string) {
  return { matched: '一致', 'under-declared': '实现超出声明', 'over-declared': '声明未被代码验证', unverified: '暂未验证' }[status] || status
}

function DicvDiff({ dicv }: { dicv: SkillDiff['dicv'] }) {
  const verdicts = [
    { label: '言行对账', change: dicv.decl_vs_impl },
    { label: '意图等级', change: dicv.intent_grade },
  ].filter((item) => item.change.changed)
  const items = dicv.items
  const empty = !verdicts.length && !dicv.injection_alert.changed
    && !items.added.length && !items.removed.length && !items.changed.length
  if (empty) return <div className="text-xs text-text-muted">声明与实现对照（DICV）结论一致。</div>
  const itemLabel = (item: SkillDicvItem) => `${item.capability}：${dicvStatusLabel(item.status || '')}`
  return (
    <div className="space-y-3">
      {verdicts.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {verdicts.map(({ label, change }) => (
            <span key={label} className="rounded bg-warning-light px-2 py-1 text-[14px] text-signal-amber">
              {label} {change.from} → {change.to}
            </span>
          ))}
          {dicv.injection_alert.changed && (
            <span className="rounded bg-danger-light px-2 py-1 text-[14px] text-signal-red">
              注入告警 {dicv.injection_alert.from ? '有' : '无'} → {dicv.injection_alert.to ? '有' : '无'}
            </span>
          )}
        </div>
      )}
      {(items.added.length > 0 || items.removed.length > 0 || items.changed.length > 0) && (
        <div className="divide-y divide-border border-y border-border">
          {items.added.map((item, index) => (
            <div key={`a-${index}`} className="flex items-center gap-3 py-2.5 text-xs"><ToneBadge tone="added" /><span className="font-mono text-text">{itemLabel(item)}</span></div>
          ))}
          {items.removed.map((item, index) => (
            <div key={`r-${index}`} className="flex items-center gap-3 py-2.5 text-xs"><ToneBadge tone="removed" /><span className="font-mono text-text-secondary line-through">{itemLabel(item)}</span></div>
          ))}
          {items.changed.map((change, index) => (
            <div key={`c-${index}`} className="flex items-center gap-3 py-2.5 text-xs">
              <ToneBadge tone="changed" />
              <span className="font-mono text-text">{change.after.capability}</span>
              <span className="text-[14px] text-text-muted">{dicvStatusLabel(change.before.status || '')} → {dicvStatusLabel(change.after.status || '')}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function DiffView({ diff }: { diff: SkillDiff }) {
  const directionMeta = {
    up: { label: '风险上升', className: 'bg-danger-light text-signal-red' },
    down: { label: '风险下降', className: 'bg-success-light text-signal-green' },
    same: { label: '等级不变', className: 'bg-bg-subtle text-text-muted' },
  }[diff.risk.direction] ?? { label: '等级不变', className: 'bg-bg-subtle text-text-muted' }
  const changedSubscores = Object.entries(diff.risk.subscores).filter(([, value]) => value.delta !== 0)
  return (
    <div className="mb-6 space-y-6 rounded-xl border border-border-accent bg-primary-pale/40 p-5" data-testid="skill-version-diff">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-xs text-text-secondary">
          对比基准 <span className="font-mono text-text">#{diff.base.scan_id}</span>
          <span className="mx-1.5 text-text-muted">→</span>
          对比目标 <span className="font-mono text-text">#{diff.target.scan_id}</span>
        </span>
        <span className={`rounded px-2 py-0.5 text-[14px] font-medium ${directionMeta.className}`}>{directionMeta.label}</span>
        <span className="text-xs"><RiskLabel risk={String(diff.risk.from)} /><span className="mx-1 text-text-muted">→</span><RiskLabel risk={String(diff.risk.to)} /></span>
      </div>

      {changedSubscores.length > 0 && (
        <div>
          <div className="mb-2 text-[14px] font-medium text-text-secondary">风险分项变化</div>
          <div className="flex flex-wrap gap-2">
            {changedSubscores.map(([key, value]) => (
              <span key={key} className="rounded bg-surface-1 px-2 py-1 font-mono text-[14px] text-text-secondary">
                {RISK_DIMENSION_LABELS[key] || key} {Math.round(value.from * 100)} → {Math.round(value.to * 100)}
                <span className={value.delta > 0 ? ' ml-1 text-signal-red' : ' ml-1 text-signal-green'}>
                  {value.delta > 0 ? '+' : ''}{Math.round(value.delta * 100)}
                </span>
              </span>
            ))}
          </div>
        </div>
      )}

      <div>
        <div className="mb-2 text-[14px] font-medium text-text-secondary">静态扫描发现</div>
        <FindingDiffRows diff={diff.findings} />
      </div>
      <div>
        <div className="mb-2 text-[14px] font-medium text-text-secondary">允许使用的能力面 · Can</div>
        <CanDiff can={diff.contracts.can} />
      </div>
      <div>
        <div className="mb-2 text-[14px] font-medium text-text-secondary">前置义务 · Must</div>
        <MustDiff diff={diff.contracts.must} />
      </div>
      <div>
        <div className="mb-2 text-[14px] font-medium text-text-secondary">禁止事项 · Cannot</div>
        <CannotDiff diff={diff.contracts.cannot} />
      </div>
      <div>
        <div className="mb-2 text-[14px] font-medium text-text-secondary">声明与实现对照 · DICV</div>
        <DicvDiff dicv={diff.dicv} />
      </div>
    </div>
  )
}

export default function SkillVersionHistory({ scan }: { scan: SkillScan }) {
  const { data: versions = [], isLoading, isError, refetch } = useQuery({
    queryKey: ['skill-versions', scan.name],
    queryFn: () => getSkillVersions(scan.name || ''),
  })
  const otherVersions = useMemo(() => versions.filter((v) => v.scan_id !== scan.scan_id), [versions, scan.scan_id])
  const [baseId, setBaseId] = useState('')
  const [targetId, setTargetId] = useState('')
  const effectiveBase = baseId || (otherVersions[0] ? String(otherVersions[0].scan_id) : '')
  const effectiveTarget = targetId || String(scan.scan_id)
  const canCompare = Boolean(effectiveBase) && effectiveBase !== effectiveTarget

  const { data: diff, isLoading: diffLoading, error: diffError, refetch: refetchDiff } = useQuery({
    queryKey: ['skill-scan-diff', effectiveBase, effectiveTarget],
    queryFn: () => getSkillScanDiff(effectiveBase, effectiveTarget),
    enabled: canCompare,
  })

  if (isLoading) return <div className="py-4 text-xs text-text-secondary">正在加载历史版本…</div>
  if (isError) return <QueryError message="Skill 历史版本加载失败，当前不能据此判断是否无历史。" retry={() => void refetch()} />
  if (!versions.length) return <div className="py-4 text-xs text-text-secondary">没有查询到该 Skill 的扫描版本。</div>

  const versionLabel = (scanId: number) => {
    const v = versions.find((item) => item.scan_id === scanId)
    return v ? `#${v.scan_id} · ${shortHash(v.hash || '')} · ${v.risk || 'low'}` : ''
  }

  return (
    <div data-testid="skill-version-history">
      {versions.length > 1 && (
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-[14px] text-text-secondary">
            基准
            <select
              value={effectiveBase}
              onChange={(event) => setBaseId(event.target.value)}
              className="rounded-lg border border-border bg-surface-1 px-2 py-1.5 font-mono text-[14px]"
            >
              {versions.filter((v) => String(v.scan_id) !== effectiveTarget).map((v) => (
                <option key={v.scan_id} value={String(v.scan_id)}>#{v.scan_id} · {shortHash(v.hash || '')} · {v.risk || 'low'}</option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-[14px] text-text-secondary">
            对比
            <select
              value={effectiveTarget}
              onChange={(event) => setTargetId(event.target.value)}
              className="rounded-lg border border-border bg-surface-1 px-2 py-1.5 font-mono text-[14px]"
            >
              {versions.filter((v) => String(v.scan_id) !== effectiveBase).map((v) => (
                <option key={v.scan_id} value={String(v.scan_id)}>#{v.scan_id} · {shortHash(v.hash || '')} · {v.risk || 'low'}</option>
              ))}
            </select>
          </label>
          {canCompare && diff && <span className="text-[14px] text-text-muted">{versionLabel(diff.base.scan_id ?? 0)} → {versionLabel(diff.target.scan_id ?? 0)}</span>}
        </div>
      )}

      {canCompare && diffLoading && <div className="mb-4 text-xs text-text-secondary">正在计算版本差异…</div>}
      {canCompare && (diffError || (!diffLoading && !diff)) && <QueryError message="版本差异加载失败。" retry={() => void refetchDiff()} />}
      {canCompare && diff && <DiffView diff={diff} />}

      <div className="divide-y divide-border border-y border-border">
        {versions.map((version) => (
          <div key={version.scan_id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-3">
            <Link
              to={`/governance/skills/${version.scan_id}`}
              className="font-mono text-xs text-text hover:text-accent"
            >
              #{version.scan_id} · {shortHash(version.hash || '')}
            </Link>
            <span className="text-xs"><RiskLabel risk={version.risk || 'low'} /></span>
            <span className="text-[14px] text-text-muted">{DEPLOYMENT_STATUS[version.deployment_status || 'none'] || version.deployment_status || '未部署'} · {version.deployment_count ?? 0} 台主机</span>
            <span className="text-[14px] text-text-muted">扫描器 v{version.scanner_version}</span>
            <span className="text-[14px] text-text-secondary">{new Date(version.scanned_at || '').toLocaleString('zh-CN')}</span>
            {version.scan_id === scan.scan_id && <span className="rounded bg-primary-pale px-1.5 py-0.5 text-[14px] font-medium text-primary">当前报告</span>}
          </div>
        ))}
      </div>
    </div>
  )
}
