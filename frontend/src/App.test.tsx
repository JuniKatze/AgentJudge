import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

import { AdminOnly, AdminPage } from './App'
import { AuthContext, type AuthState } from './lib/auth-context'

function auth(role: 'admin' | 'auditor'): AuthState {
  return {
    loading: false,
    initialized: true,
    error: '',
    user: { username: role, role, hasAvatar: false, avatarVersion: '' },
    login: vi.fn(),
    logout: vi.fn(),
    refresh: vi.fn(),
  }
}

function renderGuard(role: 'admin' | 'auditor') {
  return render(
    <AuthContext.Provider value={auth(role)}>
      <MemoryRouter initialEntries={['/admin']}>
        <Routes>
          <Route path="/admin" element={<AdminOnly><div>管理配置</div></AdminOnly>} />
          <Route path="/events" element={<div>事件台账</div>} />
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  )
}

describe('role-based navigation', () => {
  it('redirects an auditor away from mutation-only pages', async () => {
    renderGuard('auditor')
    expect(await screen.findByText('事件台账')).toBeTruthy()
    expect(screen.queryByText('管理配置')).toBeNull()
  })

  it('allows an administrator to open mutation pages', async () => {
    renderGuard('admin')
    expect(await screen.findByText('管理配置')).toBeTruthy()
  })
})

describe('AdminPage guard', () => {
  function renderAdminPage(role: 'admin' | 'auditor') {
    return render(
      <AuthContext.Provider value={auth(role)}>
        <MemoryRouter initialEntries={['/system/users']}>
          <Routes>
            <Route path="/system/users" element={<AdminPage title="用户权限" description="管理账户"><div>账户列表</div></AdminPage>} />
            <Route path="/events" element={<div>事件台账</div>} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    )
  }

  it('keeps read-only pages reachable for auditors', async () => {
    renderAdminPage('auditor')
    expect(await screen.findByText('事件台账')).toBeTruthy()
    expect(screen.queryByText('账户列表')).toBeNull()
  })

  it('renders the admin page for administrators', async () => {
    renderAdminPage('admin')
    expect(await screen.findByText('用户权限')).toBeTruthy()
    expect(screen.getByText('账户列表')).toBeTruthy()
  })
})
