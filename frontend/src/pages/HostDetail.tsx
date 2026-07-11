import { useEffect, useState, useCallback } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { getHosts, getGroups, connectHost, disconnectHost, deleteHost, updateHost, getHostConfig, putHostConfig, getConfig } from '../lib/api'
import { useWebSocket } from '../lib/ws'
import type { Host, HostStatusMsg, AgentGroup, HostConfigView, WatcherConfig, DlpConfig, PolicyConfig, OpsConfig, Severity, PolicyAction } from '../lib/types'
import KpiCard from '../components/KpiCard'
import StatusDot from '../components/StatusDot'

interface ConnectionLog {
  ts: number
  event: string
}

// ── helpers ──

function boolStr(v: boolean) { return v ? '开' : '关' }

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? v as Record<string, unknown> : {}
}

// ── section toggle hook ──

function useSectionExpanded(init = false) {
  const [expanded, setExpanded] = useState(init)
  return { expanded, toggle: () => setExpanded(p => !p) }
}

// ── config bar (save button + saved indicator) ──

function ConfigBar({ onSave, busy, saved }: { onSave: () => void; busy: boolean; saved: boolean }) {
  return (
    <div className="mt-4 flex items-center gap-3 border-t border-border pt-3">
      <button
        onClick={onSave}
        disabled={busy}
        className="px-3 py-1.5 text-sm text-white bg-primary rounded-md hover:bg-primary-hover disabled:opacity-50 transition-colors"
      >
        保存
      </button>
      {saved && <span className="text-xs text-success font-medium">已保存</span>}
    </div>
  )
}

// ── override badge ──

function InheritBadge({ value }: { value: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded border border-border bg-gray-50 px-2 py-0.5">
      <span className="text-[10px] text-text-secondary">继承全局</span>
      <span className="text-xs font-medium text-text">{value}</span>
    </span>
  )
}

function OverrideBadge({ value }: { value: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded border border-primary/30 bg-primary/5 px-2 py-0.5">
      <span className="text-[10px] text-primary">已覆盖</span>
      <span className="text-xs font-medium text-text">{value}</span>
    </span>
  )
}

// ── override row ──

function OverrideRow({
  label, hint, inheritValue, overrideValue, isOverridden, onToggle, children,
}: {
  label: string; hint?: string; inheritValue: string; overrideValue: string
  isOverridden: boolean; onToggle: () => void; children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-medium text-text">{label}</div>
          {hint && <div className="mt-0.5 text-xs text-text-secondary">{hint}</div>}
        </div>
        <div className="flex items-center gap-2">
          {isOverridden ? <OverrideBadge value={overrideValue} /> : <InheritBadge value={inheritValue} />}
          <button onClick={onToggle} className="text-xs text-text-secondary hover:text-text transition-colors">
            {isOverridden ? '恢复继承' : '覆盖'}
          </button>
        </div>
      </div>
      <div className={isOverridden ? '' : 'pointer-events-none opacity-40'}>
        {children}
      </div>
    </div>
  )
}

// ── input classes matching v2 style ──

const inputCls = 'w-full px-2.5 py-1.5 text-sm border border-border rounded-md bg-white outline-none focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors'
const selectCls = 'px-2.5 py-1.5 text-sm border border-border rounded-md bg-white outline-none focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors'

// ── severity labels ──

const SEVERITY_LABELS: Record<Severity, string> = { low: '低', medium: '中', high: '高', critical: '严重' }
const ACTION_LABELS: Record<PolicyAction, string> = { allow: '允许', ask: '询问', deny: '拒绝' }

// ============================================================================
// HostDetail
// ============================================================================

