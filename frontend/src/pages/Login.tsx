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
  const { loading, initialized, error: authError, user, login, refresh } = useAuth()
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
  const [ssoStatusError, setSsoStatusError] = useState(false)

  useEffect(() => {
    document.title = '登录 · AgentJudge'
    return () => { document.title = 'AgentJudge' }
  }, [])

  useEffect(() => {
    getSsoStatus().then(setSso).catch(() => setSsoStatusError(true))
  }, [])

  if (!loading && user) {
    const from = (location.state as { from?: string } | null)?.from || '/events'
    return <Navigate to={from} replace />
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!initialized || submitting) return
    setSubmitting(true)
    setError('')
    try {
      await login(username, password)
      const from = (location.state as { from?: string } | null)?.from || '/events'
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
      const from = (location.state as { from?: string } | null)?.from || '/events'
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
      <div className="login-ambient" aria-hidden="true">
        <span className="login-boundary-word">AGENT</span>
        <span className="login-light-plane" />
        <span className="login-wash" />
        <span className="login-signal-haze" />
        <span className="login-horizon-glow" />

        <svg className="login-agent-map" viewBox="0 0 820 560" fill="none">
          <path className="login-map-link" d="M392 273L155 127M392 273L117 361M392 273L306 485M392 273L665 132M392 273L693 361" />
          <path className="login-map-flow" d="M155 127L392 273L665 132M117 361L392 273L693 361M306 485L392 273" />
          <g transform="translate(105 103)"><path className="login-map-node" d="M8 0H91L99 8V40H8L0 32V8Z" /><text x="15" y="19">MODEL</text><text className="login-map-micro" x="15" y="31">REASONING</text></g>
          <g transform="translate(67 337)"><path className="login-map-node login-map-node-accent" d="M8 0H91L99 8V40H8L0 32V8Z" /><text x="15" y="19">POLICY</text><text className="login-map-micro" x="15" y="31">PRE-CHECK</text></g>
          <g transform="translate(256 461)"><path className="login-map-node" d="M8 0H91L99 8V40H8L0 32V8Z" /><text x="15" y="19">MEMORY</text><text className="login-map-micro" x="15" y="31">CONTEXT</text></g>
          <g transform="translate(615 108)"><path className="login-map-node" d="M8 0H91L99 8V40H8L0 32V8Z" /><text x="15" y="19">TOOLS</text><text className="login-map-micro" x="15" y="31">EXECUTION</text></g>
          <g transform="translate(643 337)"><path className="login-map-node login-map-node-accent" d="M8 0H91L99 8V40H8L0 32V8Z" /><text x="15" y="19">AUDIT</text><text className="login-map-micro" x="15" y="31">TRACE</text></g>
          <g transform="translate(349 226)"><path className="login-map-hub" d="M18 0H68L86 18V76L68 94H18L0 76V18Z" /><path className="login-map-hub-inner" d="M31 24H55L66 35V59L55 70H31L20 59V35Z" /><text x="21" y="49">AGENT</text><text className="login-map-micro" x="24" y="62">CONTROL</text></g>
        </svg>

        <svg className="login-contours" viewBox="0 0 900 700" fill="none">
          <path d="M920 55C706-17 566 42 507 155c-71 135 11 229-64 346-63 99-188 133-395 111" stroke="currentColor" />
          <path d="M923 106C749 46 623 88 565 181c-72 117-9 206-73 313-64 107-201 154-401 139" stroke="currentColor" />
          <path d="M929 165C786 114 678 145 624 220c-68 95-25 178-82 276-59 101-182 159-358 164" stroke="currentColor" />
          <path d="M933 226C823 186 730 210 682 270c-63 78-37 150-88 238-51 88-157 146-309 161" stroke="currentColor" />
        </svg>
      </div>

      <header className="login-topbar">
        <div className="login-brand">
          <img src={brandLogo} alt="" />
          <span><strong>AgentJudge</strong><small>SUPERVISION CONSOLE</small></span>
        </div>
        <div className="login-system-status">{loading ? 'BOUNDARY CHECK' : authError ? 'BACKEND UNREACHABLE' : 'AUTH CHANNEL READY'}</div>
      </header>

      <section className="login-hero" aria-label="AgentJudge 监管说明">
        <div className="login-eyebrow">CONTROL BEFORE EXECUTION</div>
        <h1>
          <span>越过边界之前，</span>
          <em><small>先接受</small><strong>裁决</strong><b>。</b></em>
        </h1>
        <p>每一次工具调用都在执行前由规则与 Watcher 自动裁决。异常默认阻断，需要复核的事件进入事后审计，全部决策保留可追溯记录。</p>
      </section>

      <section className="login-process" aria-label="监管流程">
        {PROCESS_STEPS.map((step) => (
          <article className="login-step-card" key={step.number}>
            <span className="login-step-number">{step.number}</span>
            <code>{step.code}</code>
            <strong>{step.name}</strong>
            <p>{step.detail}</p>
          </article>
        ))}
      </section>

      <section className="login-form-wrap" aria-label="登录">
        <div className="login-card">
          <div className="login-card-head">
            <div className="login-card-kicker"><span>AGENT ACCESS</span><code>AJ / 01</code></div>
            <div className="login-card-title"><h2>进入监管工作区</h2><span className="login-gate-mark" aria-hidden="true"><i /><i /><i /></span></div>
          </div>

          {authError && !loading ? (
            <div className="login-init-state" role="alert">
              <span className="login-init-icon"><Icon name="warning" size={18} /></span>
              <div>
                <strong>后端服务不可用</strong>
                <p>{authError}</p>
                <button type="button" className="login-retry" onClick={() => void refresh()}>重新连接</button>
              </div>
            </div>
          ) : !initialized && !loading ? (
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
                {ssoStatusError && <div role="status" className="login-error">单点登录状态暂时不可用；本地账户登录不受影响。</div>}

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
        </div>
      </section>

      <footer className="login-footer"><span>ROLE-BASED ACCESS</span><span>AGENTJUDGE / AJ-01</span></footer>
    </main>
  )
}
