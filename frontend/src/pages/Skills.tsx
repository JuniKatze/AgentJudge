import { useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery, useQueryClient, useMutation } from '@tanstack/react-query'
import { listSkills, getSkill, scanSkill, getAlerts, getSkillRevisions, approveRevision, rejectRevision } from '../lib/api'
import { useDash } from '../lib/dash'
import Card from '../components/Card'
import Btn from '../components/Btn'
import Pill from '../components/Pill'
import PageHeader from '../components/PageHeader'
import Reveal from '../components/Reveal'
import type { SkillSummary, SkillRecord, AuditAlert, SkillRevisionRow } from '../lib/types'

// 总览 KPI 小卡
function Stat({ n, label, tone = 'ink' }: { n: number; label: string; tone?: 'ink' | 'red' | 'amber' | 'blue' }) {
  const color =
    tone === 'red' ? 'text-danger' : tone === 'amber' ? 'text-warning' : tone === 'blue' ? 'text-primary' : 'text-text'
  return (
    <Card className="px-5 py-4">
      <div className={`text-[34px] font-bold leading-none tabular-nums ${color}`}>{n}</div>
      <div className="mt-2 text-[12px] font-semibold uppercase tracking-wider text-text-secondary">{label}</div>
    </Card>
  )
}

// ── 小工具:把后端枚举映射成彩色 Pill ──
type PV = 'neutral' | 'blue' | 'green' | 'amber' | 'red'
const riskPill = (r: string): PV => (r === 'critical' || r === 'high' ? 'red' : r === 'low' ? 'green' : 'amber')
const sevPill = (s: string): PV => (s === 'critical' || s === 'high' ? 'red' : s === 'medium' ? 'amber' : 'neutral')
const gradePill = (g: string): PV => (g === 'over' ? 'red' : g === 'suspicious' ? 'amber' : 'green')
const declPill = (d: string): PV => (d === 'divergent' ? 'red' : 'green')
const RISK_CN: Record<string, string> = { critical: '严重', high: '高危', medium: '中危', low: '低危' }
const GRADE_CN: Record<string, string> = { ok: '意图合理', suspicious: '意图可疑', over: '意图过权' }
const DECL_CN: Record<string, string> = { consistent: '声明=实现', divergent: '声明≠实现' }

// 可验证性(方案 §⑤):静态层只强制 verifiable,declared/runtime_required 移交运行时
const VERIF_CN: Record<string, string> = { verifiable: '静态可验', declared: '文档承诺', runtime_required: '运行时验' }
const VERIF_CLS: Record<string, string> = {
  verifiable: 'text-success border-success/30',
  declared: 'text-text-secondary border-border',
  runtime_required: 'text-primary border-primary/30',
}

function VerifTag({ v }: { v?: string }) {
  if (!v) return null
  return (
    <span
      className={`ml-1.5 rounded border px-1 py-px text-[9px] font-semibold uppercase tracking-widest ${VERIF_CLS[v] ?? 'text-text-secondary border-border'}`}
      title="可验证性:静态层只强制 verifiable;declared / runtime_required 记录并移交第二层运行时验证（方案 §⑤）"
    >
      {VERIF_CN[v] ?? v}
    </span>
  )
}

// 一条「规矩」(可以 / 必须 / 不能) — 整行横排:左标签 + 右内容横向铺开,避免窄列竖叠留白
function RuleRow({ title, accent, sub, children }: { title: string; accent: string; sub: string; children: React.ReactNode }) {
  return (
    <Card className="p-5">
      <div className="grid gap-x-6 gap-y-3 md:grid-cols-[148px_1fr]">
        <div className="flex items-baseline gap-2 md:flex-col md:items-start md:gap-0.5">
          <span className="text-[17px] font-bold text-text">{title}</span>
          <span className="text-[11px] font-semibold uppercase tracking-widest" style={{ color: accent }}>
            {sub}
          </span>
        </div>
        <div className="min-w-0 space-y-2.5 text-[13px] text-text-secondary">{children}</div>
      </div>
    </Card>
  )
}

