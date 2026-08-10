import { createContext, useContext } from 'react'
import type { UserView as AdminUser } from './api-generated'

export interface AuthState {
  loading: boolean
  initialized: boolean
  error: string
  user: AdminUser | null
  login: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
  refresh: () => Promise<void>
}

export const AuthContext = createContext<AuthState | null>(null)

export function useAuth(): AuthState {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used within AuthProvider')
  return context
}
