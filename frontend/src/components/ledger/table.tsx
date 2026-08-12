import type { ReactNode } from 'react'

export function Th({ children }: { children: ReactNode }) { return <th className="whitespace-nowrap px-3 py-2.5 font-medium">{children}</th> }
export function Td({ children, mono }: { children: ReactNode; mono?: boolean }) { return <td className={`max-w-[190px] truncate whitespace-nowrap px-3 py-2.5 text-text-secondary ${mono ? 'font-mono text-[12px] text-text' : ''}`}>{children}</td> }

export function Pagination({ total, page, pageCount, pageSize, onPage, onPageSize }: { total: number; page: number; pageCount: number; pageSize: number; onPage: (page: number) => void; onPageSize: (size: number) => void }) {
  const start = (page - 1) * pageSize
  return <div className="flex flex-col gap-2 py-3 text-[13px] text-text-secondary sm:flex-row sm:items-center sm:justify-between"><span>{total ? `显示第 ${start + 1}–${Math.min(start + pageSize, total)} 条，共 ${total} 条` : '共 0 条'}</span><div className="flex items-center gap-2"><label className="inline-flex items-center gap-1.5">每页<select value={pageSize} onChange={(event) => onPageSize(Number(event.target.value))} className="h-7 rounded-md border border-border bg-card px-2"><option value={20}>20 条</option><option value={50}>50 条</option><option value={100}>100 条</option></select></label><button type="button" disabled={page <= 1} onClick={() => onPage(page - 1)} className="h-7 rounded-md border border-border px-2.5 disabled:opacity-40">上一页</button><span>第 {page} / {pageCount} 页</span><button type="button" disabled={page >= pageCount} onClick={() => onPage(page + 1)} className="h-7 rounded-md border border-border px-2.5 disabled:opacity-40">下一页</button></div></div>
}