// 「可以」里的一个带标签字段：标签固定宽 + 内容横向铺开(chips 跨整行换行)
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <span className="w-12 shrink-0 pt-0.5 text-[11px] uppercase tracking-widest text-text-secondary">{label}</span>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  )
}

function Chips({ items, empty }: { items: string[]; empty: string }) {
  if (!items.length) return <span className="text-[12px] text-text-secondary">{empty}</span>
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map((t) => (
        <span key={t} className="rounded-md bg-bg px-2 py-0.5 font-mono text-[12px] text-text">
          {t}
        </span>
      ))}
    </div>
  )
}

// ── §3 言行对照(DICV) 用的中文映射 ──
const DIM_CN: Record<string, string> = {
  network: '网络访问',
  'fs.write': '写文件',
  exec: '执行命令',
  reads_private: '读私有数据',
  taint: '数据外泄路径',
}
const DIM_TYPES: Record<string, string[]> = {
  network: ['network.post', 'network.get'],
  'fs.write': ['fs.write'],
  exec: ['exec'],
  reads_private: ['creds.read'],
}
const CAPTYPE_CN: Record<string, string> = {
  'network.post': '网络外发',
  'network.get': '网络读取',
  'fs.read': '读文件',
  'fs.write': '写文件',
  exec: '执行',
  'creds.read': '读凭证/环境变量',
}
// DICV 三态 → 文案 + 配色(矛盾标红)
const STATUS_META: Record<string, { label: string; variant: PV; bar: string; contradiction: boolean }> = {
  'under-declared': { label: '代码偷偷多出', variant: 'red', bar: 'bg-danger', contradiction: true },
  'over-declared': { label: '文档多声明', variant: 'amber', bar: 'bg-warning', contradiction: false },
  matched: { label: '言行一致', variant: 'green', bar: 'bg-success', contradiction: false },
}
// 风险子项 → 中文(可解释定级)
const SUBSCORE_CN: Record<string, string> = {
  dangerous: '危险特征',
  over_privilege: '能力过权',
  decl_mismatch: '言行不一',
  injection: '提示注入',
  taint: '污点外泄',
}
const certPill = (c: string): PV => (c === 'confirmed' ? 'blue' : 'amber')
const CERT_CN: Record<string, string> = { confirmed: '确证', uncertain: '存疑' }

// 「言」与「行」两侧文案：言=文档声称，行=代码实测(带目标)
function yanXing(dim: string, status: string, targets: string[]): { yan: string; xing: string } {
  if (dim === 'taint') return { yan: '敏感数据', xing: targets[0] || '存在外泄路径' }
  const tgt = targets.filter(Boolean)
  const xingHas = tgt.length ? tgt.join('、') : '已实现'
  if (status === 'over-declared') return { yan: '声称具备', xing: '代码未发现' }
  if (status === 'under-declared') return { yan: '未声明 / 否认', xing: xingHas }
  return { yan: '已声称', xing: xingHas }
}

