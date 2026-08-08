import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Btn from '../../components/Btn'
import Icon from '../../components/Icon'
import { getConfig, getWatcherDiagnostics, listModelProviders, putSystemConfig } from '../../lib/api'
import type { DlpConfig, ModelProvider, OpsConfig, PolicyConfig, WatcherConfig } from '../../lib/types'
import { DiagnosticsList, Field } from './shared'

const watcherDefaults: WatcherConfig = {
  enabled: true,
  baseUrl: '',
  apiKey: '',
  apiFormat: 'openai',
  model: '',
  concurrency: 5,
  timeout: 10,
  fallback_models: [],
}

export default function WatcherSettings() {
  const queryClient = useQueryClient()
  const { data } = useQuery({ queryKey: ['system-config'], queryFn: getConfig })
  const { data: providerData } = useQuery({
    queryKey: ['model-providers'],
    queryFn: listModelProviders,
    refetchInterval: 5000,
  })
  const { data: diagnostics } = useQuery({
    queryKey: ['watcher-diagnostics'],
    queryFn: () => getWatcherDiagnostics(50),
    refetchInterval: 5000,
  })
  const [watcher, setWatcher] = useState<WatcherConfig>(watcherDefaults)
  const [policy, setPolicy] = useState<PolicyConfig | null>(null)
  const [dlp, setDlp] = useState<DlpConfig | null>(null)
  const [ops, setOps] = useState<OpsConfig | null>(null)
  const [notice, setNotice] = useState<{ text: string; error: boolean }>({ text: '', error: false })
  const [modelOpen, setModelOpen] = useState(false)
  const [fallbackInput, setFallbackInput] = useState('')
  const watcherLimits = data?.watcherLimits
  const timeoutLimits = watcherLimits?.timeout
  const concurrencyLimits = watcherLimits?.concurrency
  const providers: ModelProvider[] = providerData?.providers || []
  const boundProvider = providers.find((item) => item.id === watcher.provider_id)
  // 模型池 = 所有模型服务的模型合集；备用模型可从任意服务选择（运行时按模型切换服务）。
  const modelPool = providers.flatMap((provider) =>
    provider.models.map((model) => ({
      ...model,
      provider_id: provider.id,
      provider_name: provider.name,
    })),
  )

  useEffect(() => {
    if (!data) return
    setWatcher({ ...watcherDefaults, ...data.watcher })
    setPolicy(data.policy)
    setDlp(data.dlp)
    setOps(data.ops)
  }, [data])

  const setWatcherField = <K extends keyof WatcherConfig>(key: K, value: WatcherConfig[K]) => {
    setWatcher((current) => ({ ...current, [key]: value }))
  }

  const save = async () => {
    if (!policy || !dlp || !ops) return
    try {
      await putSystemConfig({ watcher, policy, dlp, ops })
      setNotice({ text: 'Watcher 与策略配置已保存', error: false })
      await queryClient.invalidateQueries({ queryKey: ['system-config'] })
    } catch (error) {
      setNotice({
        text: error instanceof Error ? error.message : '保存失败，请稍后重试',
        error: true,
      })
    }
  }

  const toggleModels = () => {
    setModelOpen((current) => !current)
  }

  const addFallback = (name: string) => {
    const trimmed = name.trim()
    if (!trimmed) return
    const current = watcher.fallback_models || []
    if (trimmed === watcher.model || current.includes(trimmed) || current.length >= 5) return
    setWatcherField('fallback_models', [...current, trimmed])
  }

  const removeFallback = (name: string) => {
    setWatcherField('fallback_models', (watcher.fallback_models || []).filter((item) => item !== name))
  }

  return (
    <div className="space-y-10">
      <section>
        <h3 className="mb-4 border-b border-border pb-3 text-sm font-semibold text-text">Watcher 服务</h3>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Watcher 模型">
            <div className="relative" onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setModelOpen(false)
            }}>
              <input
                value={watcher.model}
                onChange={(event) => setWatcherField('model', event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'ArrowDown' && !modelOpen) toggleModels()
                  if (event.key === 'Escape') setModelOpen(false)
                }}
                className="field pr-10"
                aria-label="Watcher 模型"
                aria-expanded={modelOpen}
                aria-controls="watcher-model-options"
                autoComplete="off"
                placeholder={boundProvider ? `来自 ${boundProvider.name}` : '从模型池中选择或手动输入'}
              />
              <button
                type="button"
                onClick={() => toggleModels()}
                className="absolute right-px top-px flex h-9 w-9 items-center justify-center rounded-r-[5px] text-text-muted transition-colors hover:bg-primary-pale hover:text-primary focus:outline-none focus:ring-2 focus:ring-inset focus:ring-primary/20"
                aria-label={modelOpen ? '收起模型列表' : '展开模型列表'}
                aria-expanded={modelOpen}
              >
                <Icon name="chevron-down" size={14} className={`transition-transform ${modelOpen ? 'rotate-180' : ''}`} />
              </button>
              {modelOpen && (
                <div id="watcher-model-options" role="listbox" className="absolute z-30 mt-1 max-h-64 w-full overflow-y-auto rounded-md border border-border bg-card py-1 shadow-lg">
                  {providers.map((provider) => (
                    provider.models.length > 0 && (
                      <div key={provider.id}>
                        <div className="px-3 py-1 text-[10px] font-semibold uppercase tracking-wide text-text-muted">
                          {provider.name}{provider.enabled ? '' : '（已停用）'}
                        </div>
                        {provider.models.map((option) => (
                          <button
                            type="button"
                            role="option"
                            aria-selected={watcher.model === option.id && watcher.provider_id === provider.id}
                            key={option.id}
                            onClick={() => {
                              setWatcherField('provider_id', provider.id)
                              setWatcherField('model', option.id)
                              setModelOpen(false)
                            }}
                            className={`flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-xs hover:bg-primary-pale ${watcher.model === option.id && watcher.provider_id === provider.id ? 'text-primary' : 'text-text-secondary'}`}
                          >
                            <span className="min-w-0 truncate font-mono">{option.id}</span>
                            {watcher.model === option.id && watcher.provider_id === provider.id && <Icon name="check" size={12} className="shrink-0" />}
                          </button>
                        ))}
                      </div>
                    )
                  ))}
                  {providers.every((provider) => provider.models.length === 0) && (
                    <div className="px-3 py-4 text-center text-[11px] leading-5 text-text-muted">
                      模型池为空——请先到「监管 → 模型服务」页拉取模型。
                    </div>
                  )}
                </div>
              )}
            </div>
            <p className="mt-1 text-[10px] leading-4 text-text-muted">从模型池中选择，服务（地址/密钥）随所选模型自动生效；也可手动输入模型 ID（使用当前服务调用）。</p>
          </Field>
          <Field label="备用模型（降级顺序，最多 5 个）">
            <div className="space-y-2">
              {(watcher.fallback_models || []).length ? (
                <div className="flex flex-wrap gap-1.5">
                  {watcher.fallback_models!.map((name) => (
                    <span key={name} className="inline-flex items-center gap-1 rounded bg-surface-1 px-2 py-0.5 font-mono text-[11px] text-text-secondary">
                      {name}
                      <button type="button" onClick={() => removeFallback(name)} className="text-text-muted hover:text-danger" aria-label={`移除 ${name}`}>
                        <Icon name="close" size={10} />
                      </button>
                    </span>
                  ))}
                </div>
              ) : (
                <p className="text-[11px] text-text-muted">未配置备用模型——主模型失败/超时时直接 fail-safe 拒绝。</p>
              )}
              <div className="flex gap-2">
                <select
                  value=""
                  onChange={(event) => {
                    if (event.target.value) addFallback(event.target.value)
                  }}
                  className="field"
                  aria-label="从模型池添加备用模型"
                >
                  <option value="">从模型池添加…</option>
                  {modelPool
                    .filter((option) => option.id !== watcher.model && !(watcher.fallback_models || []).includes(option.id))
                    .map((option) => (
                      <option key={`${option.provider_id}:${option.id}`} value={option.id}>
                        {option.id}（{option.provider_name}）
                      </option>
                    ))}
                </select>
                <input
                  value={fallbackInput}
                  onChange={(event) => setFallbackInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      addFallback(fallbackInput)
                      setFallbackInput('')
                    }
                  }}
                  onBlur={() => {
                    if (fallbackInput.trim()) {
                      addFallback(fallbackInput)
                      setFallbackInput('')
                    }
                  }}
                  className="field font-mono"
                  placeholder="或手动输入，回车添加"
                />
              </div>
              <p className="text-[10px] leading-4 text-text-muted">备用模型可从任意模型服务中选择，运行时按模型自动切换到对应服务的地址与密钥；主模型失败/超时/解析失败时按顺序尝试。</p>
            </div>
          </Field>
          <Field label="并发数">
            <input type="number" min={concurrencyLimits?.min ?? 1} max={concurrencyLimits?.max ?? 20} value={watcher.concurrency} onChange={(event) => setWatcherField('concurrency', Number(event.target.value))} className="field" />
          </Field>
          <Field label="自动研判超时（秒）">
            <input type="number" min={timeoutLimits?.min ?? 1} max={timeoutLimits?.max ?? 60} value={watcher.timeout ?? timeoutLimits?.default ?? 10} onChange={(event) => setWatcherField('timeout', Number(event.target.value))} className="field" />
            <p className="mt-1 text-[10px] leading-4 text-text-muted">试运行/诊断按完整设置值执行；在线审批中实际预算 = min(设置值, Pointer 剩余时间 − 1s, 600s)，默认 300s（5 分钟）。</p>
          </Field>
        </div>
        <div className="mt-5 flex min-h-[46px] items-center justify-between rounded-md border border-border bg-card px-3.5">
          <div><div className="text-xs font-medium text-text">启用 Watcher</div><div className="mt-0.5 text-[11px] text-text-muted">{watcher.enabled ? '语义研判已启用' : '语义研判已停用'}</div></div>
          <button type="button" role="switch" aria-checked={watcher.enabled} onClick={() => setWatcherField('enabled', !watcher.enabled)} className={`relative h-5 w-9 rounded-full transition-colors focus:outline-none focus:ring-2 focus:ring-primary/20 ${watcher.enabled ? 'bg-primary' : 'bg-border-strong'}`}>
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${watcher.enabled ? 'translate-x-[18px]' : 'translate-x-0.5'}`} />
          </button>
        </div>
        {!watcher.provider_id && (
          <div className="mt-3 rounded-md border border-warning/30 bg-warning-light/50 px-3 py-2 text-[11px] leading-5 text-signal-amber">
            尚未关联模型服务（从模型池选择模型后自动关联），Watcher 无法研判。请先在「监管 → 模型服务」页创建服务并拉取模型。
          </div>
        )}
      </section>

      <section>
        <h3 className="mb-4 border-b border-border pb-3 text-sm font-semibold text-text">失效保护与数据流</h3>
        {policy && dlp && ops && (
          <>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Watcher 失败时复核优先级">
                <select value={policy.fallbackPriority ?? 'critical'} onChange={(event) => setPolicy({ ...policy, fallbackPriority: event.target.value as 'none' | 'routine' | 'urgent' | 'critical' })} className="field">
                  <option value="critical">critical（即时 on-call）</option>
                  <option value="urgent">urgent（1h 内）</option>
                  <option value="routine">routine（24h 内）</option>
                  <option value="none">none（不复核）</option>
                </select>
              </Field>
              <Field label="最低自动放行置信度">
                <input type="number" min={0} max={1} step={0.05} value={policy.minAllowConfidence} onChange={(event) => setPolicy({ ...policy, minAllowConfidence: Number(event.target.value) })} className="field" />
              </Field>
              <Field label="极低置信底线（低于此值拒绝）">
                <input type="number" min={0} max={1} step={0.05} value={policy.lowConfidenceFloor ?? 0.4} onChange={(event) => setPolicy({ ...policy, lowConfidenceFloor: Number(event.target.value) })} className="field" />
              </Field>
              <Field label="中低置信放行的复核优先级">
                <select value={policy.lowConfidenceAllowPriority ?? 'urgent'} onChange={(event) => setPolicy({ ...policy, lowConfidenceAllowPriority: event.target.value as 'none' | 'routine' | 'urgent' | 'critical' })} className="field">
                  <option value="urgent">urgent（1h 内）</option>
                  <option value="routine">routine（24h 内）</option>
                  <option value="critical">critical（即时）</option>
                  <option value="none">none（不复核）</option>
                </select>
              </Field>
              <Field label="低置信拒绝的复核优先级">
                <select value={policy.lowConfidenceDenyPriority ?? 'urgent'} onChange={(event) => setPolicy({ ...policy, lowConfidenceDenyPriority: event.target.value as 'none' | 'routine' | 'urgent' | 'critical' })} className="field">
                  <option value="urgent">urgent（1h 内）</option>
                  <option value="routine">routine（24h 内）</option>
                  <option value="critical">critical（即时）</option>
                  <option value="none">none（不复核）</option>
                </select>
              </Field>
              <Field label="高严重度 deny 的最低复核优先级">
                <select value={policy.minDenyHighSeverityPriority ?? 'urgent'} onChange={(event) => setPolicy({ ...policy, minDenyHighSeverityPriority: event.target.value as 'none' | 'routine' | 'urgent' | 'critical' })} className="field">
                  <option value="urgent">urgent（1h 内）</option>
                  <option value="routine">routine（24h 内）</option>
                  <option value="critical">critical（即时）</option>
                  <option value="none">none（不复核）</option>
                </select>
              </Field>
              <Field label="数据流保护">
                <select value={dlp.enabled ? 'on' : 'off'} onChange={(event) => setDlp({ ...dlp, enabled: event.target.value === 'on' })} className="field">
                  <option value="on">启用</option>
                  <option value="off">停用</option>
                </select>
              </Field>
            </div>
            <div className="mt-6">
              <div className="mb-4 flex min-h-[46px] items-center justify-between rounded-md border border-border bg-card px-3.5">
                <div><div className="text-xs font-medium text-text">会话级免审（v2 参考信号）</div><div className="mt-0.5 text-[11px] text-text-muted">命中后不再直接放行，仅作为 PreContext 参考信号交给 Watcher Agent 独立研判。</div></div>
                <button type="button" role="switch" aria-checked={ops.sessionAllow === true} onClick={() => setOps({ ...ops, sessionAllow: !(ops.sessionAllow === true) })} className={`relative h-5 w-9 rounded-full transition-colors ${ops.sessionAllow === true ? 'bg-primary' : 'bg-border-strong'}`}>
                  <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${ops.sessionAllow === true ? 'translate-x-[18px]' : 'translate-x-0.5'}`} />
                </button>
              </div>
              <div className="mb-2 flex items-center justify-between gap-3">
                <div>
                  <div className="text-xs font-semibold text-text">免审白名单</div>
                  <div className="mt-0.5 text-[11px] text-text-muted">确定性规则/合约/DLP 全部放行后，命中「工具 + 参数正则」的操作自动放行（不豁免安全门，记录审计）。</div>
                </div>
                <button type="button" onClick={() => setOps({ ...ops, allowlist: [...(ops.allowlist || []), { tool: '*', pattern: '', reason: '' }] })} className="shrink-0 rounded-md border border-border px-2.5 py-1.5 text-xs text-text-secondary hover:border-primary hover:text-primary">添加条目</button>
              </div>
              {ops.allowlist?.length ? (
                <div className="space-y-2">
                  {ops.allowlist.map((entry, index) => (
                    <div key={index} className="grid gap-2 rounded-md border border-border bg-card p-3 md:grid-cols-[140px_1fr_1fr_auto]">
                      <input value={entry.tool} onChange={(event) => {
                        const next = [...(ops.allowlist || [])]
                        next[index] = { ...next[index], tool: event.target.value }
                        setOps({ ...ops, allowlist: next })
                      }} className="field" placeholder="工具名或 *" />
                      <input value={entry.pattern} onChange={(event) => {
                        const next = [...(ops.allowlist || [])]
                        next[index] = { ...next[index], pattern: event.target.value }
                        setOps({ ...ops, allowlist: next })
                      }} className="field font-mono" placeholder="参数正则，如 ls\\b" />
                      <input value={entry.reason} onChange={(event) => {
                        const next = [...(ops.allowlist || [])]
                        next[index] = { ...next[index], reason: event.target.value }
                        setOps({ ...ops, allowlist: next })
                      }} className="field" placeholder="原因（写入审计）" />
                      <button type="button" onClick={() => setOps({ ...ops, allowlist: ops.allowlist!.filter((_, i) => i !== index) })} className="rounded border border-border px-2.5 py-1.5 text-xs text-text-secondary hover:border-danger hover:text-danger">移除</button>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="rounded-md border border-dashed border-border px-4 py-5 text-center text-[11px] text-text-muted">未配置白名单——所有放行都需要人工或 Watcher 判断。</div>
              )}
            </div>
          </>
        )}
      </section>

      <section aria-labelledby="watcher-diagnostics-title">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 id="watcher-diagnostics-title" className="text-sm font-semibold text-text">Watcher 诊断</h3>
            <p className="mt-1 text-xs text-text-muted">最近 50 次调用：实际模型、耗时预算、降级原因与脱敏后的发送字段（进程内缓冲，不落库）。</p>
          </div>
          <span className="shrink-0 rounded bg-surface-1 px-2 py-1 text-[11px] text-text-muted">{diagnostics?.count ?? 0} 条</span>
        </div>
        <DiagnosticsList entries={diagnostics?.entries || []} />
      </section>

      <div className="flex items-center border-t border-border pt-5">
        <Btn variant="solid" onClick={save} disabled={!watcher.provider_id}>保存 Watcher 与策略</Btn>
        <span className={`ml-3 text-xs ${notice.error ? 'text-danger' : 'text-text-muted'}`}>
          {notice.text || `当前配置版本 ${data?.version || 1}；主机组继承此处的 Watcher 设置`}
        </span>
      </div>
    </div>
  )
}
