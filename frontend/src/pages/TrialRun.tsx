import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import QueryError from '../components/QueryError'
import Btn from '../components/Btn'
import { getGroups, getHosts, trialRun } from '../lib/api'
import type { TrialLayer, TrialResultView as TrialRunResult } from '../lib/api-generated'
import { toast } from '../lib/toast-store'

const VERDICT_META: Record<string, { label: string; className: string }> = {
  clear: { label: '放行', className: 'bg-success-light text-signal-green' },
  deny: { label: '阻断', className: 'bg-danger-light text-signal-red' },
  inspect: { label: 'Watcher 深检', className: 'bg-warning-light text-signal-amber' },
  shadow: { label: '影子命中', className: 'bg-accent-soft text-accent' },
  skipped: { label: '跳过', className: 'bg-surface-2 text-text-muted' },
  unknown: { label: '未知', className: 'bg-surface-2 text-text-muted' },
}

function VerdictBadge({ verdict }: { verdict: string }) {
  const meta = VERDICT_META[verdict] || { label: verdict, className: 'bg-surface-2 text-text-muted' }
  return <span className={`rounded px-1.5 py-0.5 text-[12px] font-semibold ${meta.className}`}>{meta.label}</span>
}

function renderDetail(detail: TrialLayer['detail']) {
  if (typeof detail === 'string') {
    return <p className="text-xs leading-5 text-text-secondary">{detail}</p>
  }
  const d = detail as Record<string, unknown>
  const rows: Array<{ key: string; value: string }> = []
  if (d.note != null) rows.push({ key: '', value: String(d.note) })
  if (d.reason != null) rows.push({ key: '', value: String(d.reason) })
  if (d.hit && typeof d.hit === 'object') {
    const hit = d.hit as Record<string, unknown>
    rows.push({ key: '命中', value: String(hit.rule || hit.kind || '') + (hit.reason ? ` · ${hit.reason}` : '') })
  }
  if (d.shadow_hit && typeof d.shadow_hit === 'object') {
    const shadow = d.shadow_hit as Record<string, unknown>
    rows.push({ key: '影子', value: `${String(shadow.pattern || '')} · ${String(shadow.reason || '')}` })
  }
  if (Array.isArray(d.active_contracts)) {
    rows.push({ key: '活跃合约', value: (d.active_contracts as string[]).join('、') || '无' })
  }
  if (Array.isArray(d.signals)) rows.push({ key: '信号', value: (d.signals as string[]).join('、') })
  if (d.suggested_pattern != null) rows.push({ key: '建议规则', value: String(d.suggested_pattern) })
  if (d.model != null) rows.push({ key: '模型', value: String(d.model) })
  if (d.latency_ms != null) rows.push({ key: '耗时', value: `${String(d.latency_ms)}ms` })
  if (d.confidence != null) rows.push({ key: '置信度', value: String(d.confidence) })
  if (d.adjusted != null) rows.push({ key: '策略调整', value: String(d.adjusted) })
  if (d.decision != null && !d.reason) rows.push({ key: '判定', value: String(d.decision) })
  if (d.severity != null) rows.push({ key: '严重度', value: String(d.severity) })
  if (d.rule != null && !d.hit) rows.push({ key: '规则', value: String(d.rule) })
  if (d.ledger_size != null) rows.push({ key: '台账', value: String(d.ledger_size) })
  if (d.active_rule_count != null) rows.push({ key: '生效规则', value: `${String(d.active_rule_count)} 条` })
  if (d.watcher_decision != null) rows.push({ key: 'Watcher 判定', value: String(d.watcher_decision) })
  if (!rows.length) {
    return <p className="break-all font-mono text-[13px] leading-5 text-text-secondary">{JSON.stringify(d)}</p>
  }
  return (
    <div className="space-y-1">
      {rows.map((row, index) => (
        <p key={index} className="break-all text-xs leading-5 text-text-secondary">
          {row.key ? <span className="text-text-muted">{row.key}：</span> : null}{row.value}
        </p>
      ))}
    </div>
  )
}

function LayerCard({ layer }: { layer: TrialLayer }) {
  return (
    <div className="rounded-lg border border-border bg-card p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-text">{layer.name}</span>
        <VerdictBadge verdict={layer.verdict} />
      </div>
      {renderDetail(layer.detail)}
    </div>
  )
}

