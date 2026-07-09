import { useEffect, useRef, useState } from 'react'
import { addHost } from '../lib/api'
import type { Host } from '../lib/types'
import { Btn, Field, MStripe, inputCls } from './bmw.tsx'

interface RegisterModalProps {
  open: boolean
  onClose: () => void
  onRegistered: (host: Host) => void
}

export function RegisterModal({ open, onClose, onRegistered }: RegisterModalProps) {
  const [name, setName] = useState('')
  const [address, setAddress] = useState('')
  const [token, setToken] = useState('')
  const [nameErr, setNameErr] = useState('')
  const [addrErr, setAddrErr] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [serverErr, setServerErr] = useState('')
  const nameRef = useRef<HTMLInputElement>(null)

  // Reset form when modal opens
  useEffect(() => {
    if (open) {
      setName('')
      setAddress('')
      setToken('')
      setNameErr('')
      setAddrErr('')
      setServerErr('')
      setSubmitting(false)
      // Focus name field after mount
      setTimeout(() => nameRef.current?.focus(), 50)
    }
  }, [open])

  // ESC closes modal
  useEffect(() => {
    if (!open) return
    function handleKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', handleKey)
    return () => document.removeEventListener('keydown', handleKey)
  }, [open, onClose])

  if (!open) return null

  function validate(): boolean {
    let ok = true
    setNameErr('')
    setAddrErr('')
    setServerErr('')
    if (!name.trim()) {
      setNameErr('名称不能为空')
      ok = false
    }
    if (!address.trim()) {
      setAddrErr('地址不能为空，格式 host:port')
      ok = false
    } else if (!address.includes(':')) {
      setAddrErr('地址必须包含 : (host:port 格式)')
      ok = false
    }
    return ok
  }

  async function handleSubmit() {
    if (!validate()) return
    setSubmitting(true)
    try {
      const host = await addHost(name.trim(), address.trim(), token.trim())
      onRegistered(host)
      onClose()
    } catch (e: unknown) {
      setServerErr(e instanceof Error ? e.message : '注册失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      {/* Scrim */}
      <div
        data-scrim
        className="fixed inset-0 z-40 bg-canvas/80 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Modal panel */}
      <div
        role="dialog"
        aria-modal="true"
        aria-label="注册主机"
        className="fixed left-1/2 top-1/2 z-50 w-[480px] max-w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 border border-line bg-surf1"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header with MStripe accent */}
        <div className="relative border-b border-line px-6 py-5">
          <MStripe className="absolute left-0 top-0 h-[3px] w-full" />
          <div className="flex items-center justify-between">
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-widest text-low">
                HOST REGISTRATION
              </p>
              <h2 className="mt-0.5 text-[18px] font-bold uppercase tracking-tight text-ink">
                注册主机
              </h2>
            </div>
            <button
              type="button"
              aria-label="关闭"
              onClick={onClose}
              className="flex h-8 w-8 items-center justify-center border border-line text-mid transition-colors hover:border-ink hover:text-ink focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-mblue"
            >
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.8">
                <path d="M1 1l10 10M11 1L1 11" />
              </svg>
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="space-y-5 px-6 py-6">
          {/* 名称 */}
          <div>
            <Field label="名称(自定义)">
              <input
                ref={nameRef}
                className={inputCls}
                placeholder="my-server"
                value={name}
                onChange={(e) => {
                  setName(e.target.value)
                  if (nameErr) setNameErr('')
                }}
                autoComplete="off"
                spellCheck={false}
              />
            </Field>
            {nameErr && (
              <p className="mt-1.5 text-[11px] font-semibold text-sred">{nameErr}</p>
            )}
          </div>

          {/* 地址 */}
          <div>
            <Field label="地址(host:port)" hint="例: 192.168.1.100:8080 或 localhost:3000">
              <input
                className={inputCls}
                placeholder="host:port"
                value={address}
                onChange={(e) => {
                  setAddress(e.target.value)
                  if (addrErr) setAddrErr('')
                }}
                autoComplete="off"
                spellCheck={false}
              />
            </Field>
            {addrErr && (
              <p className="mt-1.5 text-[11px] font-semibold text-sred">{addrErr}</p>
            )}
          </div>

          {/* 令牌 */}
          <Field label="令牌(可选)" hint="留空表示无需认证">
            <input
              className={inputCls}
              placeholder="token (可选)"
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="off"
            />
          </Field>

          {/* Server error */}
          {serverErr && (
            <p className="text-[11px] font-semibold text-sred">{serverErr}</p>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-line px-6 py-4">
          <Btn variant="outline" onClick={onClose}>
            取消
          </Btn>
          <button
            type="button"
            disabled={submitting}
            onClick={handleSubmit}
            className="border border-mblue bg-mblue px-5 py-2.5 text-[11px] font-bold uppercase tracking-widest text-ink transition-opacity disabled:opacity-50 hover:opacity-90"
          >
            {submitting ? '注册中…' : '注册'}
          </button>
        </div>
      </div>
    </>
  )
}
