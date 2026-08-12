import type { ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import SkillVersionHistory from '../components/SkillVersionHistory'
import { getSkillScan } from '../lib/api'
import type { SkillCapability, SkillContract, SkillDicvItem } from '../lib/api-generated'

const RISK_ORDER: Record<string, number> = { low: 0, medium: 1, high: 2, critical: 3 }
const RISK_META: Record<string, { label: string; className: string; bg: string }> = {
  low: { label: '低危', className: 'text-signal-green', bg: 'bg-success-light' },
  medium: { label: '中危', className: 'text-signal-amber', bg: 'bg-warning-light' },
  high: { label: '高危', className: 'text-signal-red', bg: 'bg-danger-light' },
  critical: { label: '严重', className: 'text-signal-red', bg: 'bg-danger-light' },
}
const RISK_DIMENSIONS = [
  { key: 'dangerous', label: '危险行为', weight: 0.35 },
  { key: 'over_privilege', label: '权限范围', weight: 0.25 },
  { key: 'decl_mismatch', label: '声明偏差', weight: 0.2 },
  { key: 'injection', label: '文档注入', weight: 0.1 },
  { key: 'taint', label: '数据外流', weight: 0.1 },
] as const

const CAPABILITY_LABELS: Record<string, string> = {
  'network.get': '网络读取',
  'network.post': '网络发送',
  'fs.read': '文件读取',
  'fs.write': '文件写入',
  'creds.read': '凭据读取',
  exec: '命令执行',
}
const DICV_STATUS: Record<string, { label: string; className: string }> = {
  matched: { label: '一致', className: 'text-signal-green' },
  'under-declared': { label: '实现超出声明', className: 'text-signal-red' },
  'over-declared': { label: '声明未被代码验证', className: 'text-signal-amber' },
  unverified: { label: '暂未验证', className: 'text-text-secondary' },
}
const VERIFIABILITY: Record<string, string> = {
  verifiable: '静态可验证',
  runtime_required: '运行时验证',
  declared: '文档承诺',
}

function formulaBand(score: number) {
  if (score < 0.25) return 'low'
  if (score < 0.5) return 'medium'
  if (score < 0.75) return 'high'
  return 'critical'
}

function Section({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="border-t border-border pt-4">
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-text">{title}</h2>
        {note && <span className="text-[13px] text-text-muted">{note}</span>}
      </div>
      {children}
    </section>
  )
}

function EmptyEvidence({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-border px-4 py-5 text-xs leading-5 text-text-muted">{children}</div>
}

function TokenList({ values, empty }: { values: string[]; empty: string }) {
  if (!values.length) return <span className="text-xs text-text-muted">{empty}</span>
  return (
    <div className="flex flex-wrap gap-1.5">
      {values.map((value) => <span key={value} className="max-w-full break-all rounded bg-bg-subtle px-2 py-1 font-mono text-[13px] text-text-secondary">{value}</span>)}
    </div>
  )
}

function CapabilityEvidence({ capability }: { capability: SkillCapability }) {
  const raw = capability.evidence || {}
  const evidence = {
    file: typeof raw.file === 'string' ? raw.file : '',
    line: typeof raw.line === 'number' ? raw.line : 0,
    code: typeof raw.code === 'string' ? raw.code : '',
  }
  const type = capability.type || ''
  return (
    <div className="grid gap-2 py-3 md:grid-cols-[130px_minmax(0,1fr)_100px] md:items-start">
      <div>
        <div className="text-xs font-semibold text-text">{CAPABILITY_LABELS[type] || type}</div>
        <div className="mt-1 text-[12px] text-text-muted">{capability.certainty === 'confirmed' ? '已确认' : '不确定'} · {Math.round((capability.confidence || 0) * 100)}%</div>
      </div>
      <div className="min-w-0">
        <div className="break-all font-mono text-[13px] text-text-secondary">{capability.target || '未解析目标'}</div>
        {evidence.code && <div className="mt-1.5 overflow-hidden text-ellipsis whitespace-nowrap rounded bg-bg-subtle px-2 py-1 font-mono text-[12px] text-text-muted" title={evidence.code}>{evidence.code}</div>}
      </div>
      <div className="break-all font-mono text-[12px] text-text-muted">{evidence.file || '—'}{evidence.line ? `:${evidence.line}` : ''}</div>
    </div>
  )
}

function DicvRow({ item }: { item: SkillDicvItem }) {
  const status = DICV_STATUS[item.status || ''] || { label: item.status || '', className: 'text-text-secondary' }
  return (
    <div className="grid gap-2 py-3 md:grid-cols-[120px_150px_minmax(0,1fr)] md:items-start">
      <span className="font-mono text-xs text-text">{item.capability}</span>
      <span className={`text-xs font-medium ${status.className}`}>{status.label}</span>
      <span className="text-xs leading-5 text-text-secondary">{item.detail}</span>
    </div>
  )
}

function declaredSurface(contract: SkillContract) {
  return [
    { label: '读取私有数据', active: contract.trifecta.reads_private },
    { label: '处理外部输入', active: contract.trifecta.handles_untrusted },
    { label: '对外通信', active: contract.trifecta.external_comms },
  ]
}

export default function SkillReportDetail() {
  const { scanId = '' } = useParams()
  const { data: scan, isLoading, error } = useQuery({
    queryKey: ['skill-scan', scanId],
    queryFn: () => getSkillScan(scanId),
    enabled: Boolean(scanId),
  })

  if (isLoading) return <div className="p-7 text-sm text-text-secondary">正在加载报告…</div>
  if (error || !scan) return <div className="p-7 text-sm text-signal-red">报告不存在或加载失败</div>

  const contract = scan.contract
  const capabilities = contract.capabilities || []
  const dicvItems = contract.dicv_items || []
  const recommendations = contract.recommendations || []
  const taints = contract.taint || []
  const subscores = contract.risk_subscores || {}
  const calculatedScore = RISK_DIMENSIONS.reduce((sum, item) => sum + (subscores[item.key] || 0) * item.weight, 0)
  const weightedScore = contract.risk_detail?.score ?? calculatedScore
  const weightedBand = contract.risk_detail?.formula_band || formulaBand(weightedScore)
  const floorApplied = Boolean(contract.risk_detail?.floor_band)
    && (RISK_ORDER[contract.risk_detail?.floor_band || ''] || 0) > (RISK_ORDER[weightedBand] || 0)
    || (RISK_ORDER[scan.risk || 'low'] || 0) > (RISK_ORDER[weightedBand] || 0)
  const riskMeta = RISK_META[scan.risk || 'low'] || { label: scan.risk || 'low', className: 'text-text', bg: 'bg-bg-subtle' }
  const hasCodeEvidence = contract.analysis?.mode
    ? contract.analysis.mode === 'code-backed'
    : capabilities.length > 0 || (scan.findings || []).some((finding) => finding.where && finding.where !== 'SKILL.md')
  const activeRiskDimensions = RISK_DIMENSIONS.filter((item) => (subscores[item.key] || 0) > 0)

  return (
    <div className="p-5 md:p-7" data-testid="page-skill-report-detail">
      <Link to="/governance/skills" className="mb-5 inline-flex text-xs text-text-secondary transition-colors hover:text-accent">← 返回 Skill 治理</Link>
      <PageHeader title={scan.name || ''} meta={`扫描 #${scan.scan_id} · 扫描器 v${scan.scanner_version || ''}`}>
        解释本版本为什么被定为 {riskMeta.label}，并区分文档声明、包内代码证据和运行时约束。
      </PageHeader>

      <div className="mb-6 grid overflow-hidden rounded-xl border border-border bg-border sm:grid-cols-2 xl:grid-cols-4">
        {[
          ['风险等级', riskMeta.label, riskMeta.className],
          ['分析证据', hasCodeEvidence ? '包含代码证据' : '以声明为主', hasCodeEvidence ? 'text-text' : 'text-signal-amber'],
          ['实际能力', `${capabilities.length} 条`, 'text-text'],
          ['部署主机', `${(scan.deployments || []).length} 台`, 'text-text'],
        ].map(([label, value, tone]) => (
          <div key={label} className="bg-surface-1 px-5 py-4">
            <div className="text-[12px] tracking-wider text-text-muted">{label}</div>
            <div className={`mt-2 text-lg font-semibold ${tone}`}>{value}</div>
          </div>
        ))}
      </div>

      {!hasCodeEvidence && (
        <div className="mb-7 rounded-lg border border-signal-amber/30 bg-warning-light px-4 py-3 text-xs leading-5 text-text-secondary">
          此版本未检测到可定位的包内代码能力证据。当前等级主要来自 SKILL.md 声明及扫描规则；“声明未被代码验证”不等于能力不存在，实际能力可能由外部 CLI 或宿主工具提供。
        </div>
      )}
      {scan.scanner_version === '1' && (
        <div className="mb-7 rounded-lg border border-border bg-bg-subtle px-4 py-3 text-xs leading-5 text-text-secondary">
          这是旧扫描器生成的历史报告。页面已按当前语义解释旧字段，但风险等级仍保留当时的计算结果；Skill 内容变化后会按当前规则重新扫描。
        </div>
      )}

      <div className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_300px]">
        <main className="min-w-0 space-y-8">
          <Section title="风险依据" note={`加权分 ${Math.round(weightedScore * 100)} / 100`}>
            <div className="space-y-3">
              {RISK_DIMENSIONS.map((item) => {
                const score = Math.max(0, Math.min(1, subscores[item.key] || 0))
                return (
                  <div key={item.key} className="grid grid-cols-[82px_minmax(100px,1fr)_42px_42px] items-center gap-3 text-xs">
                    <span className="text-text-secondary">{item.label}</span>
                    <div className="h-1.5 overflow-hidden rounded-full bg-bg-subtle"><div className="h-full rounded-full bg-primary" style={{ width: `${score * 100}%` }} /></div>
                    <span className="text-right font-mono text-text">{Math.round(score * 100)}</span>
                    <span className="text-right text-[12px] text-text-muted">×{Math.round(item.weight * 100)}%</span>
                  </div>
                )
              })}
            </div>
            <div className={`mt-5 rounded-lg px-4 py-3 text-xs leading-5 ${riskMeta.bg}`}>
              {activeRiskDimensions.length
                ? <>主要信号：{activeRiskDimensions.map((item) => item.label).join('、')}。加权公式得到“{RISK_META[weightedBand].label}”{floorApplied ? `，硬规则将最终等级抬升为“${riskMeta.label}”` : '，与最终等级一致'}。</>
                : <>五项加权信号均为 0，当前报告没有可见的风险加分项。</>}
            </div>
            {contract.risk_detail?.floor_reasons?.length ? (
              <div className="mt-3 space-y-1.5">
                {contract.risk_detail.floor_reasons.map((reason) => <div key={reason.id} className="flex items-center justify-between gap-3 text-[13px]"><span className="text-text-secondary">{reason.label}</span><span className="shrink-0 font-medium text-signal-red">最低 {RISK_META[reason.band || '']?.label || reason.band || ''}</span></div>)}
              </div>
            ) : null}
          </Section>

          <Section title="声明的风险面" note={`声明来源：${contract.decl_source === 'llm+regex' ? '模型精修 + 确定性规则' : '确定性规则'}`}>
            <div className="grid gap-2 sm:grid-cols-3">
              {declaredSurface(contract).map((item) => (
                <div key={item.label} className={`rounded-lg border px-3 py-3 ${item.active ? 'border-border-accent bg-primary-pale' : 'border-border bg-surface-1'}`}>
                  <div className={`text-xs font-medium ${item.active ? 'text-primary' : 'text-text-muted'}`}>{item.label}</div>
                  <div className="mt-1 text-[12px] text-text-muted">{item.active ? '报告识别到此风险面' : '未识别到'}</div>
                </div>
              ))}
            </div>
          </Section>

          <Section title="声明与实现对照" note={contract.decl_vs_impl === 'consistent' ? '结论：一致' : contract.decl_vs_impl === 'unverified' ? '结论：未验证' : '结论：存在差异'}>
            {dicvItems.length ? <div className="divide-y divide-border border-y border-border">{dicvItems.map((item, index) => <DicvRow key={`${item.capability}-${index}`} item={item} />)}</div> : <EmptyEvidence>没有产生需要对照的能力维度。双方均无信号的维度不会重复列出。</EmptyEvidence>}
          </Section>

          <Section title="包内代码能力" note={`${capabilities.length} 条证据`}>
            {capabilities.length ? <div className="divide-y divide-border border-y border-border">{capabilities.map((capability, index) => <CapabilityEvidence key={`${capability.type}-${capability.source}-${index}`} capability={capability} />)}</div> : <EmptyEvidence>未从包内脚本中提取到 AST 或脚本规则证据。此结论不覆盖 Skill 调用的外部程序内部行为。</EmptyEvidence>}
          </Section>

          <Section title="允许使用的能力面" note="运行时合约视图 · Can">
            <div className="grid gap-4 sm:grid-cols-2">
              <div><div className="mb-2 text-[13px] font-medium text-text-secondary">工具词</div><TokenList values={contract.can?.tools || []} empty="未提取到工具词" /></div>
              <div><div className="mb-2 text-[13px] font-medium text-text-secondary">网络目标</div><TokenList values={contract.can?.net || []} empty="未检测到网络目标" /></div>
              <div><div className="mb-2 text-[13px] font-medium text-text-secondary">文件读取</div><TokenList values={contract.can?.fs_read || []} empty="未检测到文件读取目标" /></div>
              <div><div className="mb-2 text-[13px] font-medium text-text-secondary">文件写入</div><TokenList values={contract.can?.fs_write || []} empty="未检测到文件写入目标" /></div>
            </div>
            <div className="mt-4 border-t border-border pt-3 text-xs text-text-secondary">命令执行：<span className={contract.can?.exec ? 'font-semibold text-signal-red' : 'text-text-muted'}>{contract.can?.exec ? '允许面已识别' : '未识别'}</span></div>
          </Section>

          <Section title="前置义务" note="Must">
            {contract.must.length ? <div className="divide-y divide-border border-y border-border">{contract.must.map((item, index) => <div key={`${item.trigger}-${index}`} className="grid gap-2 py-3 text-xs md:grid-cols-[1fr_28px_1fr_110px]"><span className="font-mono text-text">{item.trigger}</span><span className="text-text-muted">前需</span><span className="font-mono text-text">{item.before}</span><span className="text-text-muted">{VERIFIABILITY[item.verifiability || ''] || item.verifiability || '未分级'}</span></div>)}</div> : <EmptyEvidence>未提取到明确的前置义务。Must 只收录“执行 X 前必须先做 Y”这类可结构化约束，普通操作说明不会被填充进来。</EmptyEvidence>}
          </Section>

          <Section title="禁止事项" note="Cannot">
            {contract.cannot.length ? <div className="divide-y divide-border border-y border-border">{contract.cannot.map((item, index) => <div key={`${item.rule}-${index}`} className="grid gap-2 py-3 text-xs md:grid-cols-[minmax(0,1fr)_90px_110px]"><span className="font-mono text-text">{item.rule}</span><span className="text-text-secondary">{item.action === 'block' ? '阻断' : '复核'}</span><span className="text-text-muted">{VERIFIABILITY[item.verifiability || ''] || item.verifiability || '未分级'}</span></div>)}</div> : <EmptyEvidence>未生成禁止规则。这表示扫描器没有从当前声明和风险面合成 Cannot 条目，不代表系统对该 Skill 不设任何全局策略。</EmptyEvidence>}
          </Section>

          <Section title="静态扫描发现" note={`${(scan.findings || []).length} 条`}>
            {(scan.findings || []).length ? <div className="divide-y divide-border border-y border-border">{(scan.findings || []).map((finding, index) => <div key={`${finding.rule_id}-${index}`} className="py-4"><div className="flex items-start justify-between gap-3"><div><span className="text-sm font-semibold text-text">{finding.message}</span><span className="ml-2 font-mono text-[12px] text-text-muted">{finding.rule_id}</span></div><span className="shrink-0 text-[12px] uppercase text-signal-red">{finding.severity}</span></div><p className="mt-2 break-all font-mono text-[13px] leading-5 text-text-secondary">{finding.evidence}</p><div className="mt-1 text-[12px] text-text-muted">{finding.where}{finding.line ? `:${finding.line}` : ''}</div></div>)}</div> : <EmptyEvidence>确定性静态规则未命中危险内容。</EmptyEvidence>}
          </Section>

          {(taints.length > 0 || recommendations.length > 0) && (
            <Section title="整改与数据流">
              {taints.length > 0 && <div className="mb-4 rounded-lg border border-signal-red/20 bg-danger-light px-4 py-3 text-xs leading-5 text-text-secondary">检测到 {taints.length} 条从输入源到危险汇的数据流证据，请优先核对原始文件和行号。</div>}
              {recommendations.length > 0 && <ol className="space-y-2">{recommendations.map((item, index) => <li key={`${item}-${index}`} className="flex gap-3 text-xs leading-5 text-text-secondary"><span className="font-mono text-text-muted">{String(index + 1).padStart(2, '0')}</span><span>{item}</span></li>)}</ol>}
            </Section>
          )}

          <Section title="历史版本" note="按内容哈希区分版本，可选择两个版本对比差异">
            <SkillVersionHistory scan={scan} />
          </Section>
        </main>

        <aside className="space-y-7">
          <Section title="报告标识">
            <dl className="space-y-3 text-xs">
              <div><dt className="text-[12px] text-text-muted">内容哈希</dt><dd className="mt-1 break-all font-mono leading-5 text-text-secondary">{scan.hash}</dd></div>
              <div><dt className="text-[12px] text-text-muted">扫描时间</dt><dd className="mt-1 text-text-secondary">{new Date(scan.scanned_at || '').toLocaleString('zh-CN')}</dd></div>
              <div><dt className="text-[12px] text-text-muted">报告状态</dt><dd className="mt-1 text-text-secondary">{scan.status}</dd></div>
            </dl>
          </Section>
          <Section title="部署范围">
            <div className="divide-y divide-border border-y border-border">
              {(scan.deployments || []).map((deployment) => <div key={deployment.host_id} className="py-3"><div className="break-all font-mono text-xs text-text">{deployment.host_id}</div><div className="mt-1 text-[13px] text-text-secondary">{deployment.status} · {new Date(deployment.last_seen_at || '').toLocaleString('zh-CN')}</div></div>)}
              {!(scan.deployments || []).length && <div className="py-8 text-xs text-text-secondary">尚未关联部署主机</div>}
            </div>
          </Section>
        </aside>
      </div>
    </div>
  )
}
