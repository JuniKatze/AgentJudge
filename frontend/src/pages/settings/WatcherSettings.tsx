import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Btn from '../../components/Btn'
import Icon from '../../components/Icon'
import { getConfig, getWatcherDiagnostics, listWatcherModels, putSystemConfig, testConnection } from '../../lib/api'
import type { DlpConfig, OpsConfig, PolicyConfig, WatcherConfig } from '../../lib/types'
import { DiagnosticsList, Field } from './shared'

const watcherDefaults: WatcherConfig = {
  enabled: true,
  baseUrl: '',
  apiKey: '',
  apiFormat: 'openai',
  model: '',
  concurrency: 4,
  timeout: 10,
  fallback_models: [],
}

export default function WatcherSettings() {
  const queryClient = useQueryClient()
  const { data } = useQuery({ queryKey: ['system-config'], queryFn: getConfig })
  const { data: diagnostics } = useQuery({
    queryKey: ['watcher-diagnostics'],
    queryFn: () => getWatcherDiagnostics(50),
    refetchInterval: 5000,
  })
  const [watcher, setWatcher] = useState<WatcherConfig>(watcherDefaults)
  const [policy, setPolicy] = useState<PolicyConfig | null>(null)
  const [dlp, setDlp] = useState<DlpConfig | null>(null)
  const [ops, setOps] = useState<OpsConfig | null>(null)
  const [notice, setNotice] = useState('')
  const [connectionState, setConnectionState] = useState<'idle' | 'testing' | 'ok' | 'error'>('idle')
  const [connectionError, setConnectionError] = useState('')
  const [modelOpen, setModelOpen] = useState(false)
  const [modelLoading, setModelLoading] = useState(false)
  const [modelError, setModelError] = useState('')
  const [modelOptions, setModelOptions] = useState<Array<{ id: string; name: string }>>([])
  const modelRequest = useRef(0)

  useEffect(() => {
    if (!data) return
    setWatcher({ ...watcherDefaults, ...data.watcher })
    setPolicy(data.policy)
    setDlp(data.dlp)
    setOps(data.ops)
  }, [data])

  const setWatcherField = <K extends keyof WatcherConfig>(key: K, value: WatcherConfig[K]) => {
    setWatcher((current) => ({ ...current, [key]: value }))
    if (key !== 'enabled' && key !== 'concurrency' && key !== 'timeout') {
      setConnectionState('idle')
      setConnectionError('')
    }
  }

  const save = async () => {
    if (!policy || !dlp || !ops) return
    await putSystemConfig({ watcher, policy, dlp, ops })
    setNotice('Watcher 与策略配置已保存')
    await queryClient.invalidateQueries({ queryKey: ['system-config'] })
  }

  const test = async () => {
    setConnectionState('testing')
    setConnectionError('')
    try {
      const result = await testConnection(watcher)
      setConnectionState(result.ok ? 'ok' : 'error')
      setConnectionError(result.ok ? '' : result.error || '连接失败')
    } catch (error) {
      setConnectionState('error')
      setConnectionError(error instanceof Error ? error.message : '连接失败')
    }
  }

  const toggleModels = async () => {
    if (modelOpen) {
      setModelOpen(false)
      return
    }
    setModelOpen(true)
    setModelLoading(true)
    setModelError('')
    const requestId = ++modelRequest.current
    try {
      const result = await listWatcherModels(watcher)
      if (requestId !== modelRequest.current) return
      setModelOptions(result.models || [])
      if (!result.ok) setModelError(result.error || '模型列表获取失败')
    } catch (error) {
      if (requestId !== modelRequest.current) return
      setModelOptions([])
      setModelError(error instanceof Error ? error.message : '模型列表获取失败')
    } finally {
      if (requestId === modelRequest.current) setModelLoading(false)
    }
  }

  return (
    <div className="space-y-10">
      <section>
        <h3 className="mb-4 border-b border-border pb-3 text-sm font-semibold text-text">Watcher 服务</h3>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="API 地址">
            <input value={watcher.baseUrl} onChange={(event) => setWatcherField('baseUrl', event.target.value)} className="field" placeholder="https://api.example.com/v1" />
          </Field>
          <Field label="API 格式">
            <select value={watcher.apiFormat} onChange={(event) => setWatcherField('apiFormat', event.target.value)} className="field">
              <option value="openai">OpenAI compatible</option>
              <option value="anthropic">Anthropic</option>
            </select>
          </Field>
          <Field label="模型">
            <div className="relative" onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setModelOpen(false)
            }}>
              <input
                value={watcher.model}
                onChange={(event) => setWatcherField('model', event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'ArrowDown' && !modelOpen) void toggleModels()
                  if (event.key === 'Escape') setModelOpen(false)
                }}
                className="field pr-10"
                aria-label="Watcher 模型"
                aria-expanded={modelOpen}
                aria-controls="watcher-model-options"
                autoComplete="off"
              />
              <button
                type="button"
                onClick={() => void toggleModels()}
                className="absolute right-px top-px flex h-9 w-9 items-center justify-center rounded-r-[5px] text-text-muted transition-colors hover:bg-primary-pale hover:text-primary focus:outline-none focus:ring-2 focus:ring-inset focus:ring-primary/20"
                aria-label={modelOpen ? '收起模型列表' : '获取并展开模型列表'}
                aria-expanded={modelOpen}
              >
                <Icon name={modelLoading ? 'refresh' : 'chevron-down'} size={14} className={modelLoading ? 'animate-spin' : `transition-transform ${modelOpen ? 'rotate-180' : ''}`} />
              </button>
              {modelOpen && (
                <div id="watcher-model-options" role="listbox" className="absolute z-30 mt-1 max-h-64 w-full overflow-y-auto rounded-md border border-border bg-card py-1 shadow-lg">
                  {modelLoading && <div className="px-3 py-4 text-center text-[11px] text-text-muted">正在从 Watcher 服务获取模型…</div>}
                  {!modelLoading && modelOptions.map((option) => (
                    <button
                      type="button"
                      role="option"
                      aria-selected={watcher.model === option.id}
                      key={option.id}
                      onClick={() => {
                        setWatcherField('model', option.id)
                        setModelOpen(false)
                      }}
                      className={`flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-xs hover:bg-primary-pale ${watcher.model === option.id ? 'text-primary' : 'text-text-secondary'}`}
                    >
                      <span className="min-w-0 truncate font-mono">{option.id}</span>
                      {watcher.model === option.id && <Icon name="check" size={12} className="shrink-0" />}
                    </button>
                  ))}
                  {!modelLoading && !modelError && modelOptions.length === 0 && <div className="px-3 py-4 text-center text-[11px] text-text-muted">服务没有返回可选模型，仍可手工输入</div>}
                  {!modelLoading && modelError && <div className="border-t border-border px-3 py-3 text-[11px] leading-5 text-danger">{modelError}<div className="text-text-muted">检查 API 地址和 API Key 后重试，或直接输入模型 ID。</div></div>}
                </div>
              )}
            </div>
          </Field>
          <Field label="API Key">
            <div className="relative">
              <input
                type={watcher.apiKey.includes('*') ? 'text' : 'password'}
                value={watcher.apiKey}
                onFocus={(event) => {
                  if (watcher.apiKey.includes('*')) event.currentTarget.select()
                }}
                onChange={(event) => setWatcherField('apiKey', event.target.value)}
                className="field pr-11 font-mono"
                autoComplete="new-password"
                placeholder="输入 API Key"
              />
              <button
                type="button"
                onClick={() => void test()}
                disabled={connectionState === 'testing'}
                title={connectionState === 'testing' ? '正在测试连接' : connectionState === 'ok' ? '连接正常' : connectionState === 'error' ? connectionError : '测试连接'}
                aria-label={connectionState === 'testing' ? '正在测试连接' : connectionState === 'ok' ? '连接正常，重新测试' : connectionState === 'error' ? `连接失败：${connectionError}` : '测试连接'}
                className={`absolute right-px top-px flex h-9 w-9 items-center justify-center rounded-r-[5px] border-l transition-colors focus:outline-none focus:ring-2 focus:ring-inset focus:ring-primary/20 ${connectionState === 'ok' ? 'border-success/20 bg-success-light text-success' : connectionState === 'error' ? 'border-danger/20 bg-danger-light text-danger' : 'border-border text-text-muted hover:bg-primary-pale hover:text-primary'}`}
              >
                <Icon name={connectionState === 'testing' ? 'refresh' : connectionState === 'ok' ? 'check' : connectionState === 'error' ? 'warning' : 'pulse'} size={14} className={connectionState === 'testing' ? 'animate-spin' : ''} />
              </button>
            </div>
          </Field>
          <Field label="并发数">
            <input type="number" min={1} max={64} value={watcher.concurrency} onChange={(event) => setWatcherField('concurrency', Number(event.target.value))} className="field" />
          </Field>
          <Field label="自动研判超时（秒）">
            <input type="number" min={1} max={10} value={watcher.timeout || 10} onChange={(event) => setWatcherField('timeout', Number(event.target.value))} className="field" />
          </Field>
          <Field label="备用模型（降级顺序）">
            <input
              value={(watcher.fallback_models || []).join(', ')}
              onChange={(event) => {
                const list = event.target.value.split(/[,，\n]/).map((item) => item.trim()).filter(Boolean)
                setWatcherField('fallback_models', list.slice(0, 5))
              }}
              className="field font-mono"
              placeholder="model-b, model-c"
            />
          </Field>
        </div>
        <div className="mt-5 flex min-h-[46px] items-center justify-between rounded-md border border-border bg-card px-3.5">
          <div><div className="text-xs font-medium text-text">启用 Watcher</div><div className="mt-0.5 text-[11px] text-text-muted">{watcher.enabled ? '语义研判已启用' : '语义研判已停用'}</div></div>
          <button type="button" role="switch" aria-checked={watcher.enabled} onClick={() => setWatcherField('enabled', !watcher.enabled)} className={`relative h-5 w-9 rounded-full transition-colors focus:outline-none focus:ring-2 focus:ring-primary/20 ${watcher.enabled ? 'bg-primary' : 'bg-border-strong'}`}>
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${watcher.enabled ? 'translate-x-[18px]' : 'translate-x-0.5'}`} />
          </button>
        </div>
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
            <details className="mt-4 rounded-md border border-border bg-bg-subtle px-3 py-2 text-[11px] text-text-secondary">
              <summary className="cursor-pointer font-medium text-text">兼容设置（v2 正常流程不再使用）</summary>
              <div className="mt-2 grid gap-4 md:grid-cols-3">
                <Field label="人工审批窗口（秒）">
                  <input type="number" min={15} max={300} value={ops.approvalWindowSeconds ?? 60} onChange={(event) => setOps({ ...ops, approvalWindowSeconds: Number(event.target.value) })} className="field" />
                </Field>
                <Field label="审批 SLA（秒）">
                  <input type="number" min={10} max={295} value={ops.approvalSlaSeconds ?? 45} onChange={(event) => setOps({ ...ops, approvalSlaSeconds: Number(event.target.value) })} className="field" />
                </Field>
                <Field label="无人值守宽限（秒）">
                  <input type="number" min={0} max={300} value={ops.noViewerGraceSeconds} onChange={(event) => setOps({ ...ops, noViewerGraceSeconds: Number(event.target.value) })} className="field" />
                </Field>
              </div>
            </details>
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
        <Btn variant="solid" onClick={save}>保存 Watcher 与策略</Btn>
        <span className="ml-3 text-xs text-text-muted">{notice || `当前配置版本 ${data?.version || 1}；主机组继承此处的 Watcher 设置`}</span>
      </div>
    </div>
  )
}