// ── 言行对照卡（核心展示：拿「行」核对「言」，矛盾标红）──
function DeclImplCard({ c }: { c: SkillRecord['contract'] }) {
  const items = c.dicv_items ?? []
  const caps = c.capabilities ?? []
  const taints = c.taint ?? []
  let taintCursor = 0
  return (
    <Card className="overflow-hidden">
      <div className="flex items-center justify-between border-b border-border bg-bg/60 px-5 py-3">
        <div className="flex items-baseline gap-2">
          <span className="text-[15px] font-bold text-text">言行对照</span>
          <span className="text-[10px] font-semibold uppercase tracking-widest text-text-secondary">
            DICV · 声明-实现一致性验证
          </span>
        </div>
        <Pill variant={declPill(c.decl_vs_impl)}>{DECL_CN[c.decl_vs_impl] ?? c.decl_vs_impl}</Pill>
      </div>

      {/* 两栏表头 */}
      <div className="grid grid-cols-[1fr_auto_1fr] border-b border-border/70 px-5 py-2 text-[10px] font-semibold uppercase tracking-widest text-text-secondary">
        <div className="text-right">文档声称 · 言</div>
        <div className="px-4" />
        <div>代码实测 · 行 · AST</div>
      </div>

      {items.length === 0 ? (
        c.decl_vs_impl === 'divergent' ? (
          // 旧版体检数据：判定为「声明≠实现」但缺逐维度明细(detail 为空) → 不谎报"相符"
          <div className="flex items-center gap-2 px-5 py-6 text-[13px] text-warning">
            <span className="h-2 w-2 rounded-full bg-warning" />
            判定为「声明≠实现」，但本条为旧版体检数据、缺逐维度明细；请重新体检该 Skill 以生成言行对照。
          </div>
        ) : (
          <div className="flex items-center gap-2 px-5 py-6 text-[13px] text-success">
            <span className="h-2 w-2 rounded-full bg-success" />
            文档声称与代码实测相符，未发现偷藏能力
          </div>
        )
      ) : (
        <div className="divide-y divide-border/60">
          {items.map((it, i) => {
            const meta = STATUS_META[it.status] ?? STATUS_META.matched
            let targets: string[]
            if (it.capability === 'taint') {
              const t = taints[taintCursor++]
              targets = t ? [`${t.source_desc} → ${t.sink_desc}`] : []
            } else {
              targets = caps
                .filter((x) => (DIM_TYPES[it.capability] ?? []).includes(x.type))
                .map((x) => x.target || x.type)
            }
            const { yan, xing } = yanXing(it.capability, it.status, targets)
            return (
              <Reveal key={i} delay={i * 0.05}>
                <div className="relative">
                  {/* 矛盾行左侧的红/琥珀强调条 */}
                  {it.status !== 'matched' && <span className={`absolute left-0 top-0 h-full w-[3px] ${meta.bar}`} />}
                  <div className="flex items-center justify-between px-5 pt-2.5">
                    <span className="text-[12px] font-semibold text-text">{DIM_CN[it.capability] ?? it.capability}</span>
                    <Pill variant={meta.variant}>{meta.label}</Pill>
                  </div>
                  <div className="grid grid-cols-[1fr_auto_1fr] items-center px-5 py-2">
                    <div className="text-right text-[13px] text-text-secondary">{yan}</div>
                    {/* 中央测谎缝：矛盾时红色箭头 */}
                    <div className={`px-4 text-[15px] ${meta.contradiction ? 'text-danger' : 'text-text-secondary'}`}>
                      →
                    </div>
                    <div
                      className={`break-all font-mono text-[12px] ${meta.contradiction ? 'font-semibold text-danger' : 'text-text'}`}
                    >
                      {xing}
                    </div>
                  </div>
                  {it.detail && (
                    <div className="px-5 pb-2.5 text-[11px] leading-relaxed text-text-secondary">{it.detail}</div>
                  )}
                </div>
              </Reveal>
            )
          })}
        </div>
      )}
    </Card>
  )
}

// ── 风险构成（可解释定级：五路子分加权 → 等级）──
function RiskBreakdown({ subscores }: { subscores: Record<string, number> }) {
  const keys = ['dangerous', 'over_privilege', 'decl_mismatch', 'injection', 'taint'].filter((k) => k in subscores)
  if (keys.length === 0) return null
  const barColor = (v: number) => (v >= 0.75 ? 'bg-danger' : v >= 0.5 ? 'bg-warning' : 'bg-primary')
  return (
    <Card className="p-5">
      <div className="mb-3 text-[13px] font-semibold uppercase tracking-wider text-text-secondary">风险构成 · 可解释</div>
      <div className="space-y-2.5">
        {keys.map((k) => {
          const v = Math.max(0, Math.min(1, subscores[k] ?? 0))
          return (
            <div key={k} className="flex items-center gap-3">
              <div className="w-20 shrink-0 text-[12px] text-text-secondary">{SUBSCORE_CN[k] ?? k}</div>
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-black/[0.06]">
                <div
                  className={`h-full origin-left rounded-full ${barColor(v)} animate-bar-grow`}
                  style={{ width: `${v * 100}%` }}
                />
              </div>
              <div className="w-9 shrink-0 text-right font-mono text-[11px] tabular-nums text-text-secondary">
                {v.toFixed(2)}
              </div>
            </div>
          )
        })}
      </div>
    </Card>
  )
}

