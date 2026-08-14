import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import PageHeader from '../components/PageHeader'
import Icon from '../components/Icon'
import QueryError from '../components/QueryError'
import { getHosts, listSkills } from '../lib/api'

const riskOrder: Record<string, number> = { critical: 4, high: 3, medium: 2, low: 1 }

export default function SkillReports() {
  const [query, setQuery] = useState('')
  const [risk, setRisk] = useState('')
  const [hostId, setHostId] = useState('')
  const hostsQuery = useQuery({
    queryKey: ['hosts'],
    queryFn: getHosts,
  })
  const skillsQuery = useQuery({
    queryKey: ['skills', hostId],
    queryFn: () => listSkills(hostId || undefined),
    refetchInterval: 30_000,
  })
  const hosts = hostsQuery.data || []
  const skills = useMemo(() => skillsQuery.data || [], [skillsQuery.data])
  const isLoading = skillsQuery.isLoading
  const filtered = useMemo(
    () => skills
      .filter((skill) => (!query || (skill.name || '').toLowerCase().includes(query.toLowerCase())) && (!risk || skill.risk === risk))
      .sort((a, b) => (riskOrder[b.risk || 'low'] || 0) - (riskOrder[a.risk || 'low'] || 0)),
    [skills, query, risk],
  )

  return (
    <div className="p-6 md:p-8" data-testid="page-skill-reports">
      <PageHeader title="Skill 治理">
        查看 Skill 扫描结果、风险、版本变化和部署范围。
      </PageHeader>
      {(hostsQuery.isError || skillsQuery.isError) && (
        <QueryError
          message="Skill 或部署主机加载失败，当前列表不代表真实部署状态。"
          retry={() => { void hostsQuery.refetch(); void skillsQuery.refetch() }}
        />
      )}

      <div className="mb-5 flex flex-wrap items-center gap-3 border-y border-border py-3">
        <label className="relative min-w-[220px] flex-1">
          <Icon name="search" size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-text-muted" />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索 Skill"
            className="w-full rounded-lg border border-border bg-surface-1 py-2.5 pl-9 pr-3 text-sm"
          />
        </label>
        <select
          value={hostId}
          onChange={(event) => setHostId(event.target.value)}
          aria-label="按主机筛选"
          className="min-w-[170px] rounded-lg border border-border bg-surface-1 px-3 py-2.5 text-sm text-text"
        >
          <option value="">全部主机</option>
          {hosts.map((host) => (
            <option key={host.id} value={host.id}>{host.name}{host.address ? ` · ${host.address}` : ''}</option>
          ))}
        </select>
        <select value={risk} onChange={(event) => setRisk(event.target.value)} className="rounded-lg border border-border bg-surface-1 px-3 py-2.5 text-sm">
          <option value="">全部风险</option>
          <option value="critical">严重</option>
          <option value="high">高危</option>
          <option value="medium">中危</option>
          <option value="low">低危</option>
        </select>
        <span className="font-mono text-sm text-text-muted">{filtered.length} 个版本</span>
      </div>

      <div className="divide-y divide-border border-y border-border">
        {filtered.map((skill) => (
          <Link
            key={`${skill.name}-${skill.hash}`}
            to={skill.scan_id ? `/governance/skills/${skill.scan_id}` : `/governance/skills?name=${encodeURIComponent(skill.name || '')}`}
            className="group grid gap-3 py-5 transition-colors hover:bg-surface-1/40 md:grid-cols-[minmax(0,1fr)_130px_130px_150px_24px] md:items-center md:px-2"
          >
            <div className="min-w-0">
              <h3 className="truncate text-sm font-semibold text-text group-hover:text-accent">{skill.name}</h3>
              <div className="mt-1 truncate font-mono text-[14px] text-text-muted">{skill.hash}</div>
            </div>
            <div>
              <div className="text-[14px] uppercase tracking-wider text-text-muted">风险</div>
              <div className={`mt-1 text-xs font-semibold ${riskOrder[skill.risk || 'low'] >= 3 ? 'text-signal-red' : skill.risk === 'medium' ? 'text-signal-amber' : 'text-signal-green'}`}>{skill.risk || 'low'}</div>
            </div>
            <div>
              <div className="text-[14px] uppercase tracking-wider text-text-muted">部署主机</div>
              <div className="mt-1 font-mono text-xs text-text">{skill.deployment_count || 0}</div>
            </div>
            <div>
              <div className="text-[14px] uppercase tracking-wider text-text-muted">最近扫描</div>
              <div className="mt-1 text-xs text-text-secondary">{skill.scanned_at ? new Date(skill.scanned_at).toLocaleString('zh-CN') : '历史数据'}</div>
            </div>
            <Icon name="chevron-right" size={16} className="text-text-muted group-hover:translate-x-1 group-hover:text-accent transition-all" />
          </Link>
        ))}
        {!isLoading && !filtered.length && (
          <div className="py-16 text-center text-sm text-text-secondary">
            {hostId ? '该主机没有符合条件的 Skill 扫描记录' : '没有可展示的 Skill 扫描记录'}
          </div>
        )}
        {isLoading && <div className="py-16 text-center text-sm text-text-secondary">正在加载扫描结果…</div>}
      </div>
    </div>
  )
}
