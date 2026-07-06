import { useEffect, useRef } from 'react'

// A short synthesized beep — no audio asset needed.
function beep() {
  try {
    const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
    const ctx = new Ctx()
    const o = ctx.createOscillator()
    const g = ctx.createGain()
    o.connect(g)
    g.connect(ctx.destination)
    o.type = 'sine'
    o.frequency.value = 880
    g.gain.setValueAtTime(0.0001, ctx.currentTime)
    g.gain.exponentialRampToValueAtTime(0.14, ctx.currentTime + 0.01)
    g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.25)
    o.start()
    o.stop(ctx.currentTime + 0.26)
    o.onended = () => ctx.close()
  } catch {
    /* audio not available — ignore */
  }
}

export function requestNotifyPermission() {
  if ('Notification' in window && Notification.permission === 'default') {
    Notification.requestPermission().catch(() => {})
  }
}

// Title badge + sound + desktop notification whenever the pending-ask count rises.
export function usePendingNotify(pendingCount: number, latestId?: string) {
  const prevCount = useRef(0)
  const prevId = useRef<string | undefined>(undefined)

  useEffect(() => {
    document.title = pendingCount > 0 ? `(${pendingCount}) 守约 SkillGuard · 待处理` : '守约 SkillGuard'
  }, [pendingCount])

  useEffect(() => {
    const isNew = pendingCount > prevCount.current && latestId && latestId !== prevId.current
    if (isNew) {
      beep()
      if ('Notification' in window && Notification.permission === 'granted') {
        try {
          new Notification('守约 SkillGuard · 待人工复核', {
            body: '有新的工具调用需要你裁决（A 批准 / D 拒绝）',
            tag: 'supervision-ask',
          })
        } catch {
          /* ignore */
        }
      }
    }
    prevCount.current = pendingCount
    prevId.current = latestId
  }, [pendingCount, latestId])
}
