import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { getAuthStatus, login as loginRequest, logout as logoutRequest } from './api'
import type { AdminUser } from './types'
import { AuthContext } from './auth-context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [loading, setLoading] = useState(true)
  const [initialized, setInitialized] = useState(true)
  const [user, setUser] = useState<AdminUser | null>(null)

  const refresh = useCallback(async () => {
    try {
      const status = await getAuthStatus()
      setInitialized(status.initialized)
      setUser(status.authenticated ? status.user : null)
    } catch {
      setUser(null)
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
    () => ({ loading, initialized, user, login, logout, refresh }),
    [loading, initialized, user, login, logout, refresh],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
