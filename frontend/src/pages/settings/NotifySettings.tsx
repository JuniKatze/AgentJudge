import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Btn from '../../components/Btn'
import QueryError from '../../components/QueryError'
import { getConfig, putSystemConfig } from '../../lib/api'
import type { NotifyView as NotifyConfig } from '../../lib/api-generated'
import { Field } from './shared'

const notifyDefaults: NotifyConfig = {
  enabled: false,
  publicBaseUrl: '',
  email: { enabled: false, smtpHost: '', smtpPort: 465, username: '', password: '', useTls: true, from: '', to: [] },
  feishu: { enabled: false, webhook: '' },
  reviewAlerts: { enabled: false, immediatePriorities: ['critical'], digestIntervalSeconds: 300, maxDigestItems: 20 },
}

export default function NotifySettings() {
  const queryClient = useQueryClient()
  const { data, isError, refetch } = useQuery({ queryKey: ['system-config'], queryFn: getConfig })
  const [notify, setNotify] = useState<NotifyConfig>(notifyDefaults)
  const [notice, setNotice] = useState<{ text: string; error: boolean }>({ text: '', error: false })
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!data) return
    setNotify({ ...notifyDefaults, ...data.notify })
  }, [data])

  const save = async () => {
    if (!data || saving) return
    setSaving(true)
    try {
      await putSystemConfig({ version: data.version, notify })
      setNotice({ text: '通知配置已保存', error: false })
    } catch (error) {
      setNotice({ text: error instanceof Error ? error.message : '通知配置保存失败', error: true })
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['system-config'] })
      setSaving(false)
    }
  }

  return (
    <div className="space-y-10">
      {isError && <QueryError message="通知配置加载失败，已停止保存以免覆盖真实配置。" retry={() => void refetch()} />}
      <section>
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-text">通知与集成</h3>
            <p className="mt-1 text-xs text-text-muted">产生新的待复核事件时通过邮件或飞书提醒审计员；通知只含台账链接，不含处置操作。</p>
          </div>
          <label className="flex shrink-0 items-center gap-2 text-xs text-text-secondary">
            <input type="checkbox" checked={notify.enabled} onChange={(event) => setNotify({ ...notify, enabled: event.target.checked })} />
            启用通知
          </label>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="对外访问地址（用于复核链接）">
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
        <div className="mt-4 flex gap-5 text-[14px] text-text-secondary">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={notify.email.enabled} onChange={(event) => setNotify({ ...notify, email: { ...notify.email, enabled: event.target.checked } })} />
            邮件通知
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={notify.feishu.enabled} onChange={(event) => setNotify({ ...notify, feishu: { ...notify.feishu, enabled: event.target.checked } })} />
            飞书通知
          </label>
        </div>
        <div className="mt-6 rounded-md border border-border bg-card p-4">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <div className="text-xs font-semibold text-text">复核提醒</div>
              <div className="mt-0.5 text-[14px] text-text-muted">critical 默认即时推送；urgent/routine 默认聚合为摘要，避免刷屏。</div>
            </div>
            <label className="flex shrink-0 items-center gap-1.5 text-xs text-text-secondary">
              <input type="checkbox" checked={notify.reviewAlerts.enabled} onChange={(event) => setNotify({ ...notify, reviewAlerts: { ...notify.reviewAlerts, enabled: event.target.checked } })} />
              启用复核提醒
            </label>
          </div>
          <div className="grid gap-4 md:grid-cols-3">
            <div>
              <span className="mb-1.5 block text-[14px] text-text-muted">即时推送优先级</span>
              <div className="flex gap-4 text-xs text-text-secondary">
                {(['critical', 'urgent'] as const).map((priority) => (
                  <label key={priority} className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={notify.reviewAlerts.immediatePriorities.includes(priority)}
                      onChange={(event) => {
                        const next = event.target.checked
                          ? [...notify.reviewAlerts.immediatePriorities, priority]
                          : notify.reviewAlerts.immediatePriorities.filter((item) => item !== priority)
                        setNotify({ ...notify, reviewAlerts: { ...notify.reviewAlerts, immediatePriorities: next.length ? next : ['critical'] } })
                      }}
                    />
                    {priority === 'critical' ? 'critical 立即' : 'urgent 立即'}
                  </label>
                ))}
              </div>
            </div>
            <Field label="摘要间隔（分钟）">
              <input type="number" min={1} max={1440} value={Math.round(notify.reviewAlerts.digestIntervalSeconds / 60)} onChange={(event) => setNotify({ ...notify, reviewAlerts: { ...notify.reviewAlerts, digestIntervalSeconds: Math.max(60, Math.min(86400, Number(event.target.value) * 60)) } })} className="field" />
            </Field>
            <Field label="单封摘要上限（条）">
              <input type="number" min={1} max={100} value={notify.reviewAlerts.maxDigestItems} onChange={(event) => setNotify({ ...notify, reviewAlerts: { ...notify.reviewAlerts, maxDigestItems: Math.max(1, Math.min(100, Number(event.target.value))) } })} className="field" />
            </Field>
          </div>
        </div>
      </section>

      <div className="flex items-center border-t border-border pt-5">
        <Btn variant="solid" onClick={save} disabled={saving}>{saving ? '保存中…' : '保存通知配置'}</Btn>
        {notice.text && <span className={`ml-3 text-xs ${notice.error ? 'text-danger' : 'text-text-muted'}`}>{notice.text}</span>}
      </div>
    </div>
  )
}
