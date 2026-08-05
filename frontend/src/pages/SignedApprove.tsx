import { useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import Btn from '../components/Btn'
import { submitSignedDecision } from '../lib/api'
import { toast } from '../lib/toast-store'

export default function SignedApprove() {
  const { hostId, toolCallId } = useParams<{ hostId: string; toolCallId: string }>()
  const [searchParams] = useSearchParams()
  const token = searchParams.get('token') || ''
  const action = searchParams.get('action')
  const [submitting, setSubmitting] = useState(false)
  const [done, setDone] = useState<'allow' | 'deny' | 'error' | null>(null)
  const [error, setError] = useState('')
  const [reason, setReason] = useState('')

  const invalid = !hostId || !toolCallId || !token || !action || !['allow', 'deny'].includes(action)

  // M18: 读取后立即把 token/action 从地址栏清掉,避免留在浏览器历史/日志。
  useEffect(() => {
    if (!token) return
    const url = new URL(window.location.href)
    url.searchParams.delete('token')
    url.searchParams.delete('action')
    window.history.replaceState(null, '', url.toString())
  }, [token])

  const submit = async (decision: 'allow' | 'deny') => {
    setSubmitting(true)
    setError('')
    try {
      await submitSignedDecision({
        host_id: hostId || '',
        tool_call_id: toolCallId || '',
        action: decision,
        token,
        reason: decision === 'allow' ? reason.trim() : '',
      })
      setDone(decision)
      toast(`已提交${decision === 'allow' ? '允许' : '拒绝'}，等待 Pointer 确认执行`, 'ok')
    } catch (exc) {
      setDone('error')
      setError(exc instanceof Error ? exc.message : '提交失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-card px-4">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-sm">
        <h1 className="text-lg font-semibold text-text">AgentJudge 审批</h1>
        {invalid ? (
          <>
            <p className="mt-3 text-sm leading-6 text-text-secondary">链接无效或缺少必要的审批令牌。</p>
            <p className="mt-2 text-xs text-text-muted">请通过邮件/飞书里的最新通知打开审批入口，或到系统内进行审批。</p>
            <div className="mt-5">
              <Link to="/login" className="text-xs text-accent hover:underline">前往系统登录</Link>
            </div>
          </>
        ) : done === 'allow' || done === 'deny' ? (
          <div className="mt-4">
            <p className="text-sm leading-6 text-text-secondary">
              已提交{done === 'allow' ? '允许' : '拒绝'}。该裁决将发送给宿主 Agent 并记录审计；结果以系统内的最终回执为准。
            </p>
          </div>
        ) : (
          <>
            <div className="mt-4 space-y-1 rounded-lg bg-surface-1 p-3 text-xs leading-5">
              <p className="break-all"><span className="text-text-muted">主机：</span><span className="text-text">{hostId}</span></p>
              <p className="break-all"><span className="text-text-muted">事件：</span><span className="font-mono text-text">{toolCallId}</span></p>
              <p><span className="text-text-muted">本次操作：</span>
                <span className={action === 'allow' ? 'font-semibold text-signal-green' : 'font-semibold text-signal-red'}>
                  {action === 'allow' ? '允许执行' : '拒绝执行'}
                </span>
              </p>
            </div>
            <p className="mt-3 text-xs leading-5 text-text-muted">
              该链接为一次性签名审批入口（v2 兼容），15 分钟内有效且只能使用一次，只作用于上面这一条遗留待审批事件。
            </p>
            {action === 'allow' && (
              <label className="mt-3 block text-xs text-text-secondary">
                <span className="mb-1.5 block">放行理由（必填，将写入审计）</span>
                <textarea autoFocus value={reason} onChange={(event) => setReason(event.target.value)} rows={3} className="field" placeholder="说明为什么允许这次操作" />
              </label>
            )}
            {error && <p className="mt-3 rounded-md bg-danger-light px-3 py-2 text-xs leading-5 text-signal-red">{error}</p>}
            <div className="mt-5 flex gap-3">
              <Btn variant="solid" disabled={submitting || (action === 'allow' && !reason.trim())} className="flex-1" onClick={() => void submit('allow')}>
                {submitting && action === 'allow' ? '提交中…' : '允许执行'}
              </Btn>
              <Btn variant="outline" disabled={submitting} className="flex-1" onClick={() => void submit('deny')}>
                {submitting && action === 'deny' ? '提交中…' : '拒绝执行'}
              </Btn>
            </div>
          </>
        )}
      </div>
    </main>
  )
}
