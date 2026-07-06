// Thin REST helpers for the aiohttp backend.
import type {
  ActiveRule,
  ApiTrace,
  AuditAlert,
  AuditBlock,
  DlpConfig,
  OpsConfig,
  AuditSessionDetail,
  AuditSessionSummary,
  EvalResult,
  Host,
  HostConfigView,
  HostRulesView,
  IntegrityResult,
  PolicyConfig,
  RuleHit,
  RulesBundle,
  SkillRecord,
  SkillRevisionRow,
  SkillSummary,
  Stats,
  TimeBucket,
  WatcherConfig,
} from './types'

// Optional control-plane auth: when a token is stored, attach it to every
// request. No token → headers are empty and everything works as before.
export function authHeaders(): Record<string, string> {
  const t = localStorage.getItem('dash_token')
  return t ? { Authorization: `Bearer ${t}` } : {}
}

function authFetch(input: string, init: RequestInit = {}): Promise<Response> {
  return fetch(input, { ...init, headers: { ...authHeaders(), ...(init.headers || {}) } })
}

async function jsonOrThrow(res: Response) {
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function getHosts(): Promise<Host[]> {
  return jsonOrThrow(await authFetch('/hosts'))
}

export async function addHost(name: string, address: string, token: string): Promise<Host> {
  const res = await authFetch('/hosts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, address, token }),
  })
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function deleteHost(id: string): Promise<void> {
  const res = await authFetch(`/hosts/${encodeURIComponent(id)}`, { method: 'DELETE' })
  if (!res.ok && res.status !== 404) throw new Error('删除失败')
}

export async function connectHost(id: string): Promise<void> {
  const res = await authFetch(`/hosts/${encodeURIComponent(id)}/connect`, { method: 'POST' })
  if (!res.ok) throw new Error(await res.text())
}

export async function disconnectHost(id: string): Promise<void> {
  const res = await authFetch(`/hosts/${encodeURIComponent(id)}/disconnect`, { method: 'POST' })
  if (!res.ok) throw new Error(await res.text())
}

export async function getConfig(): Promise<{ watcher: WatcherConfig; dlp: DlpConfig; ops: OpsConfig }> {
  return jsonOrThrow(await authFetch('/config'))
}

export async function putConfig(watcher: Partial<WatcherConfig>): Promise<void> {
  const res = await authFetch('/config', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ watcher }),
  })
  if (!res.ok) throw new Error(await res.text())
}

export async function getPolicy(): Promise<PolicyConfig> {
  return jsonOrThrow(await authFetch('/api/policy'))
}

export async function putPolicy(policy: Partial<PolicyConfig>): Promise<PolicyConfig> {
  const res = await authFetch('/api/policy', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(policy),
  })
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function getAuditSessions(limit = 100, hostId?: string): Promise<AuditSessionSummary[]> {
  const qs = hostId ? `?limit=${limit}&host_id=${encodeURIComponent(hostId)}` : `?limit=${limit}`
  return jsonOrThrow(await authFetch(`/api/audit/sessions${qs}`))
}

export async function getAuditSession(id: string): Promise<AuditSessionDetail> {
  return jsonOrThrow(await authFetch(`/api/audit/sessions/${encodeURIComponent(id)}`))
}

// 历史会话 trace(4 类事件)→ 时间轴回放
export async function getSessionTrace(id: string): Promise<ApiTrace> {
  return jsonOrThrow(await authFetch(`/api/audit/sessions/${encodeURIComponent(id)}/trace`))
}

export async function getEval(hostId?: string): Promise<EvalResult> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return jsonOrThrow(await authFetch(`/api/audit/eval${qs}`))
}

export async function getStats(hostId?: string): Promise<Stats> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return jsonOrThrow(await authFetch(`/api/stats${qs}`))
}

export async function getAlerts(hostId?: string): Promise<AuditAlert[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return jsonOrThrow(await authFetch(`/api/alerts${qs}`))
}

