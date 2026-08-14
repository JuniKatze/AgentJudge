import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { adminAvatarUrl, changeAdminPassword, createUser, listUsers, resetUserPassword, updateAdminProfile, updateUserActive } from '../../lib/api'
import { useAuth } from '../../lib/auth-context'
import type { UserView as AdminUser } from '../../lib/api-generated'
import { PasswordField } from './shared'
import { useDialogFocus } from '../../lib/dialog'

export default function AccountSettings() {
  const auth = useAuth()
  const avatarInput = useRef<HTMLInputElement>(null)
  const [adminUsername, setAdminUsername] = useState('')
  const [avatarDataUrl, setAvatarDataUrl] = useState('')
  const [removeAvatar, setRemoveAvatar] = useState(false)
  const [profileSaving, setProfileSaving] = useState(false)
  const [profileNotice, setProfileNotice] = useState('')
  const [profileError, setProfileError] = useState('')
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [passwordSaving, setPasswordSaving] = useState(false)
  const [passwordNotice, setPasswordNotice] = useState('')
  const [passwordError, setPasswordError] = useState('')
  const [users, setUsers] = useState<AdminUser[]>([])
  const [newUsername, setNewUsername] = useState('')
  const [newUserPassword, setNewUserPassword] = useState('')
  const [newRole, setNewRole] = useState<'auditor' | 'admin'>('auditor')
  const [userNotice, setUserNotice] = useState('')
  const [userError, setUserError] = useState('')
  const [resetTarget, setResetTarget] = useState<AdminUser | null>(null)
  const [resetValue, setResetValue] = useState('')
  const [resetSaving, setResetSaving] = useState(false)
  const resetDialogRef = useRef<HTMLDivElement>(null)
  useDialogFocus(resetDialogRef, Boolean(resetTarget), () => setResetTarget(null), resetSaving)
  const isAdmin = !auth.user?.role || auth.user.role === 'admin'

  useEffect(() => {
    setAdminUsername(auth.user?.username || '')
    setAvatarDataUrl('')
    setRemoveAvatar(false)
  }, [auth.user?.username, auth.user?.avatarVersion])

  const refreshUsers = async () => {
    try {
      const result = await listUsers()
      setUsers(result.users)
    } catch (error) {
      setUserError(error instanceof Error ? error.message : '账户列表加载失败')
    }
  }

  useEffect(() => {
    if (isAdmin) void refreshUsers()
  }, [isAdmin])

  const createUserNow = async () => {
    setUserNotice('')
    setUserError('')
    try {
      await createUser(newUsername, newUserPassword, newRole)
      setNewUsername('')
      setNewUserPassword('')
      setUserNotice('已创建账户')
      await refreshUsers()
    } catch (error) {
      setUserError(error instanceof Error ? error.message : '创建失败')
    }
  }

  const toggleActive = async (userId: number, active: boolean) => {
    try {
      await updateUserActive(userId, active)
      await refreshUsers()
    } catch (error) {
      setUserError(error instanceof Error ? error.message : '账户状态更新失败')
    }
  }

  const resetPassword = async () => {
    if (!resetTarget?.userId || resetValue.length < 8 || resetSaving) return
    setResetSaving(true)
    try {
      await resetUserPassword(resetTarget.userId, resetValue)
      setUserNotice('密码已重置')
      setResetTarget(null)
      setResetValue('')
    } catch (error) {
      setUserError(error instanceof Error ? error.message : '重置失败')
    } finally {
      setResetSaving(false)
    }
  }

  const chooseAvatar = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    setProfileNotice('')
    setProfileError('')
    if (!file) return
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
      setProfileError('头像仅支持 PNG、JPEG 或 WebP')
      return
    }
    if (file.size > 512 * 1024) {
      setProfileError('头像不能超过 512KB')
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      setAvatarDataUrl(String(reader.result || ''))
      setRemoveAvatar(false)
    }
    reader.onerror = () => setProfileError('无法读取头像文件')
    reader.readAsDataURL(file)
  }

  const saveProfile = async (event: FormEvent) => {
    event.preventDefault()
    if (profileSaving) return
    setProfileSaving(true)
    setProfileNotice('')
    setProfileError('')
    try {
      await updateAdminProfile({
        username: adminUsername,
        ...(avatarDataUrl ? { avatarDataUrl } : {}),
        ...(removeAvatar ? { removeAvatar: true } : {}),
      })
      await auth.refresh()
      setAvatarDataUrl('')
      setRemoveAvatar(false)
      setProfileNotice('管理员资料已更新')
    } catch (error) {
      setProfileError(error instanceof Error ? error.message : '保存失败')
    } finally {
      setProfileSaving(false)
    }
  }

  const savePassword = async (event: FormEvent) => {
    event.preventDefault()
    if (passwordSaving) return
    setPasswordSaving(true)
    setPasswordNotice('')
    setPasswordError('')
    try {
      await changeAdminPassword({ currentPassword, newPassword, confirmPassword })
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setPasswordNotice('密码已更新；其他登录会话已退出')
    } catch (error) {
      setPasswordError(error instanceof Error ? error.message : '密码修改失败')
    } finally {
      setPasswordSaving(false)
    }
  }

  const avatarPreview = avatarDataUrl || (!removeAvatar && auth.user?.hasAvatar && auth.user ? adminAvatarUrl(auth.user) : '')
  const adminInitial = (adminUsername.trim().charAt(0) || 'A').toUpperCase()

  return (
    <div className="space-y-10">
      <section>
        <div className="mb-5">
          <h3 className="text-sm font-semibold text-text">管理员账户</h3>
          <p className="mt-1 text-xs text-text-muted">修改管理员用户名、头像和密码；修改密码后，其他登录会话会立即退出。</p>
        </div>
        <div className="grid gap-8 xl:grid-cols-2">
          <form onSubmit={saveProfile} className="max-w-xl">
            <h4 className="mb-4 text-xs font-semibold text-text-secondary">资料</h4>
            <div className="flex items-center gap-4 border-b border-border pb-5">
              {avatarPreview
                ? <img src={avatarPreview} alt="管理员头像预览" className="h-14 w-14 rounded-full border border-border object-cover" />
                : <span className="flex h-14 w-14 items-center justify-center rounded-full bg-primary text-lg font-semibold text-white">{adminInitial}</span>}
              <div>
                <div className="flex flex-wrap gap-2">
                  <button type="button" onClick={() => avatarInput.current?.click()} className="rounded-md border border-border bg-card px-3 py-2 text-xs text-text-secondary hover:border-border-strong hover:text-primary">选择头像</button>
                  {(avatarPreview || auth.user?.hasAvatar) && <button type="button" onClick={() => { setAvatarDataUrl(''); setRemoveAvatar(true); setProfileError(''); setProfileNotice('') }} className="rounded-md px-3 py-2 text-xs text-text-muted hover:bg-danger-light hover:text-danger">移除</button>}
                </div>
                <div className="mt-2 text-[14px] text-text-muted">PNG、JPEG 或 WebP，不超过 512KB</div>
                <input ref={avatarInput} type="file" accept="image/png,image/jpeg,image/webp" onChange={chooseAvatar} className="hidden" />
              </div>
            </div>
            <label className="mt-5 block max-w-sm text-xs text-text-secondary"><span className="mb-2 block">用户名</span><input value={adminUsername} onChange={(event) => { setAdminUsername(event.target.value); setProfileError(''); setProfileNotice('') }} autoComplete="username" className="field" /></label>
            {(profileError || profileNotice) && <div role="status" className={`mt-3 text-xs ${profileError ? 'text-danger' : 'text-success'}`}>{profileError || profileNotice}</div>}
            <button type="submit" disabled={profileSaving || adminUsername.trim().length < 2} className="mt-4 rounded-md bg-primary px-4 py-2 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50">{profileSaving ? '正在保存…' : '保存资料'}</button>
          </form>

          <form onSubmit={savePassword} className="max-w-xl xl:border-l xl:border-border xl:pl-8">
            <h4 className="mb-4 text-xs font-semibold text-text-secondary">修改密码</h4>
            <div className="grid max-w-sm gap-4">
              <PasswordField label="当前密码" value={currentPassword} onChange={setCurrentPassword} autoComplete="current-password" />
              <PasswordField label="新密码" value={newPassword} onChange={setNewPassword} autoComplete="new-password" />
              <PasswordField label="确认新密码" value={confirmPassword} onChange={setConfirmPassword} autoComplete="new-password" />
            </div>
            <div className="mt-3 text-[14px] text-text-muted">至少 8 个字符；当前浏览器保持登录。</div>
            {(passwordError || passwordNotice) && <div role="status" className={`mt-3 text-xs ${passwordError ? 'text-danger' : 'text-success'}`}>{passwordError || passwordNotice}</div>}
            <button type="submit" disabled={passwordSaving || !currentPassword || newPassword.length < 8 || !confirmPassword} className="mt-4 rounded-md border border-border bg-card px-4 py-2 text-xs font-semibold text-text hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-50">{passwordSaving ? '正在修改…' : '修改密码'}</button>
          </form>
        </div>
      </section>

      {isAdmin && (
        <section>
          <div className="mb-4">
            <h3 className="text-sm font-semibold text-text">账户与权限</h3>
            <p className="mt-1 text-xs text-text-muted">安全审计员负责查看事件并记录事后复核；管理员还可修改系统配置和管理账户。停用账户会立即使其会话失效。</p>
          </div>
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full min-w-[520px] text-xs">
              <thead>
                <tr className="border-b border-border bg-surface-2 text-left text-text-secondary">
                  <th className="px-3 py-2.5 font-medium">用户名</th>
                  <th className="px-3 py-2.5 font-medium">角色</th>
                  <th className="px-3 py-2.5 font-medium">状态</th>
                  <th className="px-3 py-2.5 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.userId} className="border-b border-border last:border-0">
                    <td className="px-3 py-2.5 text-text">{user.username}</td>
                    <td className="px-3 py-2.5 text-text-secondary">
                      {user.role === 'admin' ? '管理员' : '安全审计员'}
                    </td>
                    <td className="px-3 py-2.5">
                      <span className={`rounded px-1.5 py-0.5 text-[14px] font-semibold ${user.active === false ? 'bg-surface-2 text-text-muted' : 'bg-success-light text-signal-green'}`}>
                        {user.active === false ? '已停用' : '启用'}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        {user.role !== 'admin' && (
                          <button type="button" onClick={() => void toggleActive(user.userId!, user.active === false)} className="rounded-md border border-border px-2.5 py-1.5 text-sm text-text-secondary hover:border-primary hover:text-primary">
                            {user.active === false ? '启用' : '停用'}
                          </button>
                        )}
                        {user.userId !== auth.user?.userId && (
                          <button type="button" onClick={() => { setResetTarget(user); setResetValue(''); setUserError('') }} className="rounded-md border border-border px-2.5 py-1.5 text-sm text-text-secondary hover:border-primary hover:text-primary">重置密码</button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-4 grid gap-3 rounded-lg border border-border bg-surface-1 p-4 md:grid-cols-[1fr_1fr_150px_auto] md:items-end">
            <label className="text-xs text-text-secondary"><span className="mb-1.5 block">用户名</span><input value={newUsername} onChange={(event) => setNewUsername(event.target.value)} className="field" placeholder="如 ops-zhang" /></label>
            <label className="text-xs text-text-secondary"><span className="mb-1.5 block">初始密码</span><input type="password" value={newUserPassword} onChange={(event) => setNewUserPassword(event.target.value)} className="field" placeholder="至少 8 位" /></label>
            <label className="text-xs text-text-secondary"><span className="mb-1.5 block">角色</span>
              <select value={newRole} onChange={(event) => setNewRole(event.target.value as 'auditor' | 'admin')} className="field">
                <option value="auditor">安全审计员</option>
                <option value="admin">管理员</option>
              </select>
            </label>
            <button type="button" disabled={newUsername.trim().length < 2 || newUserPassword.length < 8} onClick={() => void createUserNow()} className="rounded-md bg-primary px-4 py-2 text-xs font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:opacity-50">创建账户</button>
          </div>
          {(userNotice || userError) && <div className={`mt-3 text-xs ${userError ? 'text-danger' : 'text-success'}`}>{userError || userNotice}</div>}
        </section>
      )}
      {resetTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4" onClick={() => { if (!resetSaving) setResetTarget(null) }}>
          <div ref={resetDialogRef} role="dialog" aria-modal="true" aria-labelledby="reset-password-title" tabIndex={-1} className="w-full max-w-sm rounded-lg border border-border bg-card p-5 shadow-xl" onClick={(event) => event.stopPropagation()}>
            <h3 id="reset-password-title" className="text-sm font-semibold text-text">重置账户密码</h3>
            <p className="mt-1 text-xs text-text-muted">账户：{resetTarget.username}</p>
            <label className="mt-4 block text-xs text-text-secondary"><span className="mb-1.5 block">新密码</span><input autoFocus type="password" autoComplete="new-password" value={resetValue} onChange={(event) => setResetValue(event.target.value)} className="field" placeholder="至少 8 位" /></label>
            <div className="mt-4 flex justify-end gap-2"><button type="button" disabled={resetSaving} onClick={() => setResetTarget(null)} className="rounded-md border border-border px-3 py-2 text-xs text-text-secondary">取消</button><button type="button" disabled={resetSaving || resetValue.length < 8} onClick={() => void resetPassword()} className="rounded-md bg-primary px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">{resetSaving ? '重置中…' : '确认重置'}</button></div>
          </div>
        </div>
      )}
    </div>
  )
}