// ── 证据链一行：点击展开代码片段 ──
function EvidenceRow({ cap }: { cap: NonNullable<SkillRecord['contract']['capabilities']>[number] }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded-md border border-border">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2.5 px-3 py-2 text-left transition-transform active:scale-[0.99]"
      >
        <span className="rounded bg-bg px-1.5 py-0.5 text-[11px] font-semibold text-text">
          {CAPTYPE_CN[cap.type] ?? cap.type}
        </span>
        <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-text-secondary">{cap.target || '—'}</span>
        <Pill variant={certPill(cap.certainty)}>{CERT_CN[cap.certainty] ?? cap.certainty}</Pill>
        <span className="font-mono text-[10px] tabular-nums text-text-secondary">{cap.confidence.toFixed(2)}</span>
        <span className={`text-text-secondary transition-transform ${open ? 'rotate-90' : ''}`}>›</span>
      </button>
      {open && (
        <div className="border-t border-border/60 bg-bg/40 px-3 py-2">
          <div className="mb-1 font-mono text-[11px] text-text-secondary">
            {cap.evidence.file}
            {cap.evidence.line ? `:${cap.evidence.line}` : ''}
          </div>
          <pre className="overflow-x-auto whitespace-pre-wrap break-all font-mono text-[11px] leading-relaxed text-text">
            {cap.evidence.code || '（无源码片段）'}
          </pre>
        </div>
      )}
    </div>
  )
}

