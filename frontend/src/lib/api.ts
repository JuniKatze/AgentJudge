import type {
  Host,
  ClusterStats,
  Stats,
  AgentGroup,
  WatcherConfig,
  DlpConfig,
  OpsConfig,
  PolicyConfig,
  AuditSessionSummary,
  AuditSessionDetail,
  ApiTrace,
  EvalResult,
  AuditAlert,
  RuleHit,
  TimeBucket,
  IntegrityResult,
  AuditBlock,
  RulesBundle,
  ActiveRule,
  HostConfigView,
  HostRulesView,
  SkillSummary,
  SkillRecord,
  SkillRevisionRow,
} from './types'

const BASE = ''

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${url}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(`${res.status}: ${text}`)
  }
  return res.json()
}

// ── Hosts ──

export function getHosts(): Promise<Host[]> {
  return request('/hosts')
}

export function addHost(name: string, address: string, token: string, group_id?: string): Promise<Host> {
  return request('/hosts', {
    method: 'POST',
    body: JSON.stringify({ name, address, token, group_id }),
  })
}

export function updateHost(id: string, patch: Record<string, unknown>): Promise<Host> {
  return request(`/hosts/${id}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteHost(id: string): Promise<void> {
  return request(`/hosts/${id}`, { method: 'DELETE' })
}

export function connectHost(id: string): Promise<{ status: string }> {
  return request(`/hosts/${id}/connect`, { method: 'POST' })
}

export function disconnectHost(id: string): Promise<{ status: string }> {
  return request(`/hosts/${id}/disconnect`, { method: 'POST' })
}

// ── Stats ──

export function getStats(): Promise<ClusterStats>
export function getStats(hostId: string): Promise<Stats>
export function getStats(hostId?: string): Promise<ClusterStats | Stats> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request(`/api/stats${qs}`)
}

// ── Groups ──

export function getGroups(): Promise<AgentGroup[]> {
  return request('/groups')
}

export function createGroup(name: string): Promise<AgentGroup> {
  return request('/groups', {
    method: 'POST',
    body: JSON.stringify({ name }),
  })
}

export function updateGroup(id: string, patch: Partial<AgentGroup>): Promise<AgentGroup> {
  return request(`/groups/${id}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteGroup(id: string): Promise<void> {
  return request(`/groups/${id}`, { method: 'DELETE' })
}

export function updateGroupConfig(id: string, config: Record<string, unknown>): Promise<void> {
  return request(`/groups/${id}/config`, {
    method: 'PUT',
    body: JSON.stringify(config),
  })
}

// ── Config ──

export function getConfig(): Promise<{ watcher: WatcherConfig; dlp: DlpConfig; ops: OpsConfig }> {
  return request('/config')
}

export function putConfig(watcher: Partial<WatcherConfig>): Promise<void> {
  return request('/config', {
    method: 'PUT',
    body: JSON.stringify({ watcher }),
  })
}

export function testConnection(watcher: Partial<WatcherConfig>): Promise<{ ok: boolean; error?: string }> {
  return request('/config/test', {
    method: 'POST',
    body: JSON.stringify({ watcher }),
  })
}

export function listModels(
  watcher: Partial<WatcherConfig>,
): Promise<{ ok: boolean; error?: string; models: Array<{ id: string; name?: string }> }> {
  return request('/config/models', {
    method: 'POST',
    body: JSON.stringify({ watcher }),
  })
}

// ── Policy ──

export function getPolicy(): Promise<PolicyConfig> {
  return request('/api/policy')
}

export function putPolicy(policy: Partial<PolicyConfig>): Promise<PolicyConfig> {
  return request('/api/policy', {
    method: 'PUT',
    body: JSON.stringify(policy),
  })
}

// ── Audit Sessions ──

export function getAuditSessions(limit = 100, hostId?: string): Promise<AuditSessionSummary[]> {
  const qs = hostId ? `?limit=${limit}&host_id=${encodeURIComponent(hostId)}` : `?limit=${limit}`
  return request<{ sessions: AuditSessionSummary[] }>(`/api/audit/sessions${qs}`).then(r => r.sessions)
}

export function getAuditSession(id: string): Promise<AuditSessionDetail> {
  return request(`/api/audit/sessions/${encodeURIComponent(id)}`)
}

export function getSessionTrace(id: string): Promise<ApiTrace> {
  return request(`/api/audit/sessions/${encodeURIComponent(id)}/trace`)
}

export function getAuditBlocks(limit = 50, hostId?: string): Promise<AuditBlock[]> {
  const qs = hostId ? `?limit=${limit}&host_id=${encodeURIComponent(hostId)}` : `?limit=${limit}`
  return request<{ blocks: AuditBlock[] }>(`/api/audit/blocks${qs}`).then(r => r.blocks)
}

// ── Audit Stats / Eval ──

export function getEval(hostId?: string): Promise<EvalResult> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request(`/api/audit/eval${qs}`)
}

export function getAlerts(hostId?: string): Promise<AuditAlert[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request<{ alerts: AuditAlert[] }>(`/api/alerts${qs}`).then(r => r.alerts)
}

export function getRuleHits(hostId?: string): Promise<RuleHit[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request<{ hits: RuleHit[] }>(`/api/audit/rule-hits${qs}`).then(r => r.hits)
}

export function getTimeseries(hostId?: string): Promise<TimeBucket[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request<{ buckets: TimeBucket[] }>(`/api/audit/timeseries${qs}`).then(r => r.buckets)
}

export function getAuditVerify(): Promise<IntegrityResult> {
  return request('/api/audit/verify')
}

// ── Rules ──

export function getRules(): Promise<RulesBundle> {
  return request('/api/rules')
}

export function approveCandidate(id: string, target: 'global' | 'host' = 'global'): Promise<ActiveRule> {
  return request(`/api/rules/pending/${encodeURIComponent(id)}/approve`, {
    method: 'POST',
    body: JSON.stringify({ target }),
  })
}

export function rejectCandidate(id: string): Promise<void> {
  return request(`/api/rules/pending/${encodeURIComponent(id)}/reject`, { method: 'POST' })
}

// ── Host Config / Rules ──

export function getHostConfig(id: string): Promise<HostConfigView> {
  return request(`/hosts/${encodeURIComponent(id)}/config`)
}

export function putHostConfig(id: string, override: unknown): Promise<void> {
  return request(`/hosts/${encodeURIComponent(id)}/config`, {
    method: 'PUT',
    body: JSON.stringify(override),
  })
}

export function getHostRules(id: string): Promise<HostRulesView> {
  return request(`/hosts/${encodeURIComponent(id)}/rules`)
}

// ── Skills ──

export async function listSkills(): Promise<SkillSummary[]> {
  const r: { skills: SkillSummary[] } = await request('/api/skills')
  return r.skills
}

export function getSkill(name: string): Promise<SkillRecord> {
  return request(`/api/skills/${encodeURIComponent(name)}`)
}

export async function getSkillRevisions(hostId?: string): Promise<SkillRevisionRow[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  const r: { revisions?: SkillRevisionRow[] } = await request(`/api/skills/revisions${qs}`)
  return r.revisions ?? []
}

export function approveRevision(skill: string): Promise<void> {
  return request(`/api/skills/revisions/${encodeURIComponent(skill)}/approve`, { method: 'POST' })
}

export function rejectRevision(skill: string): Promise<void> {
  return request(`/api/skills/revisions/${encodeURIComponent(skill)}/reject`, { method: 'POST' })
}

export function scanSkill(root: string): Promise<SkillRecord & { contract: SkillRecord['contract'] }> {
  return request('/api/skills/scan', {
    method: 'POST',
    body: JSON.stringify({ root }),
  })
}
