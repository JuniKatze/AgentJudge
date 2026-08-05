import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Btn from '../../components/Btn'
import { getConfig, putSystemConfig } from '../../lib/api'
import type { NotifyConfig } from '../../lib/types'
import { Field } from './shared'

const notifyDefaults: NotifyConfig = {
  enabled: false,
  publicBaseUrl: '',
  email: { enabled: false, smtpHost: '', smtpPort: 465, username: '', password: '', useTls: true, from: '', to: [] },
  feishu: { enabled: false, webhook: '' },
}

export default function NotifySettings() {
  const queryClient = useQueryClient()
  const { data } = useQuery({ queryKey: ['system-config'], queryFn: getConfig })
  const [notify, setNotify] = useState<NotifyConfig>(notifyDefaults)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    if (!data) return
    setNotify({ ...notifyDefaults, ...data.notify })
  }, [data])

  const save = async () => {
    await putSystemConfig({ notify })
    setNotice('通知配置已保存')
    await queryClient.invalidateQueries({ queryKey: ['system-config'] })
  }

  return (
    <div className="space-y-10">
      <section>
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-text">通知与集成</h3>
            <p className="mt-1 text-xs text-text-muted">critical/urgent 复核事件发生时通过邮件/飞书推送提醒审计员；签名审批链接为 v2 兼容入口。</p>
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

      <div className="flex items-center border-t border-border pt-5">
        <Btn variant="solid" onClick={save}>保存通知配置</Btn>
        {notice && <span className="ml-3 text-xs text-text-muted">{notice}</span>}
      </div>
    </div>
  )
}
