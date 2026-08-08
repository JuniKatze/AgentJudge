import { TOAST_DURATION_MS } from './time-budget'

export type ToastType = 'error' | 'ok' | 'info'
export interface Toast {
  id: number
  msg: string
  type: ToastType
}

let nextId = 0
let items: Toast[] = []
const listeners = new Set<(value: Toast[]) => void>()

function emit() {
  for (const listener of listeners) listener(items)
}

export function toast(msg: string, type: ToastType = 'info') {
  const item: Toast = { id: ++nextId, msg, type }
  items = [...items, item]
  emit()
  setTimeout(() => {
    items = items.filter((value) => value.id !== item.id)
    emit()
  }, TOAST_DURATION_MS)
}

export function currentToasts() {
  return items
}

export function subscribeToToasts(listener: (value: Toast[]) => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
