import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getConfig } from '../lib/api'

// First-run guidance: when the Watcher LLM has no API key, every call that gets
// past the deterministic layers fails safe to "ask" (operator). Make that loud
// instead of leaving the operator wondering why everything needs manual review.
export function WatcherBanner() {
  const { data } = useQuery({ queryKey: ['config'], queryFn: getConfig, refetchInterval: 15000 })
  const w = data?.watcher
  if (!w) return null
  const configured = Boolean(w.apiKey) && w.enabled !== false
  if (configured) return null

  return (
    <div className="mb-6 flex items-center justify-between gap-4 border border-samber/40 bg-samber/10 px-5 py-3">
      <div className="flex items-center gap-3">
        <span className="text-[11px] font-bold uppercase tracking-eyebrow text-samber">⚠ Watcher 未配置</span>
        <span className="text-[12px] font-light text-mid">
          AI 研判层未启用 —— 通过前置层的调用将全部转人工。请配置 DeepSeek API Key。
        </span>
      </div>
      <Link
        to="/overview"
        className="shrink-0 border border-samber/50 px-3 py-1.5 text-[11px] font-bold uppercase tracking-label text-samber transition hover:bg-samber/15"
      >
        去设置 →
      </Link>
    </div>
  )
}
