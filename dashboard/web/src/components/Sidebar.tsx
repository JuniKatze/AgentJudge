import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { addHost, connectHost, deleteHost, disconnectHost, getHosts } from '../lib/api'
import { Eyebrow } from './bmw'

function dotCls(s?: string) {
  if (s === 'connected') return 'bg-sgreen animate-dot-pulse'
  if (s === 'connecting') return 'bg-samber'
  if (s?.startsWith('error')) return 'bg-sred'
  return 'bg-low'
}
function dotLabel(s?: string) {
  if (s === 'connected') return 'ONLINE'
  if (s === 'connecting') return 'LINKING'
  if (s?.startsWith('error')) return 'ERROR'
  return 'OFFLINE'
}

export function Sidebar({ statuses }: { statuses: Record<string, string> }) {
  const qc = useQueryClient()
  const { data: hosts = [] } = useQuery({ queryKey: ['hosts'], queryFn: getHosts })
  const [name, setName] = useState('')
  const [addr, setAddr] = useState('')
  const [token, setToken] = useState('')
  const [err, setErr] = useState('')
  const [open, setOpen] = useState(false)

  const add = useMutation({
    mutationFn: () => addHost(name.trim(), addr.trim(), token.trim()),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['hosts'] })
      setName(''); setAddr(''); setToken(''); setErr(''); setOpen(false)
    },
    onError: (e: unknown) => setErr(e instanceof Error ? e.message : String(e)),
  })
  const del = useMutation({ mutationFn: (id: string) => deleteHost(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['hosts'] }) })
  const conn = useMutation({ mutationFn: (id: string) => connectHost(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['hosts'] }) })
  const disc = useMutation({ mutationFn: (id: string) => disconnectHost(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['hosts'] }) })
  const busyId = conn.isPending ? conn.variables : disc.isPending ? disc.variables : undefined

  const submit = () => {
    if (!name.trim()) return setErr('请输入名称')
    if (!addr.trim()) return setErr('请输入地址:端口')
    add.mutate()
  }

  const online = hosts.filter((h) => (statuses[h.id] ?? h.status) === 'connected').length
  const input = 'w-full border border-line bg-surf2 px-3 py-2 text-[12px] text-ink outline-none placeholder:text-low focus:border-ink'
  const ledger = [
    ['CLUSTER', 'PRIMARY'],
    ['REGION', 'CN-EAST-1'],
    ['HOSTS', String(hosts.length)],
    ['ONLINE', `${online}/${hosts.length}`],
  ]

  return (
    <aside className="flex w-[248px] min-w-[248px] flex-col overflow-hidden border-r border-line bg-canvas">
      <div className="flex items-center justify-between border-b border-line px-4 py-4">
        <Eyebrow>注册主机 · Hosts</Eyebrow>
        <span className="font-mono text-[11px] font-bold text-ink tnum">{String(hosts.length).padStart(2, '0')}</span>
      </div>

      {/* Host cards */}
      <div className="flex-1 overflow-y-auto p-3">
        {hosts.length === 0 ? (
          <div className="border border-line p-6 text-center text-[11px] font-light leading-6 text-low">暂无注册主机<br />点击下方 + 注册</div>
        ) : (
          <div className="flex flex-col gap-2">
            {hosts.map((h) => {
              const enabled = h.enabled !== false
              const st = enabled ? (statuses[h.id] ?? h.status) : 'paused'
              const busy = busyId === h.id
              return (
                <div key={h.id} className={`group relative border border-line bg-surf2 p-3 pl-4 ${enabled ? '' : 'opacity-60'}`}>
                  <span className={`absolute inset-y-0 left-0 w-[2px] ${enabled ? 'bg-mblue' : 'bg-low'}`} />
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="truncate text-[14px] font-semibold text-ink">{h.name}</div>
                      <div className="truncate font-mono text-[11px] text-low">{h.address}</div>
                    </div>
                    <button
                      onClick={() => { if (confirm(`移除主机 "${h.name}"?`)) del.mutate(h.id) }}
                      className="shrink-0 px-1 text-low opacity-0 transition hover:text-sred group-hover:opacity-100 focus-visible:opacity-100"
                      aria-label={`移除主机 ${h.name}`}
                    >✕</button>
                  </div>
                  <div className="mt-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <span className={`h-1.5 w-1.5 rounded-full ${enabled ? dotCls(st) : 'bg-low'}`} />
                      <span className="text-[9px] font-semibold uppercase tracking-eyebrow text-mid">{enabled ? dotLabel(st) : 'PAUSED'}</span>
                    </div>
                    <button
                      onClick={() => (enabled ? disc.mutate(h.id) : conn.mutate(h.id))}
                      disabled={busy}
                      className={`shrink-0 border px-2 py-0.5 text-[9px] font-bold uppercase tracking-label transition disabled:opacity-40 ${
                        enabled ? 'border-line text-mid hover:border-sred hover:text-sred' : 'border-sgreen/50 text-sgreen hover:bg-sgreen/10'
                      }`}
                      aria-label={enabled ? `断开 ${h.name}` : `连接 ${h.name}`}
                    >{busy ? '···' : enabled ? '断开' : '连接'}</button>
                  </div>
                </div>
              )
            })}
          </div>
        )}

        {/* Ledger */}
        <div className="mt-4 border-t border-line pt-3">
          {ledger.map(([k, v]) => (
            <div key={k} className="flex items-center justify-between border-b border-line/60 py-1.5 last:border-0">
              <span className="text-[10px] font-medium uppercase tracking-label text-low">{k}</span>
              <span className="font-mono text-[11px] font-semibold text-ink tnum">{v}</span>
            </div>
          ))}
        </div>
      </div>

      {/* Add-host form */}
      <div className="border-t border-line p-3">
        {open ? (
          <div className="flex flex-col gap-2">
            <input className={input} aria-label="主机名称" autoComplete="off" spellCheck={false} placeholder="名称(唯一)" value={name} onChange={(e) => setName(e.target.value)} />
            <input className={input} aria-label="地址与端口" autoComplete="off" spellCheck={false} placeholder="地址:端口 例 127.0.0.1:18789" value={addr} onChange={(e) => setAddr(e.target.value)} />
            <input className={input} aria-label="Gateway Token" type="password" autoComplete="new-password" placeholder="Gateway Token" value={token} onChange={(e) => setToken(e.target.value)} />
            {err && <div className="font-mono text-[10px] text-sred">{err}</div>}
            <div className="flex gap-2">
              <button onClick={submit} disabled={add.isPending} className="flex-1 bg-ink px-3 py-2 text-[11px] font-bold uppercase tracking-label text-canvas transition hover:bg-mid disabled:opacity-40">注册</button>
              <button onClick={() => { setOpen(false); setErr('') }} className="border border-line px-3 py-2 text-[11px] font-bold uppercase tracking-label text-mid transition hover:text-ink">取消</button>
            </div>
          </div>
        ) : (
          <button onClick={() => setOpen(true)} className="w-full border border-line py-2 text-[11px] font-bold uppercase tracking-label text-mid transition hover:border-ink hover:text-ink">+ 注册主机</button>
        )}
        <div className="mt-3 text-[9px] font-medium uppercase tracking-eyebrow text-low">守约 SkillGuard · v1.0</div>
      </div>
    </aside>
  )
}
