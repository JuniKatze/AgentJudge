export function SyncPanel({ connected, protocolError, ledgerError, autoRefresh, refreshMs, paginationPaused, onAutoRefresh, onRefreshMs, onRefresh }: { connected: boolean; protocolError: boolean; ledgerError: boolean; autoRefresh: boolean; refreshMs: number; paginationPaused: boolean; onAutoRefresh: (value: boolean) => void; onRefreshMs: (value: number) => void; onRefresh: () => void }) {
  return <div className="absolute right-0 top-9 z-20 w-60 rounded-md border border-border bg-card p-3 text-xs shadow-lg">
    <div className="mb-3 font-medium text-text">数据同步</div>
    <div className="space-y-2 border-b border-border pb-3 text-text-secondary">
      <SyncRow label={protocolError ? '实时消息协议' : '实时事件通道'} ok={connected && !protocolError} />
      <SyncRow label="统一审计快照" ok={!ledgerError} />
    </div>
    {paginationPaused && <p className="mt-3 rounded bg-bg-subtle px-2 py-1.5 text-[12px] leading-4 text-text-muted">正在查看同一历史快照，自动同步已暂停。立即同步会回到最新事件。</p>}
    <div className="mt-3 flex items-center justify-between"><span>自动同步</span><button type="button" onClick={() => onAutoRefresh(!autoRefresh)} className={`relative h-5 w-9 rounded-full transition-colors ${autoRefresh ? 'bg-primary' : 'bg-border-strong'}`} aria-pressed={autoRefresh}><span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${autoRefresh ? 'left-[18px]' : 'left-0.5'}`} /></button></div>
    <label className="mt-3 block"><span className="mb-1.5 block text-text-muted">同步频率</span><select value={refreshMs} disabled={!autoRefresh || paginationPaused} onChange={(event) => onRefreshMs(Number(event.target.value))} className="field h-8 min-h-0 py-1"><option value={5000}>5 秒</option><option value={10000}>10 秒</option><option value={30000}>30 秒</option></select></label>
    <button type="button" onClick={onRefresh} className="mt-3 w-full rounded-md border border-border px-2 py-1.5 text-primary hover:border-primary">立即同步</button>
  </div>
}

export function SyncRow({ label, ok }: { label: string; ok: boolean }) {
  return <div className="flex items-center justify-between"><span>{label}</span><span className={ok ? 'text-success' : 'text-danger'}>{ok ? '正常' : '异常'}</span></div>
}