export default function HostDetail() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [host, setHost] = useState<Host | null>(null)
  const [groups, setGroups] = useState<AgentGroup[]>([])
  const [status, setStatus] = useState('unconnected')
  const [logs, setLogs] = useState<ConnectionLog[]>([])

  // ── config state ──

  const [configData, setConfigData] = useState<HostConfigView | null>(null)
  const [opsConfig, setOpsConfig] = useState<OpsConfig | null>(null)

  // watcher overrides
  type WatcherOvr = { enabled?: boolean; model?: string }
  const [watcherOvr, setWatcherOvr] = useState<WatcherOvr>({})
  const [watcherFields, setWatcherFields] = useState<{ enabled: boolean; model: boolean }>({ enabled: false, model: false })
  const [watcherBusy, setWatcherBusy] = useState(false)
  const [watcherSaved, setWatcherSaved] = useState(false)

  // policy overrides
  type PolicyOvr = { maxAutoAllowSeverity?: Severity; minAllowConfidence?: number; fallbackAction?: PolicyAction; denyDowngrade?: boolean; denyDowngradeBelow?: number }
  const [policyOvr, setPolicyOvr] = useState<PolicyOvr>({})
  const [policyFields, setPolicyFields] = useState<Record<keyof PolicyOvr, boolean>>({
    maxAutoAllowSeverity: false, minAllowConfidence: false, fallbackAction: false, denyDowngrade: false, denyDowngradeBelow: false,
  })
  const [policyBusy, setPolicyBusy] = useState(false)
  const [policySaved, setPolicySaved] = useState(false)

  // dlp overrides
  type DlpOvr = { enabled?: boolean; trustedHosts?: string }
  const [dlpOvr, setDlpOvr] = useState<DlpOvr>({})
  const [dlpFields, setDlpFields] = useState<{ enabled: boolean; trustedHosts: boolean }>({ enabled: false, trustedHosts: false })
  const [dlpBusy, setDlpBusy] = useState(false)
  const [dlpSaved, setDlpSaved] = useState(false)

  const configExpanded = useSectionExpanded(false)

  const refresh = useCallback(() => {
    if (!id) return
    getHosts().then(list => setHost(list.find(h => h.id === id) || null)).catch(() => {})
  }, [id])

  useEffect(() => { refresh() }, [refresh])

  useEffect(() => {
    getGroups().then(setGroups).catch(() => {})
  }, [])

  // Persist host status and connection log via WebSocket
  useWebSocket(useCallback((msg) => {
    if (msg.type === 'host_status') {
      const hmsg = msg as HostStatusMsg
      if (hmsg.host_id === id) {
        setStatus(hmsg.status)
        setLogs(prev => [
          { ts: Date.now(), event: `${hmsg.status === 'connected' ? '已连接' : hmsg.status === 'disconnected' ? '已断开' : hmsg.status}` },
          ...prev.slice(0, 19),
        ])
        refresh()
      }
    }
  }, [id, refresh]))

  // ── load config data ──

  useEffect(() => {
    if (!id) return
    getHostConfig(id).then(setConfigData).catch(() => {})
    getConfig().then(cfg => setOpsConfig(cfg.ops)).catch(() => {})
  }, [id])

  // ── sync configData into local override state ──

  useEffect(() => {
    if (!configData) return
    const ovr = configData.override ?? {}

    // watcher
    const wo = asRecord(ovr.watcher)
    setWatcherFields({ enabled: 'enabled' in wo, model: 'model' in wo })
    setWatcherOvr({
      enabled: configData.effective?.watcher?.enabled,
      model: configData.effective?.watcher?.model ?? '',
    })

    // policy
    const po = asRecord(ovr.policy)
    setPolicyFields({
      maxAutoAllowSeverity: 'maxAutoAllowSeverity' in po,
      minAllowConfidence: 'minAllowConfidence' in po,
      fallbackAction: 'fallbackAction' in po,
      denyDowngrade: 'denyDowngrade' in po,
      denyDowngradeBelow: 'denyDowngradeBelow' in po,
    })
    const effPolicy = configData.effective?.policy ?? {} as PolicyConfig
    setPolicyOvr({
      maxAutoAllowSeverity: effPolicy.maxAutoAllowSeverity,
      minAllowConfidence: effPolicy.minAllowConfidence,
      fallbackAction: effPolicy.fallbackAction,
      denyDowngrade: effPolicy.denyDowngrade,
      denyDowngradeBelow: effPolicy.denyDowngradeBelow,
    })

    // dlp
    const do_ = asRecord(ovr.dlp)
    setDlpFields({ enabled: 'enabled' in do_, trustedHosts: 'trustedHosts' in do_ })
    const effDlp = configData.effective?.dlp ?? { enabled: false, trustedHosts: [] as string[] }
    setDlpOvr({
      enabled: effDlp.enabled ?? false,
      trustedHosts: Array.isArray(effDlp.trustedHosts) ? effDlp.trustedHosts.join('\n') : (effDlp.trustedHosts ?? ''),
    })
  }, [configData])

  // ── default global values ──

  const globalWatcher: WatcherConfig = configData?.global?.watcher ?? { enabled: false, baseUrl: '', apiKey: '', apiFormat: 'openai', model: '', concurrency: 5 }
  const globalPolicy: PolicyConfig = configData?.global?.policy ?? { maxAutoAllowSeverity: 'low' as Severity, minAllowConfidence: 0.8, fallbackAction: 'ask' as PolicyAction, denyDowngrade: false, denyDowngradeBelow: 0.5 }
  const globalDlp: DlpConfig = configData?.global?.dlp ?? { enabled: false, trustedHosts: [] }

  // ── build override payloads ──

  function buildWatcherOverride() {
    const out: Record<string, unknown> = {}
    if (watcherFields.enabled) out.enabled = watcherOvr.enabled
    if (watcherFields.model) out.model = watcherOvr.model
    return Object.keys(out).length ? out : null
  }
  function buildPolicyOverride() {
    const out: Record<string, unknown> = {}
    if (policyFields.maxAutoAllowSeverity) out.maxAutoAllowSeverity = policyOvr.maxAutoAllowSeverity
    if (policyFields.minAllowConfidence) out.minAllowConfidence = policyOvr.minAllowConfidence
    if (policyFields.fallbackAction) out.fallbackAction = policyOvr.fallbackAction
    if (policyFields.denyDowngrade) out.denyDowngrade = policyOvr.denyDowngrade
    if (policyFields.denyDowngradeBelow) out.denyDowngradeBelow = policyOvr.denyDowngradeBelow
    return Object.keys(out).length ? out : null
  }
  function buildDlpOverride() {
    const out: Record<string, unknown> = {}
    if (dlpFields.enabled) out.enabled = dlpOvr.enabled
    if (dlpFields.trustedHosts) out.trustedHosts = (dlpOvr.trustedHosts ?? '').split('\n').map((s) => s.trim()).filter(Boolean)
    return Object.keys(out).length ? out : null
  }

  const saveSection = async (
    section: string,
    build: () => Record<string, unknown> | null,
    setBusy: (v: boolean) => void,
    setSaved: (v: boolean) => void,
  ) => {
    if (!id) return
    setBusy(true)
    try {
      await putHostConfig(id, { [section]: build() })
      const fresh = await getHostConfig(id)
      setConfigData(fresh)
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (e) {
      alert('保存失败: ' + (e instanceof Error ? e.message : e))
    } finally { setBusy(false) }
  }

  const toggleWatcherField = (k: keyof typeof watcherFields) => setWatcherFields(prev => ({ ...prev, [k]: !prev[k] }))
  const togglePolicyField = (k: keyof typeof policyFields) => setPolicyFields(prev => ({ ...prev, [k]: !prev[k] }))
  const toggleDlpField = (k: keyof typeof dlpFields) => setDlpFields(prev => ({ ...prev, [k]: !prev[k] }))

  if (!host) {
    return <div className="text-text-secondary text-sm">加载中...</div>
  }

  const handleConnect = () => connectHost(host.id).then(() => {
    setLogs(prev => [{ ts: Date.now(), event: '发起连接' }, ...prev.slice(0, 19)])
    refresh()
  }).catch(() => {})

  const handleDisconnect = () => disconnectHost(host.id).then(() => {
    setLogs(prev => [{ ts: Date.now(), event: '发起断开' }, ...prev.slice(0, 19)])
    refresh()
  }).catch(() => {})

  const handleDelete = () => {
    if (!confirm(`确定删除主机「${host.name}」？`)) return
    deleteHost(host.id).then(() => navigate('/hosts')).catch(() => {})
  }

  const currentStatus = status || host.status || 'unconnected'

  const groupName = groups.find(g => g.id === host.group_id)?.name || '未分组'

  const handleGroupChange = (newGroupId: string) => {
    updateHost(host.id, { group_id: newGroupId || null }).then(() => refresh()).catch(() => {})
  }

  return (
    <div>
      {/* Header */}
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={() => navigate(-1)}
          className="text-sm text-text-secondary hover:text-text transition-colors"
        >
          ← 返回
        </button>
        <h1 className="text-lg font-medium">{host.name}</h1>
        <StatusDot state={currentStatus} />
        <div className="ml-auto flex items-center gap-2">
          {currentStatus === 'connected' ? (
            <button
              onClick={handleDisconnect}
              className="px-3 py-1.5 text-sm text-warning border border-warning/30 rounded-md hover:bg-warning/5 transition-colors"
            >
              断开
            </button>
          ) : (
            <button
              onClick={handleConnect}
              className="px-3 py-1.5 text-sm text-white bg-primary rounded-md hover:bg-primary-hover transition-colors"
            >
              连接
            </button>
          )}
          <button
            onClick={handleDelete}
            className="px-3 py-1.5 text-sm text-danger border border-danger/20 rounded-md hover:bg-danger/5 transition-colors"
          >
            删除
          </button>
        </div>
      </div>

      {/* KPIs */}
      <div className="grid grid-cols-4 gap-4 mb-6">
        <KpiCard label="地址" value={host.address} />
        <KpiCard label="状态" value={currentStatus === 'connected' ? '在线' : '离线'} />
        <KpiCard label="Token" value={host.token ? '****' : '无'} />
        <KpiCard label="启用" value={host.enabled ? '是' : '否'} />
      </div>

      {/* Group */}
      <div className="flex items-center gap-3 mb-6 bg-card rounded-lg border border-border px-4 py-3">
        <span className="text-sm text-text-secondary shrink-0">分组</span>
        <span className="text-sm font-medium">{groupName}</span>
        <select
          value={host.group_id || ''}
          onChange={e => handleGroupChange(e.target.value)}
          className="ml-2 px-2 py-1 text-sm border border-border rounded-md bg-white outline-none
                     focus:border-primary focus:ring-1 focus:ring-primary/20 transition-colors"
        >
          <option value="">未分组</option>
          {groups.map(g => (
            <option key={g.id} value={g.id}>{g.name}</option>
          ))}
        </select>
      </div>

      {/* Connection log */}
      <div className="bg-card rounded-lg border border-border">
        <div className="px-4 py-3 border-b border-border font-medium text-sm">连接日志</div>
        <div className="max-h-64 overflow-y-auto">
          {logs.length === 0 ? (
            <div className="px-4 py-8 text-center text-text-secondary text-sm">暂无日志</div>
          ) : (
            <table className="w-full text-sm">
              <tbody>
                {logs.map((log, i) => (
                  <tr key={i} className="border-b border-border last:border-0">
                    <td className="px-4 py-2 text-text-secondary w-40">
                      {new Date(log.ts).toLocaleTimeString('zh-CN')}
                    </td>
                    <td className="px-4 py-2">{log.event}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* Config (collapsible) */}
      <div className="bg-card rounded-lg border border-border">
        <button
          onClick={configExpanded.toggle}
          className="w-full px-4 py-3 flex items-center justify-between font-medium text-sm hover:bg-gray-50 transition-colors rounded-t-lg"
        >
          <span>配置</span>
          <span className={`text-text-secondary transition-transform ${configExpanded.expanded ? 'rotate-90' : ''}`}>▶</span>
        </button>
        {configExpanded.expanded && (
          <div className="px-4 py-4 border-t border-border space-y-6">
            {!configData ? (
              <div className="text-text-secondary text-sm">加载中...</div>
            ) : (
              <>
                {/* ── Watcher Override ── */}
                <div>
                  <div className="text-sm font-semibold text-text mb-3">研判引擎 (Watcher)</div>
                  <div className="space-y-4">
                    <OverrideRow
                      label="启用 LLM Watcher"
                      inheritValue={boolStr(globalWatcher.enabled)}
                      overrideValue={boolStr(watcherOvr.enabled ?? false)}
                      isOverridden={watcherFields.enabled}
                      onToggle={() => toggleWatcherField('enabled')}
                    >
                      <label className="flex items-center gap-2 text-sm cursor-pointer">
                        <input
                          type="checkbox"
                          checked={watcherOvr.enabled ?? false}
                          onChange={e => setWatcherOvr(p => ({ ...p, enabled: e.target.checked }))}
                          className="w-4 h-4 rounded border-border text-primary focus:ring-primary/20"
                        />
                        启用 Watcher
                      </label>
                    </OverrideRow>
                    <OverrideRow
                      label="模型"
                      inheritValue={globalWatcher.model || '—'}
                      overrideValue={watcherOvr.model || '—'}
                      isOverridden={watcherFields.model}
                      onToggle={() => toggleWatcherField('model')}
                    >
                      <input
                        className={inputCls}
                        value={watcherOvr.model ?? ''}
                        onChange={e => setWatcherOvr(p => ({ ...p, model: e.target.value }))}
                        placeholder="e.g. gpt-4o"
                        spellCheck={false}
                      />
                    </OverrideRow>
                  </div>
                  <ConfigBar
                    onSave={() => saveSection('watcher', buildWatcherOverride, setWatcherBusy, setWatcherSaved)}
                    busy={watcherBusy}
                    saved={watcherSaved}
                  />
                </div>

                {/* ── Policy Override ── */}
                <div>
                  <div className="text-sm font-semibold text-text mb-3">裁决策略 (Policy)</div>
                  <div className="space-y-4">
                    <OverrideRow
                      label="最大自动放行严重度"
                      hint="该主机低于此严重度的调用自动放行，高于则升级"
                      inheritValue={SEVERITY_LABELS[globalPolicy.maxAutoAllowSeverity]}
                      overrideValue={SEVERITY_LABELS[policyOvr.maxAutoAllowSeverity ?? globalPolicy.maxAutoAllowSeverity]}
                      isOverridden={policyFields.maxAutoAllowSeverity}
                      onToggle={() => togglePolicyField('maxAutoAllowSeverity')}
                    >
                      <select
                        className={selectCls}
                        value={policyOvr.maxAutoAllowSeverity ?? globalPolicy.maxAutoAllowSeverity}
                        onChange={e => setPolicyOvr(p => ({ ...p, maxAutoAllowSeverity: e.target.value as Severity }))}
                      >
                        {(Object.keys(SEVERITY_LABELS) as Severity[]).map(s => (
                          <option key={s} value={s}>{SEVERITY_LABELS[s]}</option>
                        ))}
                      </select>
                    </OverrideRow>
                    <OverrideRow
                      label="最低置信度"
                      hint="低于此置信度的裁决不自动放行（0–1）"
                      inheritValue={String(globalPolicy.minAllowConfidence)}
                      overrideValue={String(policyOvr.minAllowConfidence ?? globalPolicy.minAllowConfidence)}
                      isOverridden={policyFields.minAllowConfidence}
                      onToggle={() => togglePolicyField('minAllowConfidence')}
                    >
                      <input
                        className={inputCls}
                        type="number"
                        min={0}
                        max={1}
                        step={0.05}
                        value={policyOvr.minAllowConfidence ?? globalPolicy.minAllowConfidence}
                        onChange={e => setPolicyOvr(p => ({ ...p, minAllowConfidence: parseFloat(e.target.value) || 0 }))}
                      />
                    </OverrideRow>
                    <OverrideRow
                      label="兜底动作"
                      hint="无法裁决时的默认行为"
                      inheritValue={ACTION_LABELS[globalPolicy.fallbackAction]}
                      overrideValue={ACTION_LABELS[policyOvr.fallbackAction ?? globalPolicy.fallbackAction]}
                      isOverridden={policyFields.fallbackAction}
                      onToggle={() => togglePolicyField('fallbackAction')}
                    >
                      <select
                        className={selectCls}
                        value={policyOvr.fallbackAction ?? globalPolicy.fallbackAction}
                        onChange={e => setPolicyOvr(p => ({ ...p, fallbackAction: e.target.value as PolicyAction }))}
                      >
                        {(Object.keys(ACTION_LABELS) as PolicyAction[]).map(a => (
                          <option key={a} value={a}>{ACTION_LABELS[a]}</option>
                        ))}
                      </select>
                    </OverrideRow>
                    <OverrideRow
                      label="禁止降级"
                      hint="deny 动作不允许 watcher 或策略降级为 allow/ask"
                      inheritValue={boolStr(globalPolicy.denyDowngrade)}
                      overrideValue={boolStr(policyOvr.denyDowngrade ?? globalPolicy.denyDowngrade)}
                      isOverridden={policyFields.denyDowngrade}
                      onToggle={() => togglePolicyField('denyDowngrade')}
                    >
                      <label className="flex items-center gap-2 text-sm cursor-pointer">
                        <input
                          type="checkbox"
                          checked={policyOvr.denyDowngrade ?? globalPolicy.denyDowngrade}
                          onChange={e => setPolicyOvr(p => ({ ...p, denyDowngrade: e.target.checked }))}
                          className="w-4 h-4 rounded border-border text-primary focus:ring-primary/20"
                        />
                        禁止降级
                      </label>
                    </OverrideRow>
                    <OverrideRow
                      label="降级下限"
                      hint="低于此置信度时不允许降级（0–1）"
                      inheritValue={String(globalPolicy.denyDowngradeBelow)}
                      overrideValue={String(policyOvr.denyDowngradeBelow ?? globalPolicy.denyDowngradeBelow)}
                      isOverridden={policyFields.denyDowngradeBelow}
                      onToggle={() => togglePolicyField('denyDowngradeBelow')}
                    >
                      <input
                        className={inputCls}
                        type="number"
                        min={0}
                        max={1}
                        step={0.05}
                        value={policyOvr.denyDowngradeBelow ?? globalPolicy.denyDowngradeBelow}
                        onChange={e => setPolicyOvr(p => ({ ...p, denyDowngradeBelow: parseFloat(e.target.value) || 0 }))}
                      />
                    </OverrideRow>
                  </div>
                  <ConfigBar
                    onSave={() => saveSection('policy', buildPolicyOverride, setPolicyBusy, setPolicySaved)}
                    busy={policyBusy}
                    saved={policySaved}
                  />
                </div>

                {/* ── DLP Override ── */}
                <div>
                  <div className="text-sm font-semibold text-text mb-3">数据防泄漏 (DLP)</div>
                  <div className="space-y-4">
                    <OverrideRow
                      label="启用 DLP"
                      inheritValue={boolStr(globalDlp.enabled)}
                      overrideValue={boolStr(dlpOvr.enabled ?? false)}
                      isOverridden={dlpFields.enabled}
                      onToggle={() => toggleDlpField('enabled')}
                    >
                      <label className="flex items-center gap-2 text-sm cursor-pointer">
                        <input
                          type="checkbox"
                          checked={dlpOvr.enabled ?? false}
                          onChange={e => setDlpOvr(p => ({ ...p, enabled: e.target.checked }))}
                          className="w-4 h-4 rounded border-border text-primary focus:ring-primary/20"
                        />
                        启用 DLP
                      </label>
                    </OverrideRow>
                    <OverrideRow
                      label="可信主机列表"
                      hint="每行一个主机名或 IP"
                      inheritValue={Array.isArray(globalDlp.trustedHosts) && globalDlp.trustedHosts.length > 0 ? `${globalDlp.trustedHosts.length} 条` : '空'}
                      overrideValue={(dlpOvr.trustedHosts ?? '').trim() ? `${(dlpOvr.trustedHosts ?? '').split('\n').filter(s => s.trim()).length} 条` : '空'}
                      isOverridden={dlpFields.trustedHosts}
                      onToggle={() => toggleDlpField('trustedHosts')}
                    >
                      <textarea
                        className={`${inputCls} min-h-[80px] resize-y font-mono text-xs`}
                        value={dlpOvr.trustedHosts ?? ''}
                        onChange={e => setDlpOvr(p => ({ ...p, trustedHosts: e.target.value }))}
                        placeholder="example.com&#10;192.168.1.1"
                        spellCheck={false}
                      />
                    </OverrideRow>
                  </div>
                  <ConfigBar
                    onSave={() => saveSection('dlp', buildDlpOverride, setDlpBusy, setDlpSaved)}
                    busy={dlpBusy}
                    saved={dlpSaved}
                  />
                </div>

                {/* ── Ops (read-only) ── */}
                <div>
                  <div className="text-sm font-semibold text-text mb-3">运维参数 · 全局只读</div>
                  <div className="flex items-start justify-between gap-4">
                    <div>
                      <div className="text-sm font-medium text-text">无人值守宽限期</div>
                      <p className="mt-1 text-xs text-text-secondary leading-5">
                        最后一个看板断开后，待人工裁决的调用宽限此时长再 fail-closed 拒绝。全局参数，不可按主机覆盖。
                      </p>
                    </div>
                    <span className="shrink-0 border border-border bg-gray-50 px-3 py-1.5 font-mono text-sm font-semibold text-text tabular-nums">
                      {opsConfig?.noViewerGraceSeconds == null ? '—' : `${opsConfig.noViewerGraceSeconds}s`}
                    </span>
                  </div>
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
