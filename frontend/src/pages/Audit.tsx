import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { AnimatePresence } from 'motion/react'
import PageHeader from '../components/PageHeader'
import { auditExportUrl } from '../lib/api'
import { SessionInspector, SessionsView, OverviewView } from '../components/audit/views'

type View = 'sessions' | 'overview'

export default function Audit() {
  const queryClient = useQueryClient()
  const [view, setView] = useState<View>('sessions')
  const { sessionId } = useParams()
  const navigate = useNavigate()
  const active = view === 'sessions' ? sessionId || null : null

  const chooseSession = (id: string) => {
    navigate(active === id ? '/sessions' : `/sessions/${encodeURIComponent(id)}`)
  }

  const changeView = (next: View) => {
    setView(next)
    if (next === 'overview' && sessionId) navigate('/sessions')
  }

  return (
    <div className="flex min-h-full bg-card" data-testid="page-audit">
      <div className="min-w-0 flex-1 p-6 md:p-8">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <PageHeader title="会话审计">查找历史会话，还原每次工具调用的完整裁决。</PageHeader>
          <div className="flex shrink-0 items-center gap-2 pb-1.5">
            <button type="button" onClick={() => void queryClient.invalidateQueries()} className="inline-flex h-10 items-center justify-center rounded-md border border-border bg-card px-3.5 text-sm text-primary transition-colors hover:border-primary">刷新数据</button>
            <a href={auditExportUrl('json', '24h')} download className="inline-flex h-10 items-center justify-center rounded-md border border-border bg-card px-3.5 text-sm text-text-secondary transition-colors hover:border-accent hover:text-accent">导出 JSON</a>
            <a href={auditExportUrl('html', '24h')} download className="inline-flex h-10 items-center justify-center rounded-md border border-border bg-card px-3.5 text-sm text-text-secondary transition-colors hover:border-accent hover:text-accent">导出 HTML 报告</a>
          </div>
        </div>

        <div className="mb-6 flex items-center gap-1 border-b border-border">
          {([
            ['sessions', '会话记录'],
            ['overview', '审计概览'],
          ] as Array<[View, string]>).map(([id, label]) => (
            <button key={id} type="button" onClick={() => changeView(id)} className={`relative px-4 py-3 text-sm font-semibold transition-colors ${view === id ? 'text-primary' : 'text-text-secondary hover:text-text'}`}>
              {label}
              {view === id && <span className="absolute inset-x-3 bottom-[-1px] h-0.5 bg-primary" />}
            </button>
          ))}
        </div>

        {view === 'sessions' ? <SessionsView active={active} onChoose={chooseSession} /> : <OverviewView />}
      </div>

      <AnimatePresence mode="wait">
        {active && <SessionInspector key={active} sessionId={active} onClose={() => navigate('/sessions')} />}
      </AnimatePresence>
    </div>
  )
}