export async function getRuleHits(hostId?: string): Promise<RuleHit[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return jsonOrThrow(await authFetch(`/api/audit/rule-hits${qs}`))
}

export async function getTimeseries(hostId?: string): Promise<TimeBucket[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return jsonOrThrow(await authFetch(`/api/audit/timeseries${qs}`))
}

export async function getAuditVerify(): Promise<IntegrityResult> {
  return jsonOrThrow(await authFetch('/api/audit/verify'))
}

export async function getRules(): Promise<RulesBundle> {
  return jsonOrThrow(await authFetch('/api/rules'))
}

export async function approveCandidate(id: string, target: 'global' | 'host' = 'global'): Promise<ActiveRule> {
  const res = await authFetch(`/api/rules/pending/${encodeURIComponent(id)}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ target }),
  })
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function getHostConfig(id: string): Promise<HostConfigView> {
  return jsonOrThrow(await authFetch(`/hosts/${encodeURIComponent(id)}/config`))
}

export async function putHostConfig(id: string, override: unknown): Promise<void> {
  const res = await authFetch(`/hosts/${encodeURIComponent(id)}/config`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(override),
  })
  if (!res.ok) throw new Error(await res.text())
}

export async function getHostRules(id: string): Promise<HostRulesView> {
  return jsonOrThrow(await authFetch(`/hosts/${encodeURIComponent(id)}/rules`))
}

export async function updateHost(
  id: string,
  patch: Partial<Pick<Host, 'name' | 'address' | 'token' | 'enabled'>>,
): Promise<Host> {
  const res = await authFetch(`/hosts/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  })
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function rejectCandidate(id: string): Promise<void> {
  const res = await authFetch(`/api/rules/pending/${encodeURIComponent(id)}/reject`, { method: 'POST' })
  if (!res.ok) throw new Error(await res.text())
}

export async function testConnection(watcher: Partial<WatcherConfig>): Promise<{ ok: boolean; error?: string }> {
  const res = await authFetch('/config/test', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ watcher }),
  })
  return res.json()
}

export async function getAuditBlocks(limit = 50, hostId?: string): Promise<AuditBlock[]> {
  const qs = hostId ? `?limit=${limit}&host_id=${encodeURIComponent(hostId)}` : `?limit=${limit}`
  return jsonOrThrow(await authFetch(`/api/audit/blocks${qs}`))
}

// ── SkillGuard：Skill 体检 / 契约 ──
export async function listSkills(): Promise<SkillSummary[]> {
  const r = await jsonOrThrow(await authFetch('/api/skills'))
  return r.skills as SkillSummary[]
}

export async function getSkill(name: string): Promise<SkillRecord> {
  return jsonOrThrow(await authFetch(`/api/skills/${encodeURIComponent(name)}`))
}

// 闭环反哺(§5.1):契约修正候选 + 采纳/忽略
export async function getSkillRevisions(hostId?: string): Promise<SkillRevisionRow[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  const r = await jsonOrThrow(await authFetch(`/api/skills/revisions${qs}`))
  return (r.revisions ?? []) as SkillRevisionRow[]
}

export async function approveRevision(skill: string): Promise<void> {
  await jsonOrThrow(await authFetch(`/api/skills/revisions/${encodeURIComponent(skill)}/approve`, { method: 'POST' }))
}

export async function rejectRevision(skill: string): Promise<void> {
  await jsonOrThrow(await authFetch(`/api/skills/revisions/${encodeURIComponent(skill)}/reject`, { method: 'POST' }))
}

export async function scanSkill(root: string): Promise<SkillRecord & { contract: SkillRecord['contract'] }> {
  const res = await authFetch('/api/skills/scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ root }),
  })
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function listModels(
  watcher: Partial<WatcherConfig>,
): Promise<{ ok: boolean; error?: string; models: Array<{ id: string; name?: string }> }> {
  const res = await authFetch('/config/models', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ watcher }),
  })
  return res.json()
}
