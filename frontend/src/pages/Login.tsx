import { useEffect, useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import Icon from '../components/Icon'
import brandLogo from '../assets/brand-logo.jpg'
import { getSsoStatus, ldapLogin } from '../lib/api'
import { useAuth } from '../lib/auth-context'

export default function Login() {
  const { loading, initialized, user, login, refresh } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [username, setUsername] = useState('admin')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [sso, setSso] = useState<{ oidc: boolean; ldap: boolean }>({ oidc: false, ldap: false })
  const [ldapMode, setLdapMode] = useState(false)
  const [ldapUsername, setLdapUsername] = useState('')
  const [ldapPassword, setLdapPassword] = useState('')
  const [ssoSubmitting, setSsoSubmitting] = useState(false)

  useEffect(() => {
    document.title = '登录 · AgentJudge'
    return () => { document.title = 'AgentJudge' }
  }, [])

  useEffect(() => {
    getSsoStatus().then(setSso).catch(() => {})
  }, [])

  if (!loading && user) {
    const from = (location.state as { from?: string } | null)?.from || '/supervision/approvals'
    return <Navigate to={from} replace />
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!initialized || submitting) return
    setSubmitting(true)
    setError('')
    try {
      await login(username, password)
      const from = (location.state as { from?: string } | null)?.from || '/supervision/approvals'
      navigate(from, { replace: true })
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '登录失败')
    } finally {
      setSubmitting(false)
    }
  }

  const submitLdap = async (event: FormEvent) => {
    event.preventDefault()
    if (ssoSubmitting) return
    setSsoSubmitting(true)
    setError('')
    try {
      await ldapLogin(ldapUsername, ldapPassword)
      await refresh()
      const from = (location.state as { from?: string } | null)?.from || '/supervision/approvals'
      navigate(from, { replace: true })
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'LDAP 登录失败')
    } finally {
      setSsoSubmitting(false)
    }
  }

  return (
    <main className="grid min-h-screen bg-card lg:grid-cols-[minmax(360px,42%)_1fr]" data-testid="page-login">
      <section className="relative hidden overflow-hidden border-r border-border bg-surface-0 px-12 py-10 lg:flex lg:flex-col">
        <div className="flex items-center gap-3">
          <img src={brandLogo} alt="" className="h-9 w-9 rounded-lg object-cover" />
          <span className="text-lg font-bold tracking-[-0.025em]">AgentJudge</span>
        </div>
        <div className="my-auto max-w-md">
          <p className="text-[11px] font-semibold tracking-[0.14em] text-primary">SUPERVISION ACCESS</p>
          <h1 className="mt-4 text-[34px] font-semibold leading-[1.2] tracking-[-0.035em] text-text">进入 Agent 监管边界</h1>
          <p className="mt-4 max-w-sm text-sm leading-7 text-text-secondary">登录后才能查看事件、提交审批或修改监管策略。退出系统会立即撤销当前会话。</p>
          <div className="mt-10 border-l border-primary/35 pl-6">
            {[
              ['01', 'OpenClaw', '产生工具调用'],
              ['02', 'Pointer', '拦截并等待裁决'],
              ['03', 'AgentJudge', '记录并执行监管决策'],
            ].map(([step, label, detail]) => (
              <div key={step} className="relative mb-6 last:mb-0">
                <span className="absolute -left-[29px] top-1 h-1.5 w-1.5 rounded-full bg-primary ring-4 ring-primary-pale" />
                <div className="flex items-baseline gap-3"><span className="font-mono text-[10px] text-text-muted">{step}</span><span className="text-sm font-semibold text-text">{label}</span></div>
                <div className="ml-8 mt-1 text-xs text-text-muted">{detail}</div>
              </div>
            ))}
          </div>
        </div>
        <div className="text-[11px] text-text-muted">单管理员访问 · 审批默认 fail-closed</div>
      </section>

      <section className="flex min-h-screen items-center justify-center px-6 py-10 sm:px-10">
        <div className="w-full max-w-[360px]">
          <div className="mb-10 flex items-center gap-3 lg:hidden">
            <img src={brandLogo} alt="" className="h-9 w-9 rounded-lg object-cover" />
            <span className="text-lg font-bold">AgentJudge</span>
          </div>
          <div className="mb-8">
            <h2 className="text-2xl font-semibold tracking-[-0.025em] text-text">管理员登录</h2>
            <p className="mt-2 text-sm text-text-secondary">使用系统管理员账户继续。</p>
          </div>

          {!initialized && !loading ? (
            <div className="rounded-lg border border-warning/30 bg-warning-light p-4">
              <div className="flex items-start gap-3"><Icon name="warning" size={17} className="mt-0.5 shrink-0 text-warning" /><div><div className="text-sm font-semibold text-text">管理员尚未初始化</div><p className="mt-1 text-xs leading-5 text-text-secondary">请在 AgentJudge 服务器执行：</p><code className="mt-3 block rounded-md border border-warning/20 bg-card px-3 py-2 font-mono text-xs text-text">make admin-init</code></div></div>
            </div>
          ) : (
            <>
              <form onSubmit={ldapMode ? submitLdap : submit} className="space-y-5">
                <label className="block"><span className="mb-2 block text-xs font-medium text-text-secondary">用户名</span><input autoFocus autoComplete="username" value={ldapMode ? ldapUsername : username} onChange={(event) => ldapMode ? setLdapUsername(event.target.value) : setUsername(event.target.value)} className="field h-11" /></label>
                <label className="block"><span className="mb-2 block text-xs font-medium text-text-secondary">密码</span><div className="relative"><input type={showPassword ? 'text' : 'password'} autoComplete="current-password" value={ldapMode ? ldapPassword : password} onChange={(event) => ldapMode ? setLdapPassword(event.target.value) : setPassword(event.target.value)} className="field h-11 pr-11" /><button type="button" onClick={() => setShowPassword((value) => !value)} className="absolute right-1 top-1 flex h-9 w-9 items-center justify-center rounded-md text-text-muted hover:bg-bg-subtle hover:text-primary" aria-label={showPassword ? '隐藏密码' : '显示密码'}><Icon name={showPassword ? 'eye-off' : 'eye'} size={15} /></button></div></label>
                {error && <div role="alert" className="rounded-md border border-danger/20 bg-danger-light px-3 py-2.5 text-xs leading-5 text-danger">{error}</div>}
                <button type="submit" disabled={loading || submitting || ssoSubmitting || !((ldapMode ? ldapUsername : username).trim()) || !(ldapMode ? ldapPassword : password)} className="flex h-11 w-full items-center justify-center rounded-md bg-primary text-sm font-semibold text-white transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50">{ssoSubmitting ? '正在登录…' : (ldapMode ? 'LDAP 登录' : '登录')}</button>
              </form>
              <div className="mt-4 space-y-2">
                {sso.oidc && <a href="/api/auth/oidc/authorize" className="flex h-11 w-full items-center justify-center rounded-md border border-border text-sm text-text-secondary transition-colors hover:border-primary hover:text-primary">使用企业 SSO 登录</a>}
                {sso.ldap && !ldapMode && <button type="button" onClick={() => setLdapMode(true)} className="flex h-11 w-full items-center justify-center rounded-md border border-border text-sm text-text-secondary transition-colors hover:border-primary hover:text-primary">使用 LDAP 登录</button>}
                {sso.ldap && ldapMode && <button type="button" onClick={() => setLdapMode(false)} className="flex h-9 w-full items-center justify-center rounded-md text-xs text-text-muted hover:text-primary">返回本地登录</button>}
              </div>
            </>
          )}
          <p className="mt-8 border-t border-border pt-5 text-[11px] leading-5 text-text-muted">短暂断网会保留 20 秒重连宽限；主动退出会立即撤销会话。</p>
        </div>
      </section>
    </main>
  )
}
