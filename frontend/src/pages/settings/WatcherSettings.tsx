import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Btn from '../../components/Btn'
import Icon from '../../components/Icon'
import QueryError from '../../components/QueryError'
import { getConfig, listModelProviders, putSystemConfig } from '../../lib/api'
import { toast } from '../../lib/toast-store'
import type { DlpView as DlpConfig, OpsView as OpsConfig, PolicyView as PolicyConfig, WatcherView as WatcherConfig } from '../../lib/api-generated'
import type { ProviderView as ModelProvider } from '../../lib/api-generated'
import { Field } from './shared'

const watcherDefaults: WatcherConfig = {
  enabled: true,
  baseUrl: '',
  apiKey: '',
  apiFormat: 'openai',
  model: '',
  concurrency: 5,
  fallback_models: [],
}

function fallbackLabel(reference: string, providers: ModelProvider[]) {
  const separator = reference.indexOf('::')
  if (separator < 0) return reference
  const providerId = reference.slice(0, separator)
  const modelId = reference.slice(separator + 2)
  const provider = providers.find((item) => item.id === providerId)
  return `${modelId}（${provider?.name || providerId}）`
}

export default function WatcherSettings() {
  const queryClient = useQueryClient()
  const { data, isError: configError, refetch: refetchConfig } = useQuery({ queryKey: ['system-config'], queryFn: getConfig })
  const { data: providerData, isError: providerError, refetch: refetchProviders } = useQuery({
    queryKey: ['model-providers'],
    queryFn: listModelProviders,
    staleTime: 30_000,
  })
  const [watcher, setWatcher] = useState<WatcherConfig>(watcherDefaults)
  const [policy, setPolicy] = useState<PolicyConfig | null>(null)
  const [dlp, setDlp] = useState<DlpConfig | null>(null)
  const [ops, setOps] = useState<OpsConfig | null>(null)
  const [notice, setNotice] = useState<{ text: string; error: boolean }>({ text: '', error: false })
  const [modelOpen, setModelOpen] = useState(false)
  const [fallbackInput, setFallbackInput] = useState('')
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const watcherLimits = data?.watcherLimits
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
    if (!data || !policy || !dlp || !ops) return
    try {
      const watcherPayload = { ...watcher }
      delete watcherPayload.provider
      await putSystemConfig({ version: data.version, watcher: watcherPayload, policy, dlp, ops })
      setNotice({ text: '防护设置已保存', error: false })
      await queryClient.invalidateQueries({ queryKey: ['system-config'] })
    } catch (error) {
      setNotice({
        text: error instanceof Error ? error.message : '保存失败，请稍后重试',
        error: true,
      })
      await queryClient.invalidateQueries({ queryKey: ['system-config'] })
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
    // 手动输入裸模型名时按模型池消歧：唯一命中的落为 provider_id::model_id 引用，
    // 多服务重名直接拒绝，避免后端无法解析、运行时被静默跳过。
    if (!trimmed.includes('::') && modelPool.length > 0) {
      const matches = modelPool.filter((option) => option.id === trimmed)
      if (matches.length > 1) {
        toast(`模型「${trimmed}」存在于多个模型服务，请从下拉列表选择`, 'error')
        return
      }
      if (matches.length === 1) {
        setWatcherField('fallback_models', [...current, `${matches[0].provider_id}::${matches[0].id}`])
        return
      }
    }
    setWatcherField('fallback_models', [...current, trimmed])
  }

  const removeFallback = (name: string) => {
    setWatcherField('fallback_models', (watcher.fallback_models || []).filter((item) => item !== name))
  }

  return (
    <div className="space-y-10">
      {(configError || providerError) && (
        <QueryError
          message="防护配置未完整加载，已停止保存以免覆盖真实设置。"
          retry={() => { void refetchConfig(); void refetchProviders() }}
        />
      )}
      <section>
        <div className="mb-4 border-b border-border pb-3">
          <h3 className="text-sm font-semibold text-text">基础防护</h3>
          <p className="mt-1 text-xs leading-5 text-text-muted">规则与 Skill 契约先做确定性检查；只有需要理解上下文时才交给 Watcher。Watcher 不可用或判断失败时，系统默认拒绝并进入复核。</p>
        </div>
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
                        <div className="px-3 py-1 text-[12px] font-semibold uppercase tracking-wide text-text-muted">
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
                    <div className="px-3 py-4 text-center text-[13px] leading-5 text-text-muted">
                      模型池为空——请先到「连接 → 模型服务」页拉取模型。
                    </div>
                  )}
                </div>
              )}
            </div>
            <p className="mt-1 text-[12px] leading-4 text-text-muted">从模型池中选择，服务（地址/密钥）随所选模型自动生效；也可手动输入模型 ID（使用当前服务调用）。</p>
          </Field>
          {policy && (
            <Field label="自动放行的最高风险等级">
              <select value={policy.maxAutoAllowSeverity} onChange={(event) => setPolicy({ ...policy, maxAutoAllowSeverity: event.target.value as PolicyConfig['maxAutoAllowSeverity'] })} className="field">
                <option value="low">低危（最严格）</option>
                <option value="medium">中危（推荐）</option>
                <option value="high">高危</option>
                <option value="critical">严重（不建议）</option>
              </select>
              <p className="mt-1 text-[12px] leading-4 text-text-muted">这里是系统阈值；审计记录中的“低危 / 中危”等是每次调用的判定结果。高于此等级的放行建议会被策略收紧为阻断。</p>
            </Field>
          )}
          {dlp && (
            <Field label="敏感数据流保护">
              <select value={dlp.enabled ? 'on' : 'off'} onChange={(event) => setDlp({ ...dlp, enabled: event.target.value === 'on' })} className="field">
                <option value="on">启用（推荐）</option>
                <option value="off">停用</option>
              </select>
              <p className="mt-1 text-[12px] leading-4 text-text-muted">识别跨工具、跨步骤的数据读取与外发风险，独立于 Watcher 模型运行。</p>
            </Field>
          )}
          {advancedOpen && <>
            <Field label="备用模型（降级顺序，最多 5 个）">
            <div className="space-y-2">
              {(watcher.fallback_models || []).length ? (
                <div className="flex flex-wrap gap-1.5">
                  {watcher.fallback_models!.map((name) => (
                    <span key={name} className="inline-flex items-center gap-1 rounded bg-surface-1 px-2 py-0.5 font-mono text-[13px] text-text-secondary">
                      {fallbackLabel(name, providers)}
                      <button type="button" onClick={() => removeFallback(name)} className="text-text-muted hover:text-danger" aria-label={`移除 ${name}`}>
                        <Icon name="close" size={10} />
                      </button>
                    </span>
                  ))}
                </div>
              ) : (
                <p className="text-[13px] text-text-muted">未配置备用模型——主模型失败/超时时直接 fail-safe 拒绝。</p>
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
                    .map((option) => ({ ...option, reference: `${option.provider_id}::${option.id}` }))
                    .filter((option) => !(option.provider_id === watcher.provider_id && option.id === watcher.model) && !(watcher.fallback_models || []).includes(option.reference))
                    .map((option) => (
                      <option key={option.reference} value={option.reference}>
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
              <p className="text-[12px] leading-4 text-text-muted">备用模型可从任意模型服务中选择，运行时按模型自动切换到对应服务的地址与密钥；主模型失败/超时/解析失败时按顺序尝试。</p>
            </div>
            </Field>
            <Field label="并发数">
              <input type="number" min={concurrencyLimits?.min ?? 1} max={concurrencyLimits?.max ?? 20} value={watcher.concurrency} onChange={(event) => setWatcherField('concurrency', Number(event.target.value))} className="field" />
            </Field>
          </>}
        </div>
        <div className="mt-5 flex min-h-[46px] items-center justify-between rounded-md border border-border bg-card px-3.5">
          <div><div className="text-xs font-medium text-text">启用 Watcher</div><div className="mt-0.5 text-[13px] text-text-muted">{watcher.enabled ? '语义研判已启用' : '语义研判已停用'}</div></div>
          <button type="button" role="switch" aria-checked={watcher.enabled} onClick={() => setWatcherField('enabled', !watcher.enabled)} className={`relative h-5 w-9 rounded-full transition-colors focus:outline-none focus:ring-2 focus:ring-primary/20 ${watcher.enabled ? 'bg-primary' : 'bg-border-strong'}`}>
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${watcher.enabled ? 'translate-x-[18px]' : 'translate-x-0.5'}`} />
          </button>
        </div>
        {!watcher.provider_id && (
          <div className="mt-3 rounded-md border border-warning/30 bg-warning-light/50 px-3 py-2 text-[13px] leading-5 text-signal-amber">
            尚未关联模型服务（从模型池选择模型后自动关联），Watcher 无法研判。请先在「连接 → 模型服务」页创建服务并拉取模型。
          </div>
        )}
      </section>

      <button type="button" onClick={() => setAdvancedOpen((current) => !current)} aria-expanded={advancedOpen} className="flex w-full items-center justify-between border-y border-border py-3 text-left text-xs font-semibold text-text-secondary transition-colors hover:text-primary">
          <span><span className="text-text">高级设置</span><span className="ml-2 font-normal text-text-muted">低置信度处理与会话连续性</span></span>
        <Icon name="chevron-down" size={14} className={`transition-transform ${advancedOpen ? 'rotate-180' : ''}`} />
      </button>

      {advancedOpen && <section>
        <h3 className="mb-4 border-b border-border pb-3 text-sm font-semibold text-text">失效保护与复核</h3>
        {policy && dlp && ops && (
          <>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="最低自动放行置信度">
                <input type="number" min={0} max={1} step={0.05} value={policy.minAllowConfidence} onChange={(event) => setPolicy({ ...policy, minAllowConfidence: Number(event.target.value) })} className="field" />
                <p className="mt-1 text-[12px] leading-4 text-text-muted">低于门槛的放行建议会被安全阻断；Watcher 失效固定按 critical 复核，无需单独配置。</p>
              </Field>
            </div>
            <div className="mt-6">
              <div className="mb-4 flex min-h-[46px] items-center justify-between rounded-md border border-border bg-card px-3.5">
                <div><div className="text-xs font-medium text-text">会话连续性参考</div><div className="mt-0.5 text-[13px] text-text-muted">相同操作曾被允许时，仅把这一事实交给 Watcher 参考；每次调用仍独立研判。</div></div>
                <button type="button" role="switch" aria-checked={ops.sessionAllow === true} onClick={() => setOps({ ...ops, sessionAllow: !(ops.sessionAllow === true) })} className={`relative h-5 w-9 rounded-full transition-colors ${ops.sessionAllow === true ? 'bg-primary' : 'bg-border-strong'}`}>
                  <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${ops.sessionAllow === true ? 'translate-x-[18px]' : 'translate-x-0.5'}`} />
                </button>
              </div>
            </div>
          </>
        )}
      </section>}

      <div className="flex items-center border-t border-border pt-5">
        <Btn variant="solid" onClick={save} disabled={watcher.enabled && !watcher.provider_id}>保存防护设置</Btn>
        <span className={`ml-3 text-xs ${notice.error ? 'text-danger' : 'text-text-muted'}`}>
          {notice.text || '主机组默认继承此处设置'}
        </span>
      </div>
    </div>
  )
}