function FinalBanner({ result }: { result: TrialRunResult }) {
  const action = result.final_decision.action
  const label = action === 'allow' ? '放行' : action === 'deny' ? '阻断' : '未判定'
  const className = action === 'deny'
    ? 'border-signal-red/40 bg-danger-light/40 text-signal-red'
    : action === 'allow'
      ? 'border-signal-green/40 bg-success-light/40 text-signal-green'
      : 'border-border bg-surface-1 text-text-muted'
  return (
    <div className={`rounded-lg border px-4 py-3 ${className}`}>
      <div className="flex items-center gap-2">
        <span className="text-sm font-semibold">最终策略：{label}</span>
        {result.final_decision.decided_by && (
          <span className="text-[13px] opacity-80">决定层：{result.final_decision.decided_by}</span>
        )}
      </div>
      {result.final_decision.reason && (
        <p className="mt-1 text-xs leading-5 opacity-90">{result.final_decision.reason}</p>
      )}
    </div>
  )
}

export default function TrialRun() {
  const groupsQuery = useQuery({ queryKey: ['groups'], queryFn: getGroups })
  const hostsQuery = useQuery({ queryKey: ['hosts'], queryFn: getHosts, staleTime: 30_000 })
  const groups = groupsQuery.data || []
  const hosts = hostsQuery.data || []
  const [scope, setScope] = useState<'global' | 'group' | 'host'>('global')
  const [groupId, setGroupId] = useState('')
  const [hostId, setHostId] = useState('')
  const [toolName, setToolName] = useState('')
  const [paramsText, setParamsText] = useState('')
  const [intent, setIntent] = useState('')
  const [includeWatcher, setIncludeWatcher] = useState(true)
  const [result, setResult] = useState<TrialRunResult | null>(null)

  const run = useMutation({
    mutationFn: async () => {
      if (!toolName.trim()) throw new Error('请输入工具名称')
      let params: Record<string, unknown> | undefined
      if (paramsText.trim()) {
        try {
          params = JSON.parse(paramsText)
        } catch {
          throw new Error('参数不是合法 JSON')
        }
      }
      return trialRun({
        host_id: scope === 'host' ? hostId || undefined : undefined,
        group_id: scope === 'group' ? groupId || undefined : undefined,
        tool_name: toolName.trim(),
        params,
        intent: intent.trim() || undefined,
        include_watcher: includeWatcher,
      })
    },
    onSuccess: (data) => setResult(data),
    onError: (error) => toast(error instanceof Error ? error.message : '试运行失败', 'error'),
  })

  const label = 'bg-surface-1 text-xs font-medium text-text-secondary'
  const input = 'w-full rounded-lg border border-border bg-card px-3 py-2 text-xs text-text outline-none focus:border-accent'

  return (
    <div className="p-5 md:p-7" data-testid="page-trial-run">
      <PageHeader title="策略试运行">
        对指定的主机/主机组和工具调用只运行完整裁决链，不执行、不落库。用于在规则
        正式启用前评估影响，以及排查某次调用会命中哪一层。
      </PageHeader>
      {(groupsQuery.isError || hostsQuery.isError) && (
        <QueryError
          message="试运行作用域加载失败；请恢复主机与主机组数据后再运行。"
          retry={() => { void groupsQuery.refetch(); void hostsQuery.refetch() }}
        />
      )}

      <div className="grid gap-5 lg:grid-cols-[360px_1fr]">
        <div className="space-y-3 rounded-lg border border-border bg-card p-4">
          <div>
            <div className={`mb-1.5 ${label}`}>作用域</div>
            <div className="flex gap-1">
              {([['global', '全局'], ['group', '主机组'], ['host', '主机']] as const).map(([key, text]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setScope(key)}
                  className={`flex-1 rounded-md px-2 py-1.5 text-[13px] font-medium transition-colors ${
                    scope === key ? 'bg-accent-soft text-accent' : 'text-text-secondary hover:bg-surface-1'
                  }`}
                >
                  {text}
                </button>
              ))}
            </div>
          </div>
          {scope === 'group' && (
            <div>
              <div className={`mb-1.5 ${label}`}>主机组</div>
              <select value={groupId} onChange={(e) => setGroupId(e.target.value)} className={input}>
                <option value="">默认组</option>
                {groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
              </select>
            </div>
          )}
          {scope === 'host' && (
            <div>
              <div className={`mb-1.5 ${label}`}>主机</div>
              <select value={hostId} onChange={(e) => setHostId(e.target.value)} className={input}>
                <option value="">使用全局配置</option>
                {hosts.map((host) => <option key={host.id} value={host.id}>{host.name || host.id}</option>)}
              </select>
            </div>
          )}
          <div>
            <div className={`mb-1.5 ${label}`}>工具名称 *</div>
            <input value={toolName} onChange={(e) => setToolName(e.target.value)} placeholder="例如 bash、web_fetch" className={input} />
          </div>
          <div>
            <div className={`mb-1.5 ${label}`}>参数（JSON）</div>
            <textarea
              value={paramsText}
              onChange={(e) => setParamsText(e.target.value)}
              placeholder='例如 {"command": "cat /etc/shadow"}'
              rows={4}
              className={`${input} font-mono`}
            />
          </div>
          <div>
            <div className={`mb-1.5 ${label}`}>意图（可选）</div>
            <input value={intent} onChange={(e) => setIntent(e.target.value)} placeholder="本轮用户意图，用于 Watcher 轨迹研判" className={input} />
          </div>
          <label className="flex items-center gap-2 text-xs text-text-secondary">
            <input type="checkbox" checked={includeWatcher} onChange={(e) => setIncludeWatcher(e.target.checked)} />
            包含 Watcher LLM 研判（会消耗模型额度）
          </label>
          <Btn variant="solid" onClick={() => run.mutate()} disabled={run.isPending} className="w-full">
            {run.isPending ? '试运行中…' : '开始试运行'}
          </Btn>
        </div>

        <div className="min-w-0 space-y-4">
          {!result && (
            <div className="flex min-h-[240px] items-center justify-center rounded-lg border border-dashed border-border text-sm text-text-muted">
              填写左侧参数后开始试运行，这里会展示每一层的判定与最终策略。
            </div>
          )}
          {result && (
            <>
              <FinalBanner result={result} />

              <div className="rounded-lg border border-border bg-card p-4">
                <div className="mb-2 text-xs font-semibold text-text">试运行输入</div>
                <div className="space-y-1 text-xs leading-5 text-text-secondary">
                  <p>主机/作用域：{result.input.host_id}</p>
                  <p>工具：{result.input.tool_name}</p>
                  <p className="break-all">参数：{result.input.args_text || '（空）'}</p>
                </div>
              </div>

              <div className="rounded-lg border border-border bg-card p-4">
                <div className="mb-2 text-xs font-semibold text-text">有效配置</div>
                <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs leading-5 text-text-secondary md:grid-cols-3">
                  <p>主机组：{result.effective_config.group_name || '（默认/全局）'}</p>
                  <p>DLP：{result.effective_config.dlp_enabled ? '开启' : '关闭'}</p>
                  <p>Watcher：{result.effective_config.watcher?.enabled ? '启用' : '停用'}{result.effective_config.watcher?.model ? ` · ${result.effective_config.watcher.model}` : ''}</p>
                  <p>生效规则：{(result.effective_config.active_rules || []).length} 条</p>
                  <p>影子规则：{(result.effective_config.shadow_rules || []).length} 条</p>
                </div>
                {(result.effective_config.active_rules || []).length > 0 && (
                  <details className="mt-2">
                    <summary className="cursor-pointer text-[13px] text-text-muted hover:text-accent">查看生效规则清单</summary>
                    <div className="mt-2 max-h-48 space-y-1 overflow-y-auto">
                      {(result.effective_config.active_rules || []).map((rule) => (
                        <p key={rule.id} className="break-all font-mono text-[13px] leading-5 text-text-secondary">
                          {rule.pattern} <span className="text-text-muted">({rule.action} · {rule.source}{rule.version != null ? ` v${rule.version}` : ''})</span>
                        </p>
                      ))}
                    </div>
                  </details>
                )}
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                {result.layers.map((layer) => <LayerCard key={layer.stage} layer={layer} />)}
              </div>

              <div className={`rounded-lg border px-4 py-3 text-xs leading-5 ${result.self_learning.eligible ? 'border-accent/30 bg-accent-soft/40 text-accent' : 'border-border bg-surface-1 text-text-secondary'}`}>
                <span className="font-semibold">规则自学习：</span>{result.self_learning.note}
                {result.self_learning.suggested_pattern && (
                  <code className="ml-2 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[13px]">{result.self_learning.suggested_pattern}</code>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
