import { useEffect, useRef, useState, type ChangeEvent, type FormEvent, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import Btn from '../components/Btn'
import { adminAvatarUrl, changeAdminPassword, getConfig, getWatcherDiagnostics, listWatcherModels, putSystemConfig, testConnection, updateAdminProfile } from '../lib/api'
import type { DlpConfig, NotifyConfig, OpsConfig, PolicyConfig, WatcherConfig, WatcherDiagnosticsEntry } from '../lib/types'
import Icon from '../components/Icon'
import { useAuth } from '../lib/auth-context'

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

const notifyDefaults: NotifyConfig = {
  enabled: false,
  publicBaseUrl: '',
  email: { enabled: false, smtpHost: '', smtpPort: 465, username: '', password: '', useTls: true, from: '', to: [] },
  feishu: { enabled: false, webhook: '' },
}

const DEGRADATION_META: Record<string, { label: string; className: string }> = {
  none: { label: '正常', className: 'bg-success-light text-signal-green' },
  disabled: { label: '未启用', className: 'bg-surface-2 text-text-muted' },
  fallback_used: { label: '已降级', className: 'bg-warning-light text-signal-amber' },
  timeout: { label: '超时', className: 'bg-danger-light text-signal-red' },
  llm_error: { label: '调用错误', className: 'bg-danger-light text-signal-red' },
  parse_failure: { label: '解析失败', className: 'bg-danger-light text-signal-red' },
}

function DegradationBadge({ degradation }: { degradation: string }) {
  const meta = DEGRADATION_META[degradation] || { label: degradation, className: 'bg-surface-2 text-text-muted' }
  return <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${meta.className}`}>{meta.label}</span>
}

function DiagnosticsList({ entries }: { entries: WatcherDiagnosticsEntry[] }) {
  if (!entries.length) {
    return <div className="rounded-md border border-dashed border-border px-4 py-6 text-center text-xs text-text-muted">暂无诊断记录——Watcher 发生研判后会出现在这里。</div>
  }
  return (
    <div className="space-y-2">
      {entries.map((entry) => (
        <div key={entry.id} className="rounded-md border border-border bg-card p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-semibold text-text">{entry.model || '未配置'}</span>
              <DegradationBadge degradation={entry.degradation} />
              <span className="text-[11px] text-text-muted">{entry.decision} · {entry.tool_name}</span>
            </div>
            <span className="text-[10px] text-text-muted">{entry.ts.replace('T', ' ').slice(0, 19)}</span>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-0.5 text-[11px] text-text-secondary">
            <span>预算 {entry.budget_ms}ms · 实际 {entry.latency_ms != null ? `${entry.latency_ms}ms` : '—'}</span>
            {entry.attempted_models.length > 1 && <span>尝试：{entry.attempted_models.join(' → ')}</span>}
          </div>
          {entry.reason && <p className="mt-1 text-[11px] leading-5 text-text-secondary">{entry.reason}</p>}
          {entry.error && <p className="mt-1 break-all font-mono text-[10px] leading-4 text-signal-red">{entry.error}</p>}
          {entry.sent && (
            <div className="mt-1.5 border-t border-border pt-1.5 text-[10px] leading-4 text-text-muted">
              <span>发送字段（已脱敏）：</span>
              {entry.sent.intent != null && <span>意图「{entry.sent.intent}」· </span>}
              <span>参数「{entry.sent.args || '（空）'}」· 轨迹 {entry.sent.recent_calls} 步</span>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

export default function SystemSettings() {
  const queryClient = useQueryClient()
  const auth = useAuth()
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
  const [notify, setNotify] = useState<NotifyConfig>(notifyDefaults)
  const [notice, setNotice] = useState('')
  const [connectionState, setConnectionState] = useState<'idle' | 'testing' | 'ok' | 'error'>('idle')
  const [connectionError, setConnectionError] = useState('')
  const [modelOpen, setModelOpen] = useState(false)
  const [modelLoading, setModelLoading] = useState(false)
  const [modelError, setModelError] = useState('')
  const [modelOptions, setModelOptions] = useState<Array<{ id: string; name: string }>>([])
  const modelRequest = useRef(0)
  const avatarInput = useRef<HTMLInputElement>(null)
  const [adminUsername, setAdminUsername] = useState('')
  const [avatarDataUrl, setAvatarDataUrl] = useState('')
  const [removeAvatar, setRemoveAvatar] = useState(false)
  const [profileSaving, setProfileSaving] = useState(false)
  const [profileNotice, setProfileNotice] = useState('')
  const [profileError, setProfileError] = useState('')
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [passwordSaving, setPasswordSaving] = useState(false)
  const [passwordNotice, setPasswordNotice] = useState('')
  const [passwordError, setPasswordError] = useState('')

  useEffect(() => {
    if (!data) return
    setWatcher({ ...watcherDefaults, ...data.watcher })
    setPolicy(data.policy)
    setDlp(data.dlp)
    setOps(data.ops)
    setNotify({ ...notifyDefaults, ...data.notify })
  }, [data])

  useEffect(() => {
    setAdminUsername(auth.user?.username || '')
    setAvatarDataUrl('')
    setRemoveAvatar(false)
  }, [auth.user?.username, auth.user?.avatarVersion])

  const setWatcherField = <K extends keyof WatcherConfig>(key: K, value: WatcherConfig[K]) => {
    setWatcher((current) => ({ ...current, [key]: value }))
    if (key !== 'enabled' && key !== 'concurrency' && key !== 'timeout') {
      setConnectionState('idle')
      setConnectionError('')
    }
  }

  const save = async () => {
    if (!policy || !dlp || !ops) return
    await putSystemConfig({ watcher, policy, dlp, ops, notify })
    setNotice('全局配置已保存')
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

  const chooseAvatar = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    setProfileNotice('')
    setProfileError('')
    if (!file) return
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
      setProfileError('头像仅支持 PNG、JPEG 或 WebP')
      return
    }
    if (file.size > 512 * 1024) {
      setProfileError('头像不能超过 512KB')
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      setAvatarDataUrl(String(reader.result || ''))
      setRemoveAvatar(false)
    }
    reader.onerror = () => setProfileError('无法读取头像文件')
    reader.readAsDataURL(file)
  }

  const saveProfile = async (event: FormEvent) => {
    event.preventDefault()
    if (profileSaving) return
    setProfileSaving(true)
    setProfileNotice('')
    setProfileError('')
    try {
      await updateAdminProfile({
        username: adminUsername,
        ...(avatarDataUrl ? { avatarDataUrl } : {}),
        ...(removeAvatar ? { removeAvatar: true } : {}),
      })
      await auth.refresh()
      setAvatarDataUrl('')
      setRemoveAvatar(false)
      setProfileNotice('管理员资料已更新')
    } catch (error) {
      setProfileError(error instanceof Error ? error.message : '保存失败')
    } finally {
      setProfileSaving(false)
    }
  }

  const savePassword = async (event: FormEvent) => {
    event.preventDefault()
    if (passwordSaving) return
    setPasswordSaving(true)
    setPasswordNotice('')
    setPasswordError('')
    try {
      await changeAdminPassword({ currentPassword, newPassword, confirmPassword })
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setPasswordNotice('密码已更新；其他登录会话已退出')
    } catch (error) {
      setPasswordError(error instanceof Error ? error.message : '密码修改失败')
    } finally {
      setPasswordSaving(false)
    }
  }

  const avatarPreview = avatarDataUrl || (!removeAvatar && auth.user?.hasAvatar && auth.user ? adminAvatarUrl(auth.user) : '')
  const adminInitial = (adminUsername.trim().charAt(0) || 'A').toUpperCase()

  return (
    <div className="p-5 md:p-7" data-testid="page-system-settings">
      <PageHeader title="系统">
        配置全局 Watcher、失效保护和数据流策略。
      </PageHeader>

      <div className="grid gap-8 xl:grid-cols-2">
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
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Watcher 不可用时">
                <select value={policy.fallbackAction} onChange={(event) => setPolicy({ ...policy, fallbackAction: event.target.value as 'ask' | 'deny' })} className="field">
                  <option value="ask">转人工</option>
                  <option value="deny">拒绝</option>
                </select>
              </Field>
              <Field label="最低自动放行置信度">
                <input type="number" min={0} max={1} step={0.05} value={policy.minAllowConfidence} onChange={(event) => setPolicy({ ...policy, minAllowConfidence: Number(event.target.value) })} className="field" />
              </Field>
              <Field label="无人值守宽限（秒）">
                <input type="number" min={0} max={300} value={ops.noViewerGraceSeconds} onChange={(event) => setOps({ ...ops, noViewerGraceSeconds: Number(event.target.value) })} className="field" />
              </Field>
              <Field label="数据流保护">
                <select value={dlp.enabled ? 'on' : 'off'} onChange={(event) => setDlp({ ...dlp, enabled: event.target.value === 'on' })} className="field">
                  <option value="on">启用</option>
                  <option value="off">停用</option>
                </select>
              </Field>
            </div>
          )}
        </section>
      </div>

      <section className="mt-10 border-t border-border pt-7" aria-labelledby="watcher-diagnostics-title">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 id="watcher-diagnostics-title" className="text-sm font-semibold text-text">Watcher 诊断</h3>
            <p className="mt-1 text-xs text-text-muted">最近 50 次调用：实际模型、耗时预算、降级原因与脱敏后的发送字段（进程内缓冲，不落库）。</p>
          </div>
          <span className="shrink-0 rounded bg-surface-1 px-2 py-1 text-[11px] text-text-muted">{diagnostics?.count ?? 0} 条</span>
        </div>
        <DiagnosticsList entries={diagnostics?.entries || []} />
      </section>

      <section className="mt-10 border-t border-border pt-7" aria-labelledby="notify-title">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 id="notify-title" className="text-sm font-semibold text-text">通知与集成</h3>
            <p className="mt-1 text-xs text-text-muted">待审批事件发生时通过邮件/飞书推送，并附带一次性签名审批链接（不登录即可对该事件裁决）。</p>
          </div>
          <label className="flex shrink-0 items-center gap-2 text-xs text-text-secondary">
            <input type="checkbox" checked={notify.enabled} onChange={(event) => setNotify({ ...notify, enabled: event.target.checked })} />
            启用通知
          </label>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="对外访问地址（用于审批链接）">
            <input value={notify.publicBaseUrl} onChange={(event) => setNotify({ ...notify, publicBaseUrl: event.target.value })} className="field" placeholder="https://agentjudge.example.com" />
          </Field>
          <Field label="邮件收件人（逗号分隔）">
            <input value={(notify.email.to || []).join(', ')} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, to: event.target.value.split(/[,，]/).map((item) => item.trim()).filter(Boolean) } })} className="field" placeholder="ops@example.com" />
          </Field>
          <Field label="SMTP 主机">
            <input value={notify.email.smtpHost} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, smtpHost: event.target.value } })} className="field" placeholder="smtp.example.com" />
          </Field>
          <Field label="SMTP 端口 / 加密">
            <div className="flex gap-2">
              <input type="number" min={1} max={65535} value={notify.email.smtpPort} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, smtpPort: Number(event.target.value) } })} className="field" />
              <button
                type="button"
                onClick={() => setNotify({ ...notify, email: { ...notify.email, useTls: !notify.email.useTls } })}
                className={`shrink-0 rounded-md border px-3 text-xs font-medium transition-colors ${notify.email.useTls ? 'border-accent/40 bg-accent-soft text-accent' : 'border-border text-text-secondary'}`}
              >
                {notify.email.useTls ? 'TLS' : 'STARTTLS'}
              </button>
            </div>
          </Field>
          <Field label="SMTP 用户名">
            <input value={notify.email.username} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, username: event.target.value } })} className="field" />
          </Field>
          <Field label="SMTP 密码">
            <input
              type={notify.email.password.includes('*') ? 'text' : 'password'}
              value={notify.email.password}
              onChange={(event) => setNotify({ ...notify, email: { ...notify.email, password: event.target.value } })}
              className="field"
              placeholder="发信密码"
            />
          </Field>
          <Field label="发件人">
            <input value={notify.email.from} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, from: event.target.value } })} className="field" placeholder="agentjudge@example.com" />
          </Field>
          <Field label="飞书 Webhook">
            <input value={notify.feishu.webhook} onChange={(event) => setNotify({ ...notify, feishu: { ...notify.feishu, webhook: event.target.value } })} className="field font-mono" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/…" />
          </Field>
        </div>
        <div className="mt-4 flex gap-5 text-[11px] text-text-secondary">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={notify.email.enabled} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, enabled: event.target.checked } })} />
            邮件通知
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={notify.feishu.enabled} onChange={(event) => setNotify({ ...notify, feishu: { ...notify.feishu, enabled: event.target.checked } })} />
            飞书通知
          </label>
        </div>
      </section>

      <div className="mt-8 flex items-center border-t border-border pt-5">
        <Btn variant="solid" onClick={save}>保存全局设置</Btn>
        <span className="ml-3 text-xs text-text-muted">{notice || `当前配置版本 ${data?.version || 1}；主机组继承此处的 Watcher 设置`}</span>
      </div>

      <section className="mt-10 border-t border-border pt-7" aria-labelledby="admin-account-title">
        <div className="mb-5">
          <h3 id="admin-account-title" className="text-sm font-semibold text-text">管理员账户</h3>
          <p className="mt-1 text-xs text-text-muted">修改管理员用户名、头像和密码；修改密码后，其他登录会话会立即退出。</p>
        </div>
        <div className="grid gap-8 xl:grid-cols-2">
          <form onSubmit={saveProfile} className="max-w-xl">
            <h4 className="mb-4 text-xs font-semibold text-text-secondary">资料</h4>
            <div className="flex items-center gap-4 border-b border-border pb-5">
              {avatarPreview
                ? <img src={avatarPreview} alt="管理员头像预览" className="h-14 w-14 rounded-full border border-border object-cover" />
                : <span className="flex h-14 w-14 items-center justify-center rounded-full bg-primary text-lg font-semibold text-white">{adminInitial}</span>}
              <div>
                <div className="flex flex-wrap gap-2">
                  <button type="button" onClick={() => avatarInput.current?.click()} className="rounded-md border border-border bg-card px-3 py-2 text-xs text-text-secondary hover:border-border-strong hover:text-primary">选择头像</button>
                  {(avatarPreview || auth.user?.hasAvatar) && <button type="button" onClick={() => { setAvatarDataUrl(''); setRemoveAvatar(true); setProfileError(''); setProfileNotice('') }} className="rounded-md px-3 py-2 text-xs text-text-muted hover:bg-danger-light hover:text-danger">移除</button>}
                </div>
                <div className="mt-2 text-[11px] text-text-muted">PNG、JPEG 或 WebP，不超过 512KB</div>
                <input ref={avatarInput} type="file" accept="image/png,image/jpeg,image/webp" onChange={chooseAvatar} className="hidden" />
              </div>
            </div>
            <label className="mt-5 block max-w-sm text-xs text-text-secondary"><span className="mb-2 block">用户名</span><input value={adminUsername} onChange={(event) => { setAdminUsername(event.target.value); setProfileError(''); setProfileNotice('') }} autoComplete="username" className="field" /></label>
            {(profileError || profileNotice) && <div role="status" className={`mt-3 text-xs ${profileError ? 'text-danger' : 'text-success'}`}>{profileError || profileNotice}</div>}
            <button type="submit" disabled={profileSaving || adminUsername.trim().length < 2} className="mt-4 rounded-md bg-primary px-4 py-2 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50">{profileSaving ? '正在保存…' : '保存资料'}</button>
          </form>

          <form onSubmit={savePassword} className="max-w-xl xl:border-l xl:border-border xl:pl-8">
            <h4 className="mb-4 text-xs font-semibold text-text-secondary">修改密码</h4>
            <div className="grid max-w-sm gap-4">
              <PasswordField label="当前密码" value={currentPassword} onChange={setCurrentPassword} autoComplete="current-password" />
              <PasswordField label="新密码" value={newPassword} onChange={setNewPassword} autoComplete="new-password" />
              <PasswordField label="确认新密码" value={confirmPassword} onChange={setConfirmPassword} autoComplete="new-password" />
            </div>
            <div className="mt-3 text-[11px] text-text-muted">至少 8 个字符；当前浏览器保持登录。</div>
            {(passwordError || passwordNotice) && <div role="status" className={`mt-3 text-xs ${passwordError ? 'text-danger' : 'text-success'}`}>{passwordError || passwordNotice}</div>}
            <button type="submit" disabled={passwordSaving || !currentPassword || newPassword.length < 8 || !confirmPassword} className="mt-4 rounded-md border border-border bg-card px-4 py-2 text-xs font-semibold text-text hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-50">{passwordSaving ? '正在修改…' : '修改密码'}</button>
          </form>
        </div>
      </section>
    </div>
  )
}

function PasswordField({ label, value, onChange, autoComplete }: { label: string; value: string; onChange: (value: string) => void; autoComplete: string }) {
  const [visible, setVisible] = useState(false)
  return (
    <label className="text-xs text-text-secondary">
      <span className="mb-2 block">{label}</span>
      <div className="relative">
        <input type={visible ? 'text' : 'password'} value={value} onChange={(event) => onChange(event.target.value)} autoComplete={autoComplete} className="field pr-10" />
        <button type="button" onClick={() => setVisible((current) => !current)} className="absolute right-1 top-1 flex h-8 w-8 items-center justify-center rounded text-text-muted hover:bg-bg-subtle hover:text-primary" aria-label={visible ? '隐藏密码' : '显示密码'}><Icon name={visible ? 'eye-off' : 'eye'} size={14} /></button>
      </div>
    </label>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="text-xs text-text-secondary">
      <span className="mb-2 block">{label}</span>
      {children}
    </label>
  )
}
