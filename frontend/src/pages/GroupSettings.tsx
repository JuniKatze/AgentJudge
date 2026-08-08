import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import Btn from '../components/Btn'
import GroupManager from '../components/GroupManager'
import { getConfig, getGroups, listModelProviders, updateGroupConfig } from '../lib/api'
import type { Severity } from '../lib/types'

type OverrideMode = 'inherit' | 'on' | 'off'

export default function GroupSettings() {
  const queryClient = useQueryClient()
  const { data: groups = [] } = useQuery({ queryKey: ['groups'], queryFn: getGroups, refetchInterval: 5000 })
  const { data: systemConfig } = useQuery({ queryKey: ['system-config'], queryFn: getConfig })
  const { data: providerData } = useQuery({ queryKey: ['model-providers'], queryFn: listModelProviders })
  const providers = providerData?.providers || []
  const boundProvider = providers.find((item) => item.id === systemConfig?.watcher.provider_id)
  const [selected, setSelected] = useState('')
  const [model, setModel] = useState('')
  const [timeout, setTimeoutValue] = useState('')
  const [enabled, setEnabled] = useState<OverrideMode>('inherit')
  const [fallbackPriority, setFallbackPriority] = useState('inherit')
  const [maxSeverity, setMaxSeverity] = useState('inherit')
  const [minConfidence, setMinConfidence] = useState('')
  const [notice, setNotice] = useState<{ text: string; error: boolean }>({ text: '', error: false })
  const group = groups.find((item) => item.id === selected)
  const timeoutLimits = systemConfig?.watcherLimits?.timeout

  useEffect(() => {
    if (!selected && groups.length) setSelected(groups[0].id)
  }, [groups, selected])

  useEffect(() => {
    const cfg = group?.config as { watcher?: Record<string, unknown>; policy?: Record<string, unknown> } | undefined
    setModel(String(cfg?.watcher?.model || ''))
    setTimeoutValue(cfg?.watcher?.timeout == null ? '' : String(cfg.watcher.timeout))
    setEnabled(cfg?.watcher?.enabled == null ? 'inherit' : cfg.watcher.enabled ? 'on' : 'off')
    setFallbackPriority(cfg?.policy?.fallbackPriority == null ? 'inherit' : String(cfg.policy.fallbackPriority))
    setMaxSeverity(cfg?.policy?.maxAutoAllowSeverity == null ? 'inherit' : String(cfg.policy.maxAutoAllowSeverity))
    setMinConfidence(cfg?.policy?.minAllowConfidence == null ? '' : String(cfg.policy.minAllowConfidence))
  }, [group])

  const save = async () => {
    if (!group) return
    const next = { ...group.config }
    const watcher: Record<string, unknown> = {}
    if (enabled !== 'inherit') watcher.enabled = enabled === 'on'
    if (model.trim()) watcher.model = model.trim()
    if (timeout) watcher.timeout = Number(timeout)
    if (Object.keys(watcher).length) next.watcher = watcher
    else delete next.watcher

    const policy = {
      ...((group.config.policy as Record<string, unknown> | undefined) || {}),
    }
    delete policy.fallbackPriority
    delete policy.maxAutoAllowSeverity
    delete policy.minAllowConfidence
    if (fallbackPriority !== 'inherit') policy.fallbackPriority = fallbackPriority
    if (maxSeverity !== 'inherit') policy.maxAutoAllowSeverity = maxSeverity
    if (minConfidence) policy.minAllowConfidence = Number(minConfidence)
    if (Object.keys(policy).length) next.policy = policy
    else delete next.policy
    // 保存时清理已移除的审批员角色残留字段(approvers/approverIds)。
    delete next.approvers
    delete next.approverIds

    try {
      await updateGroupConfig(group.id, next)
      setNotice({ text: '分组设置已保存', error: false })
      await queryClient.invalidateQueries({ queryKey: ['groups'] })
    } catch (error) {
      setNotice({
        text: error instanceof Error ? error.message : '保存失败，请稍后重试',
        error: true,
      })
    }
  }

  return (
    <div className="p-5 md:p-7" data-testid="page-group-settings">
      <PageHeader title="主机组">
        管理主机分组及其 Watcher 与安全策略。
      </PageHeader>
      <div className="grid gap-8 xl:grid-cols-[320px_minmax(0,1fr)]">
        <section>
          <h3 className="mb-3 border-b border-border pb-2 text-sm font-semibold text-text">分组</h3>
          <GroupManager />
        </section>
        <section>
          <div className="mb-4 flex items-center justify-between border-b border-border pb-3">
            <h3 className="text-sm font-semibold text-text">分组策略</h3>
            <select value={selected} onChange={(event) => setSelected(event.target.value)} className="rounded-lg border border-border bg-surface-1 px-3 py-2 text-xs">
              {groups.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </div>
          {group ? (
            <div>
              <h4 className="mb-4 text-xs font-semibold text-text-secondary">审批参数覆盖</h4>
              <div className="mb-5 rounded-xl border border-blue-100 bg-blue-50/70 px-4 py-3 text-xs leading-5 text-text-secondary">
                <div className="font-medium text-text">
                  系统 API Key {systemConfig?.watcherCredential.configured ? '已配置' : '未配置'}
                </div>
                <div>
                  本组使用系统 API Key 与服务地址
                  {systemConfig?.watcher.baseUrl ? `（${systemConfig.watcher.baseUrl}）` : ''}；留空的参数继承系统值。
                </div>
              </div>
              <div className="grid gap-5 md:grid-cols-2">
              <label className="text-xs text-text-secondary">
                <span className="mb-2 block">Watcher 模型</span>
                {boundProvider ? (
                  <div>
                    <select value={model} onChange={(event) => setModel(event.target.value)} className="field">
                      <option value="">继承系统（{systemConfig?.watcher.model || '系统默认'}）</option>
                      {boundProvider.models.map((option) => (
                        <option key={option.id} value={option.id}>{option.id}</option>
                      ))}
                    </select>
                    <p className="mt-1 text-[10px] leading-4 text-text-muted">选项来自模型服务「{boundProvider.name}」（已拉取 {boundProvider.models.length} 个模型）。</p>
                  </div>
                ) : (
                  <div>
                    <input value={model} onChange={(event) => setModel(event.target.value)} className="field" placeholder={`继承：${systemConfig?.watcher.model || '系统默认'}`} />
                    <p className="mt-1 text-[10px] leading-4 text-text-muted">系统未关联模型服务，可手动输入模型 ID，或先到「监管 → 模型服务」配置。</p>
                  </div>
                )}
              </label>
              <label className="text-xs text-text-secondary">
                <span className="mb-2 block">自动研判超时（秒）</span>
                <input type="number" min={timeoutLimits?.min ?? 1} max={timeoutLimits?.max ?? 60} value={timeout} onChange={(event) => setTimeoutValue(event.target.value)} className="field" placeholder={`继承：${systemConfig?.watcher.timeout ?? timeoutLimits?.default ?? 10}`} />
                <p className="mt-1 text-[10px] leading-4 text-text-muted">在线审批中实际预算 = min(设置值, Pointer 剩余时间 − 1s, 600s)；留空继承系统值。</p>
              </label>
              <label className="text-xs text-text-secondary">
                <span className="mb-2 block">Watcher</span>
                <select value={enabled} onChange={(event) => setEnabled(event.target.value as OverrideMode)} className="field">
                  <option value="inherit">继承系统（{systemConfig?.watcher.enabled ? '启用' : '停用'}）</option>
                  <option value="on">启用</option>
                  <option value="off">停用</option>
                </select>
              </label>
              <label className="text-xs text-text-secondary">
                <span className="mb-2 block">Watcher 失败时复核优先级</span>
                <select value={fallbackPriority} onChange={(event) => setFallbackPriority(event.target.value)} className="field">
                  <option value="inherit">继承系统（{systemConfig?.policy.fallbackPriority || 'critical'}）</option>
                  <option value="critical">critical（即时 on-call）</option>
                  <option value="urgent">urgent（1h 内）</option>
                  <option value="routine">routine（24h 内）</option>
                  <option value="none">none（不复核）</option>
                </select>
              </label>
              <label className="text-xs text-text-secondary">
                <span className="mb-2 block">自动放行最高风险级别</span>
                <select value={maxSeverity} onChange={(event) => setMaxSeverity(event.target.value)} className="field">
                  <option value="inherit">继承系统（{severityLabel(systemConfig?.policy.maxAutoAllowSeverity)}）</option>
                  <option value="low">低风险</option>
                  <option value="medium">中风险</option>
                  <option value="high">高风险</option>
                  <option value="critical">严重风险</option>
                </select>
              </label>
              <label className="text-xs text-text-secondary">
                <span className="mb-2 block">最低自动放行置信度</span>
                <input type="number" min={0} max={1} step={0.05} value={minConfidence} onChange={(event) => setMinConfidence(event.target.value)} className="field" placeholder={`继承：${systemConfig?.policy.minAllowConfidence ?? 0.6}`} />
              </label>
              <div className="md:col-span-2 border-t border-border pt-4">
                <Btn variant="solid" onClick={save}>保存分组设置</Btn>
                <span className={`ml-3 text-xs ${notice.error ? 'text-danger' : 'text-text-muted'}`}>
                  {notice.text || `配置版本 ${group.version || 1}`}
                </span>
              </div>
              </div>
            </div>
          ) : <div className="py-16 text-center text-sm text-text-secondary">请选择主机组</div>}
        </section>
      </div>
    </div>
  )
}

function severityLabel(value?: Severity) {
  return ({ low: '低风险', medium: '中风险', high: '高风险', critical: '严重风险' } as const)[value || 'low']
}
