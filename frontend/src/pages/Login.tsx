import { useEffect, useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import Icon from '../components/Icon'
import brandLogo from '../assets/brand-logo.jpg'
import { getSsoStatus, ldapLogin } from '../lib/api'
import { useAuth } from '../lib/auth-context'
import './Login.css'

const PROCESS_STEPS = [
  { number: '01', code: 'REQUEST', name: '宿主 Agent', detail: '发起工具调用' },
  { number: '02', code: 'GATE', name: 'Pointer', detail: '拦截并等待裁决' },
  { number: '03', code: 'DECISION', name: 'AgentJudge', detail: '返回并记录监管决策' },
]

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

  const activeUsername = ldapMode ? ldapUsername : username
  const activePassword = ldapMode ? ldapPassword : password

  return (
    <main className="login-page" data-testid="page-login">
      <section className="login-brand-panel" aria-label="AgentJudge 监管流程">
        <div className="login-ambient" aria-hidden="true">
          <span className="login-halo" />
          <span className="login-wash" />
          <svg className="login-contours" viewBox="0 0 600 620" fill="none">
            <path d="M612 33C471-3 358 34 304 110c-67 94-1 174-54 263-47 80-149 106-261 106" stroke="currentColor" />
            <path d="M620 72c-119-30-219 2-270 68-65 83-12 159-63 246-48 81-151 119-273 116" stroke="currentColor" />
            <path d="M623 114c-98-26-187 2-236 60-61 73-24 143-72 226-47 80-147 127-269 127" stroke="currentColor" />
            <path d="M628 159c-80-22-158 1-203 51-58 65-35 128-80 207-45 78-139 132-256 139" stroke="currentColor" />
          </svg>
        </div>

        <header className="login-topbar">
          <div className="login-brand">
            <img src={brandLogo} alt="" />
            <span>
              <strong>AgentJudge</strong>
              <small>SUPERVISION CONSOLE</small>
            </span>
          </div>
        </header>

        <div className="login-hero">
          <div className="login-hero-copy">
            <div className="login-eyebrow">CONTROL BEFORE EXECUTION</div>
            <h1 className="login-headline">
              <span className="login-headline-plain">工具执行之前，</span>
              <span className="login-headline-art">先经过<em>监管边界</em>。</span>
            </h1>
            <p className="login-lead">工具调用在执行前进入监管流程，由 Watcher Agent 自动裁决；需要复核的调用进入审计队列，决策应用后保留事件与审计记录。</p>
          </div>

          <div className="login-process">
            {PROCESS_STEPS.map((step) => (
              <article className="login-step-card" key={step.number}>
                <span className="login-step-number">{step.number}</span>
                <code>{step.code}</code>
                <strong>{step.name}</strong>
                <p>{step.detail}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="login-form-panel" aria-label="登录">
        <div className="login-form-wrap">
          <div className="login-mobile-brand">
            <img src={brandLogo} alt="" />
            <strong>AgentJudge</strong>
          </div>

          <div className="login-card-stack">
            <div className="login-card">
              {!initialized && !loading ? (
                <div className="login-init-state" role="status">
                  <span className="login-init-icon"><Icon name="warning" size={18} /></span>
                  <div>
                    <strong>系统尚未初始化</strong>
                    <p>请在 AgentJudge 服务器执行：</p>
                    <code>make admin-init</code>
                  </div>
                </div>
              ) : (
                <>
                  <form onSubmit={ldapMode ? submitLdap : submit} className="login-form">
                    <label className="login-field-row">
                      <span className="login-field-label"><span>用户名</span><small>{ldapMode ? 'LDAP USER' : 'USER'}</small></span>
                      <span className="login-input-wrap">
                        <input
                          autoFocus
                          autoComplete="username"
                          value={activeUsername}
                          onChange={(event) => ldapMode ? setLdapUsername(event.target.value) : setUsername(event.target.value)}
                        />
                        <span className="login-input-action login-input-icon" aria-hidden="true"><Icon name="user" size={16} /></span>
                      </span>
                    </label>

                    <label className="login-field-row">
                      <span className="login-field-label"><span>密码</span><small>PASSWORD</small></span>
                      <span className="login-input-wrap">
                        <input
                          type={showPassword ? 'text' : 'password'}
                          autoComplete="current-password"
                          value={activePassword}
                          placeholder="输入访问密码"
                          onChange={(event) => ldapMode ? setLdapPassword(event.target.value) : setPassword(event.target.value)}
                        />
                        <button
                          type="button"
                          onClick={() => setShowPassword((value) => !value)}
                          className="login-input-action"
                          aria-label={showPassword ? '隐藏密码' : '显示密码'}
                        >
                          <Icon name={showPassword ? 'eye-off' : 'eye'} size={16} />
                        </button>
                      </span>
                    </label>

                    {error && <div role="alert" className="login-error">{error}</div>}

                    <button
                      type="submit"
                      disabled={loading || submitting || ssoSubmitting || !activeUsername.trim() || !activePassword}
                      className="login-submit"
                    >
                      {submitting || ssoSubmitting ? '正在登录…' : (ldapMode ? 'LDAP 登录' : '登录')}
                    </button>
                  </form>

                  {(sso.oidc || sso.ldap) && (
                    <div className="login-alternatives">
                      {sso.oidc && <a href="/api/auth/oidc/authorize">使用企业 SSO 登录</a>}
                      {sso.ldap && !ldapMode && <button type="button" onClick={() => { setLdapMode(true); setError('') }}>使用 LDAP 登录</button>}
                      {sso.ldap && ldapMode && <button type="button" className="login-back" onClick={() => { setLdapMode(false); setError('') }}>返回本地登录</button>}
                    </div>
                  )}
                </>
              )}

              <p className="login-session-note">
                <Icon name="shield" size={14} />
                <span>短暂断网会保留 20 秒重连宽限；主动退出会立即撤销当前会话。</span>
              </p>
            </div>
          </div>

          <footer className="login-form-footer"><span>ROLE-BASED ACCESS</span><span>AGENTJUDGE</span></footer>
        </div>
      </section>
    </main>
  )
}
