import { useEffect, useState } from 'react'

type ToastType = 'error' | 'ok' | 'info'
interface Toast {
  id: number
  msg: string
  type: ToastType
}

let _id = 0
let _items: Toast[] = []
const _listeners = new Set<(t: Toast[]) => void>()

function _emit() {
  for (const l of _listeners) l(_items)
}

export function toast(msg: string, type: ToastType = 'info') {
  const t: Toast = { id: ++_id, msg, type }
  _items = [..._items, t]
  _emit()
  setTimeout(() => {
    _items = _items.filter((x) => x.id !== t.id)
    _emit()
  }, 4200)
}

const ACCENT: Record<ToastType, string> = {
  error: 'border-l-danger',
  ok: 'border-l-success',
  info: 'border-l-primary',
}

export function Toaster() {
  const [items, setItems] = useState<Toast[]>(_items)
  useEffect(() => {
    _listeners.add(setItems)
    return () => {
      _listeners.delete(setItems)
    }
  }, [])

  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2">
      {items.map((t) => (
        <div
          key={t.id}
          role="status"
          className={`pointer-events-auto animate-fade-up border border-border border-l-2 ${ACCENT[t.type]} bg-card px-4 py-2.5 text-[12px] text-text shadow-lg`}
        >
          {t.msg}
        </div>
      ))}
    </div>
  )
}
