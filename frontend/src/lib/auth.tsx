import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { getAuthStatus, login as loginRequest, logout as logoutRequest } from './api'
import type { UserView as AdminUser } from './api-generated'
import { AuthContext } from './auth-context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [loading, setLoading] = useState(true)
  const [initialized, setInitialized] = useState(true)
  const [user, setUser] = useState<AdminUser | null>(null)
  const [error, setError] = useState('')

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      const status = await getAuthStatus()
      setError('')
      setInitialized(status.initialized)
      setUser((status.authenticated && status.user) || null)
    } catch (cause) {
      setUser(null)
      setError(cause instanceof Error ? cause.message : '无法连接后端服务')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    sessionStorage.removeItem('agentjudge.token')
    void refresh()
    const unauthorized = () => setUser(null)
    window.addEventListener('agentjudge:unauthorized', unauthorized)
    return () => window.removeEventListener('agentjudge:unauthorized', unauthorized)
  }, [refresh])

  const login = useCallback(async (username: string, password: string) => {
    const result = await loginRequest(username, password)
    setError('')
    setInitialized(true)
    setUser(result.user)
  }, [])

  const logout = useCallback(async () => {
    try {
      await logoutRequest()
    } finally {
      setUser(null)
    }
  }, [])

  const value = useMemo(
    () => ({ loading, initialized, error, user, login, logout, refresh }),
    [loading, initialized, error, user, login, logout, refresh],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