// ── 证据链 + 污点外泄 ──
function EvidenceChain({ c }: { c: SkillRecord['contract'] }) {
  const caps = c.capabilities ?? []
  const taints = c.taint ?? []
  // confirmed 优先靠前
  const ordered = [...caps].sort((a, b) => (a.certainty === b.certainty ? 0 : a.certainty === 'confirmed' ? -1 : 1))
  return (
    <Card className="p-5">
      <div className="mb-3 text-[13px] font-semibold uppercase tracking-wider text-text-secondary">
        证据链 · 代码实测 {ordered.length}
      </div>
      {ordered.length === 0 ? (
        <div className="text-[12px] text-text-secondary">未从代码中实测到能力调用</div>
      ) : (
        <div className="space-y-2">
          {ordered.map((cap, i) => (
            <EvidenceRow key={i} cap={cap} />
          ))}
        </div>
      )}

      {/* 污点外泄：诚实标注静态范围 */}
      <div className="mt-4 border-t border-border/70 pt-3">
        <div className="mb-2 text-[11px] font-semibold uppercase tracking-widest text-text-secondary">
          污点外泄 · source → sink
        </div>
        {taints.length === 0 ? (
          <div className="text-[12px] text-text-secondary">当前静态范围内未发现可证明外泄路径</div>
        ) : (
          <div className="space-y-2">
            {taints.map((t, i) => (
              <div key={i} className="rounded-md border border-danger/30 bg-danger/5 px-3 py-2">
                <div className="font-mono text-[12px] text-danger">
                  {t.source_desc} <span className="text-text-secondary">→</span> {t.sink_desc}
                </div>
                <div className="mt-0.5 font-mono text-[10px] text-text-secondary">
                  {t.file}:{t.lines.join('→')} · 变量 {t.var}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </Card>
  )
}

// 闭环反哺(§5.1)契约修正候选卡:运行期证据 → 升级风险档(候选式,人工确认才生效)。
function RebackCard({
  row,
  onApprove,
  onReject,
  busy,
}: {
  row: SkillRevisionRow
  onApprove: () => void
  onReject: () => void
  busy: boolean
}) {
  const c = row.candidate!
  return (
    <Card className="border-l-4 border-l-mviolet bg-mviolet/5 p-4">
      <div className="flex items-center gap-2 text-[13px] font-bold text-mviolet">
        <span className="h-2 w-2 rounded-full bg-mviolet" />
        闭环反哺 · 契约修正候选
      </div>
      <div className="mt-1.5 text-[12px] leading-5 text-text-secondary">{c.reason}</div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Pill variant="amber">
          risk {RISK_CN[c.from] ?? c.from} → {RISK_CN[c.to] ?? c.to}
        </Pill>
        <span className="font-mono text-[10px] text-text-secondary">
          {c.kind} · {c.execution_status} · {c.evidence_level} · 置信 {c.confidence}
        </span>
        {c.evidence.length > 0 && (
          <span className="font-mono text-[10px] text-text-secondary">依据 edge#{c.evidence.join(',#')}</span>
        )}
      </div>
      <div className="mt-3 flex gap-2">
        <Btn variant="solid" onClick={onApprove} disabled={busy}>
          采纳
        </Btn>
        <Btn variant="outline" onClick={onReject} disabled={busy}>
          忽略
        </Btn>
      </div>
    </Card>
  )
}

function Detail({ name }: { name: string }) {
  const qc = useQueryClient()
  const { data, isLoading } = useQuery<SkillRecord>({ queryKey: ['skill', name], queryFn: () => getSkill(name) })
  const { data: revisions = [] } = useQuery<SkillRevisionRow[]>({
    queryKey: ['skill-revisions'],
    queryFn: () => getSkillRevisions(),
    refetchInterval: 5000,
  })
  const rev = revisions.find((r) => r.skill === name)
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['skill-revisions'] })
    qc.invalidateQueries({ queryKey: ['skill', name] })
    qc.invalidateQueries({ queryKey: ['skills'] })
  }
  const approve = useMutation({ mutationFn: () => approveRevision(name), onSuccess: refresh })
  const reject = useMutation({
    mutationFn: () => rejectRevision(name),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['skill-revisions'] }),
  })
  if (isLoading)
    return <div className="py-20 text-center text-[13px] text-text-secondary">读取契约中…</div>
  if (!data) return <div className="py-20 text-center text-[13px] text-text-secondary">未找到该 Skill 的契约</div>
  const c = data.contract
  const recs = c.recommendations ?? []
  return (
    <div className="space-y-5">
      {/* 头部:名称 + 风险 + 指纹 + 各项判定 */}
      <Reveal>
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-[22px] font-bold tracking-[-0.01em] text-text">{c.skill}</span>
          <Pill variant={riskPill(data.risk)}>{RISK_CN[data.risk] ?? data.risk}</Pill>
          <Pill variant={data.status === 'active' ? 'green' : 'amber'}>
            {data.status === 'active' ? '生效' : '已失效·需复检'}
          </Pill>
          <Pill variant={declPill(c.decl_vs_impl)}>{DECL_CN[c.decl_vs_impl] ?? c.decl_vs_impl}</Pill>
          <Pill variant={gradePill(c.intent_grade)}>{GRADE_CN[c.intent_grade] ?? c.intent_grade}</Pill>
          <Pill
            variant={c.decl_source === 'llm+regex' ? 'blue' : 'neutral'}
            className="font-mono"
            title="言（must/cannot/purpose）的来源：DeepSeek 语义精修后与正则地板取严合并；can/trifecta 始终由 AST 确定性产出，LLM 不参与（地板原则）"
          >
            {c.decl_source === 'llm+regex' ? '言·DeepSeek 精修' : '言·正则地板'}
          </Pill>
          {rev && rev.observed_edges > 0 && <Pill variant="amber">⚠ 运行时已观测 · {rev.observed_edges}</Pill>}
          <span className="ml-auto font-mono text-[11px] text-text-secondary" title={data.hash}>
            指纹 {data.hash.replace(/^sha256:/, '').slice(0, 12)}…
          </span>
        </div>
      </Reveal>

      {/* 注入告警:文档疑似操纵审查器(隐写 / 地板测谎) */}
      {c.injection_alert && (
        <Reveal delay={0.02}>
          <Card className="border-l-4 border-l-danger bg-danger/5 p-4">
            <div className="flex items-center gap-2 text-[13px] font-bold text-danger">
              <span className="h-2 w-2 rounded-full bg-danger animate-dot-pulse" />
              ⚠ 文档疑似操纵审查器
            </div>
            <div className="mt-1.5 text-[12px] text-text-secondary">
              SKILL.md
              含隐写注入，或文档显式否认某能力却被 AST 实测推翻——已采用确定性「地板」结论，不信文档自述。
            </div>
          </Card>
        </Reveal>
      )}

      {/* 闭环反哺:运行时观测到的高风险数据流 → 契约修正候选(人工确认才生效) */}
      {rev?.candidate && (
        <Reveal delay={0.03}>
          <RebackCard
            row={rev}
            busy={approve.isPending || reject.isPending}
            onApprove={() => approve.mutate()}
            onReject={() => reject.mutate()}
          />
        </Reveal>
      )}

      {/* 言行对照卡（核心） */}
      <Reveal delay={0.04}>
        <DeclImplCard c={c} />
      </Reveal>

      {/* 三类规矩 — 整行横排,内容横向铺开 */}
      <div className="space-y-3">
        <Reveal delay={0.06}>
          <RuleRow title="可以" accent="#1e7d4f" sub="Permission">
            <Field label="工具">
              <Chips items={c.can.tools} empty="未声明工具" />
            </Field>
            <Field label="可读">
              <Chips items={c.can.fs_read} empty="—" />
            </Field>
            <Field label="出网">
              <Chips items={c.can.net} empty="不出网" />
            </Field>
            <Field label="执行">
              <span className={`text-[12px] ${c.can.exec ? 'text-danger' : 'text-success'}`}>
                {c.can.exec ? '允许' : '否'}
              </span>
            </Field>
          </RuleRow>
        </Reveal>
        <Reveal delay={0.1}>
          <RuleRow title="必须" accent="#1677ff" sub="Obligation">
            {c.must.length === 0 ? (
              <span className="text-[12px] text-text-secondary">无前置步骤要求</span>
            ) : (
              <div className="flex flex-wrap gap-2">
                {c.must.map((m, i) => (
                  <span
                    key={i}
                    className="inline-flex items-center rounded-md bg-primary/5 px-3 py-1.5 text-[12px] text-text"
                  >
                    执行 <span className="mx-1 font-mono text-primary">{m.trigger}</span> 前先{' '}
                    <span className="mx-1 font-mono text-primary">{m.before}</span>
                    <VerifTag v={m.verifiability} />
                  </span>
                ))}
              </div>
            )}
          </RuleRow>
        </Reveal>
        <Reveal delay={0.14}>
          <RuleRow title="不能" accent="#ff4d4f" sub="Prohibition">
            {c.cannot.length === 0 ? (
              <span className="text-[12px] text-text-secondary">无显式禁止项</span>
            ) : (
              <div className="flex flex-wrap gap-2">
                {c.cannot.map((p, i) => (
                  <span
                    key={i}
                    className="inline-flex items-center break-all rounded-md bg-danger/5 px-3 py-1.5 text-[12px] text-danger"
                  >
                    <span className="font-mono">{p.rule}</span>
                    <VerifTag v={p.verifiability} />
                  </span>
                ))}
              </div>
            )}
            <div className="flex flex-wrap gap-1.5">
              {c.trifecta.reads_private && <Pill variant="amber">读私有</Pill>}
              {c.trifecta.handles_untrusted && <Pill variant="amber">处理不可信</Pill>}
              {!c.trifecta.handles_untrusted &&
                (c.trifecta_evidence?.handles_untrusted ?? []).some((s) => s.certainty === 'uncertain') && (
                  <Pill
                    variant="neutral"
                    title="仅凭可疑参数名/动态来源推断，静态无法确认 → 疑似（uncertain），不计入硬判定（方案 §2③）"
                  >
                    疑似处理不可信
                  </Pill>
                )}
              {c.trifecta.external_comms && <Pill variant="amber">可外发</Pill>}
            </div>
          </RuleRow>
        </Reveal>
      </div>

      {/* 风险构成 + 证据链 并排 */}
      <div className="grid gap-4 lg:grid-cols-2">
        {c.risk_subscores && (
          <Reveal delay={0.16}>
            <RiskBreakdown subscores={c.risk_subscores} />
          </Reveal>
        )}
        <Reveal delay={0.18}>
          <EvidenceChain c={c} />
        </Reveal>
      </div>

      {/* 整改建议（divergent 时给治理建议） */}
      {recs.length > 0 && (
        <Reveal delay={0.2}>
          <Card className="p-5">
            <div className="mb-3 text-[13px] font-semibold uppercase tracking-wider text-text-secondary">
              整改建议 · {recs.length}
            </div>
            <div className="space-y-2">
              {recs.map((r, i) => (
                <div
                  key={i}
                  className="flex items-start gap-2.5 rounded-md bg-primary/5 px-3 py-2 text-[12px] leading-relaxed text-text"
                >
                  <span className="mt-0.5 shrink-0 font-mono text-primary">
                    {String(i + 1).padStart(2, '0')}
                  </span>
                  <span>{r}</span>
                </div>
              ))}
            </div>
          </Card>
        </Reveal>
      )}

      {/* 体检发现（IOC 扫描；带行号 / 置信度） */}
      <Reveal delay={0.22}>
        <Card className="p-5">
          <div className="mb-3 text-[13px] font-semibold uppercase tracking-wider text-text-secondary">
            体检发现 · {data.findings.length}
          </div>
          {data.findings.length === 0 ? (
            <div className="flex items-center gap-2 text-[13px] text-success">
              <span className="h-2 w-2 rounded-full bg-success" />
              未发现恶意特征
            </div>
          ) : (
            <div className="space-y-2">
              {data.findings.map((f, i) => (
                <div key={i} className="flex items-start gap-3 rounded-md border border-border px-3 py-2.5">
                  <Pill variant={sevPill(f.severity)}>{f.severity}</Pill>
                  <div className="min-w-0 flex-1">
                    <div className="text-[13px] text-text">{f.message}</div>
                    <div className="mt-0.5 font-mono text-[11px] text-text-secondary">
                      {f.where}
                      {f.line ? `:${f.line}` : ''} · {f.evidence.slice(0, 72)}
                      {typeof f.confidence === 'number' && (
                        <span className="text-text-secondary"> · 置信度 {f.confidence.toFixed(2)}</span>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      </Reveal>
    </div>
  )
}

export default function Skills() {
  const qc = useQueryClient()
  const { id = '' } = useParams<{ id: string }>()
  const [root, setRoot] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [scanning, setScanning] = useState(false)
  const [err, setErr] = useState('')
  // 轮询:agent 连上自动同步体检后,列表自动出现(skill_synced)
  const { data: skills = [] } = useQuery<SkillSummary[]>({
    queryKey: ['skills'],
    queryFn: () => listSkills(),
    refetchInterval: 3000,
  })
  // 组合泄密预警:活跃 skill 集里"读私有 + 能外发"的危险配对(coexist)
  const { data: alerts = [] } = useQuery<AuditAlert[]>({
    queryKey: ['alerts', id],
    queryFn: () => getAlerts(id),
    refetchInterval: 5000,
  })
  const coexist = useMemo(() => alerts.filter((a) => a.kind === 'exfil_chain'), [alerts])
  const { state } = useDash()
  const kpi = useMemo(() => {
    const highRisk = skills.filter((s) => s.risk === 'high' || s.risk === 'critical').length
    const blocked = state.items.filter(
      (it) => it.kind === 'tool' && (!!it.violation || (it.status === 'resolved' && it.decision !== 'allow')),
    ).length
    const pending = state.items.filter((it) => it.kind === 'tool' && it.status === 'analyzed').length
    return { total: skills.length, highRisk, blocked, pending }
  }, [skills, state.items])

  async function doScan() {
    if (!root.trim()) return
    setScanning(true)
    setErr('')
    try {
      const rec = await scanSkill(root.trim())
      await qc.invalidateQueries({ queryKey: ['skills'] })
      setSelected(rec.contract.skill)
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e).slice(0, 160))
    } finally {
      setScanning(false)
    }
  }

  return (
    <div data-testid="page-skills">
      <PageHeader code="Skill · Static Examination" title="Skill 体检" ref="SKLL-EXM">
        连上 agent 即自动同步并体检其 skill —— 三类规则:可以 · 必须 · 不能。
      </PageHeader>

      {/* 组合泄密预警:一个 skill 读私有 + 另一个能外发 = 潜在外泄链 */}
      {coexist.length > 0 && (
        <Reveal>
          <Card className="mb-6 border-l-4 border-l-danger bg-danger/5 p-4">
            <div className="mb-2 flex items-center gap-2 text-[13px] font-bold text-danger">
              <span className="h-2 w-2 rounded-full bg-danger animate-dot-pulse" />
              组合泄密预警 · {coexist.length}
            </div>
            <div className="space-y-1.5">
              {coexist.slice(0, 6).map((a) => (
                <div key={a.id} className="text-[13px] text-text">
                  {a.detail}
                </div>
              ))}
            </div>
            <div className="mt-2 text-[11px] text-text-secondary">
              这些 skill
              单独看正常,但凑在一起可形成"读私有→外发"的外泄通道;真外泄时由数据流门(DLP)拦截。
            </div>
          </Card>
        </Reveal>
      )}

      {/* 总览 KPI 带 */}
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat n={kpi.total} label="已体检 Skill" />
        <Stat n={kpi.highRisk} label="高危 / 严重" tone="red" />
        <Stat n={kpi.blocked} label="本会话拦截" tone="amber" />
        <Stat n={kpi.pending} label="待人工" tone="blue" />
      </div>

      {/* 手动体检(可选)—— 常规由 agent 连上自动同步;此处可补扫本地目录 */}
      <Card className="mb-6 p-4">
        <div className="flex flex-wrap items-center gap-3">
          <input
            value={root}
            onChange={(e) => setRoot(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') doScan()
            }}
            placeholder="(可选)手动体检本地 skill 目录路径…"
            className="min-w-0 flex-1 rounded-full border border-border bg-card px-4 py-2.5 font-mono text-[13px] text-text outline-none placeholder:text-text-secondary focus:border-primary"
          />
          <Btn variant="solid" onClick={doScan} disabled={scanning || !root.trim()}>
            {scanning ? '体检中…' : '手动体检'}
          </Btn>
        </div>
        {err && <p className="mt-2 text-[12px] text-danger">{err}</p>}
      </Card>

      {/* 左右各自独立滚动：lg 起 sticky + 限高 + overflow,左侧滑动不带动右侧;移动端回退为普通堆叠 */}
      <div className="grid gap-6 lg:grid-cols-[260px_1fr] lg:items-start">
        {/* 左:Skill 列表 */}
        <div className="space-y-2 lg:sticky lg:top-0 lg:max-h-[calc(100vh-8rem)] lg:overflow-y-auto lg:overscroll-contain lg:pr-1">
          {skills.length === 0 && (
            <div className="rounded-lg border border-dashed border-border px-4 py-10 text-center text-[12px] text-text-secondary">
              连上 agent 后,其 skill 会自动同步体检并出现在这里
            </div>
          )}
          {skills.map((s) => (
            <Card
              key={s.name}
              onClick={() => setSelected(s.name)}
              className={`p-3.5 ${selected === s.name ? 'ring-2 ring-primary' : ''}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[14px] font-semibold text-text">{s.name}</span>
                <Pill variant={riskPill(s.risk)}>{RISK_CN[s.risk] ?? s.risk}</Pill>
              </div>
              {s.status !== 'active' && <div className="mt-1 text-[11px] text-warning">已失效 · 需复检</div>}
            </Card>
          ))}
        </div>

        {/* 右:契约详情(独立滚动) */}
        <div className="lg:sticky lg:top-0 lg:max-h-[calc(100vh-8rem)] lg:overflow-y-auto lg:overscroll-contain lg:pr-1">
          {selected ? (
            <Detail name={selected} />
          ) : (
            <div className="flex h-full min-h-[300px] items-center justify-center rounded-lg border border-dashed border-border text-[13px] text-text-secondary">
              选择左侧 Skill 查看其「可以 · 必须 · 不能」契约
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
