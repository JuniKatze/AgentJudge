import { useEffect, useState } from 'react'
import { currentToasts, subscribeToToasts } from './toast-store'
import type { Toast, ToastType } from './toast-store'

const ACCENT: Record<ToastType, string> = {
  error: 'border-l-signal-red',
  ok: 'border-l-signal-green',
  info: 'border-l-accent',
}

export function Toaster() {
  const [items, setItems] = useState<Toast[]>(currentToasts())
  useEffect(() => {
    return subscribeToToasts(setItems)
  }, [])

  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2">
      {items.map((t) => (
        <div
          key={t.id}
          role="status"
          className={`pointer-events-auto animate-fade-up border border-border border-l-2 ${ACCENT[t.type]} bg-surface-1 px-4 py-2.5 text-[12px] text-text `}
        >
          {t.msg}
        </div>
      ))}
    </div>
  )
}
