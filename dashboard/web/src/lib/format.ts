export const fmtTokens = (n?: number) =>
  n == null ? '—' : n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n)

export const fmtBytes = (b?: number) =>
  b == null ? '' : b < 1024 ? b + ' B' : b < 1048576 ? (b / 1024).toFixed(1) + ' KB' : (b / 1048576).toFixed(2) + ' MB'

export const fmtDur = (ms?: number) =>
  ms == null ? '' : ms < 1000 ? ms + 'ms' : (ms / 1000).toFixed(2) + 's'

export const fmtTime = (iso?: string) => {
  if (!iso) return ''
  const d = new Date(iso)
  // new Date('garbage') yields an Invalid Date (NaN) rather than throwing.
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('zh-CN', { hour12: false })
}

// Compact relative time ("12秒前") for live feeds; pair with title={fmtTime(iso)}.
export const fmtRelative = (iso?: string) => {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000))
  if (s < 5) return '刚刚'
  if (s < 60) return `${s}秒前`
  if (s < 3600) return `${Math.floor(s / 60)}分前`
  if (s < 86400) return `${Math.floor(s / 3600)}小时前`
  return `${Math.floor(s / 86400)}天前`
}
