import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { adminAvatarUrl, changeAdminPassword, updateAdminProfile } from '../../lib/api'
import { useAuth } from '../../lib/auth-context'
import { PasswordField } from './shared'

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

  useEffect(() => {
    setAdminUsername(auth.user?.username || '')
    setAvatarDataUrl('')
    setRemoveAvatar(false)
  }, [auth.user?.username, auth.user?.avatarVersion])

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
                <div className="mt-2 text-[11px] text-text-muted">PNG、JPEG 或 WebP，不超过 512KB</div>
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
            <div className="mt-3 text-[11px] text-text-muted">至少 8 个字符；当前浏览器保持登录。</div>
            {(passwordError || passwordNotice) && <div role="status" className={`mt-3 text-xs ${passwordError ? 'text-danger' : 'text-success'}`}>{passwordError || passwordNotice}</div>}
            <button type="submit" disabled={passwordSaving || !currentPassword || newPassword.length < 8 || !confirmPassword} className="mt-4 rounded-md border border-border bg-card px-4 py-2 text-xs font-semibold text-text hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:opacity-50">{passwordSaving ? '正在修改…' : '修改密码'}</button>
          </form>
        </div>
      </section>
    </div>
  )
}
