import type {
  Host,
  Stats,
  AgentGroup,
  WatcherConfig,
  DlpConfig,
  OpsConfig,
  PolicyConfig,
  WatcherCredentialMeta,
  AuditSessionSummary,
  AuditSessionDetail,
  EvalResult,
  AuditAlert,
  RuleHit,
  TimeBucket,
  IntegrityResult,
  AuditBlock,
  RulesBundle,
  ActiveRule,
  RuleCandidate,
  PromotionAdvice,
  ReplayResult,
  TrialRunResult,
  WatcherDiagnosticsEntry,
  SelfCheckResult,
  NotifyConfig,
  SkillSummary,
  SkillScan,
  SkillVersionSummary,
  SkillDiff,
  AdminUser,
  ManualRuleInput,
  ReviewItem,
  ModelProvider,
  WatcherLimits,
  WatcherCalibration,
} from './types'
import type { EventItem } from './store'
import { DEFAULT_REQUEST_TIMEOUT_MS, LONG_REQUEST_TIMEOUT_MS } from './time-budget'

const BASE = ''

async function request<T>(
  url: string,
  options?: RequestInit,
  timeoutMs: number = DEFAULT_REQUEST_TIMEOUT_MS,
): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  const signal = options?.signal ?? controller.signal
  try {
    const res = await fetch(`${BASE}${url}`, {
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
      },
      ...options,
      signal,
    })
    if (!res.ok) {
      const text = await res.text()
      let message = text
      try {
        const parsed = JSON.parse(text) as { error?: string; detail?: unknown }
        message = parsed.error
          || (typeof parsed.detail === 'string' ? parsed.detail : JSON.stringify(parsed.detail))
          || text
      } catch {
        // Keep a non-JSON response as-is.
      }
      if (res.status === 401 && !url.startsWith('/api/auth/login')) {
        window.dispatchEvent(new CustomEvent('agentjudge:unauthorized'))
      }
      const error = new Error(message || `请求失败（${res.status}）`) as Error & { status?: number }
      error.status = res.status
      throw error
    }
    if (res.status === 204) return undefined as T
    return res.json()
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      throw new Error(`请求超时（${Math.round(timeoutMs / 1000)}s）`)
    }
    throw error
  } finally {
    clearTimeout(timer)
  }
}

// ── Administrator authentication ──

export function getAuthStatus(): Promise<{
  initialized: boolean
  authenticated: boolean
  user: AdminUser | null
}> {
  return request('/api/auth/status')
}

export function login(username: string, password: string): Promise<{ user: AdminUser; sessionId: string; expiresAt: string }> {
  return request('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

export function getSsoStatus(): Promise<{ oidc: boolean; ldap: boolean }> {
  return request('/api/auth/sso-status')
}

export function ldapLogin(username: string, password: string): Promise<{ user: AdminUser; sessionId: string; expiresAt: string }> {
  return request('/api/auth/ldap', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

export function logout(): Promise<{ ok: boolean }> {
  return request('/api/auth/logout', { method: 'POST' })
}

export function updateAdminProfile(input: {
  username: string
  avatarDataUrl?: string
  removeAvatar?: boolean
}): Promise<AdminUser> {
  return request('/api/auth/profile', {
    method: 'PUT',
    body: JSON.stringify(input),
  })
}

export function changeAdminPassword(input: {
  currentPassword: string
  newPassword: string
  confirmPassword: string
}): Promise<{ ok: boolean }> {
  return request('/api/auth/password', {
    method: 'PUT',
    body: JSON.stringify(input),
  })
}

export function adminAvatarUrl(user: AdminUser): string {
  return `/api/auth/avatar?v=${encodeURIComponent(user.avatarVersion || '')}`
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

export function getStats(hostId?: string): Promise<Stats> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request(`/api/stats${qs}`)
}

export function getRuntimeEvents(rangeKey = '1h'): Promise<EventItem[]> {
  return request<{ events: EventItem[] }>(`/api/events?range_key=${encodeURIComponent(rangeKey)}`).then(r => r.events)
}

// ── Groups ──

export function getGroups(): Promise<AgentGroup[]> {
  return request('/groups')
}

export function createGroup(name: string, metadata: Partial<AgentGroup> = {}): Promise<AgentGroup> {
  return request('/groups', {
    method: 'POST',
    body: JSON.stringify({ name, ...metadata }),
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

export function getConfig(): Promise<{
  watcher: WatcherConfig
  policy: PolicyConfig
  dlp: DlpConfig
  ops: OpsConfig
  notify?: NotifyConfig
  watcherCredential: WatcherCredentialMeta
  watcherLimits: WatcherLimits
  version: number
}> {
  return request('/config')
}

export function putSystemConfig(config: {
  watcher?: Partial<WatcherConfig>
  policy?: Partial<PolicyConfig>
  dlp?: Partial<DlpConfig>
  ops?: Partial<OpsConfig>
  notify?: Partial<NotifyConfig>
}): Promise<void> {
  return request('/config', {
    method: 'PUT',
    body: JSON.stringify(config),
  })
}

export function testConnection(watcher: Partial<WatcherConfig>): Promise<{ ok: boolean; error?: string }> {
  return request('/config/test', {
    method: 'POST',
    body: JSON.stringify({ watcher }),
  }, LONG_REQUEST_TIMEOUT_MS)
}

export function listWatcherModels(watcher: Partial<WatcherConfig>): Promise<{
  ok: boolean
  models: Array<{ id: string; name: string }>
  error?: string
}> {
  return request('/config/models', {
    method: 'POST',
    body: JSON.stringify({ watcher }),
  }, LONG_REQUEST_TIMEOUT_MS)
}

// ── 模型服务（Model Providers）─────────────────────────────────────────────

export function listModelProviders(): Promise<{ providers: ModelProvider[] }> {
  return request('/api/model-providers')
}

export function createModelProvider(input: {
  name: string
  apiFormat: string
  baseUrl: string
  apiKey?: string
}): Promise<ModelProvider> {
  return request('/api/model-providers', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function updateModelProvider(
  id: string,
  patch: Partial<{
    name: string
    apiFormat: string
    baseUrl: string
    apiKey: string
    enabled: boolean
  }>,
): Promise<ModelProvider> {
  return request(`/api/model-providers/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteModelProvider(id: string): Promise<{ ok: boolean }> {
  return request(`/api/model-providers/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export function fetchProviderModels(id: string): Promise<{
  ok: boolean
  models: Array<{ id: string; name: string }>
  fetched_at?: string
  error?: string
}> {
  return request(
    `/api/model-providers/${encodeURIComponent(id)}/fetch-models`,
    { method: 'POST' },
    LONG_REQUEST_TIMEOUT_MS,
  )
}

export function testModelProvider(id: string): Promise<{
  ok: boolean
  models: Array<{ id: string; name: string }>
  error?: string
}> {
  return request(
    `/api/model-providers/${encodeURIComponent(id)}/test`,
    { method: 'POST' },
    LONG_REQUEST_TIMEOUT_MS,
  )
}

// ── Audit Sessions ──

export function getAuditSessions(limit = 100, hostId?: string): Promise<AuditSessionSummary[]> {
  const qs = hostId ? `?limit=${limit}&host_id=${encodeURIComponent(hostId)}` : `?limit=${limit}`
  return request<{ sessions: AuditSessionSummary[] }>(`/api/audit/sessions${qs}`).then(r => r.sessions)
}

export function getAuditSession(id: string): Promise<AuditSessionDetail> {
  return request(`/api/audit/sessions/${encodeURIComponent(id)}`)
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

export function getWatcherCalibration(): Promise<WatcherCalibration> {
  return request('/api/audit/watcher-calibration')
}

// ── Rules ──

export function getRules(groupId?: string): Promise<RulesBundle> {
  const qs = groupId ? `?group_id=${encodeURIComponent(groupId)}` : ''
  return request(`/api/rules${qs}`)
}

export function createRuleCandidate(input: ManualRuleInput): Promise<RuleCandidate> {
  return request('/api/rules', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function startShadow(id: string, scopeId?: string): Promise<RuleCandidate> {
  return request(`/api/rules/candidates/${encodeURIComponent(id)}/shadow`, {
    method: 'POST',
    body: JSON.stringify({ scope_id: scopeId || '' }),
  })
}

export function approveCandidate(
  id: string,
  scope: 'global' | 'group' = 'group',
  scopeId = '',
  mandatory = false,
): Promise<ActiveRule & { advice?: PromotionAdvice; replay?: ReplayResult; warnings?: string[] }> {
  return request(`/api/rules/pending/${encodeURIComponent(id)}/approve`, {
    method: 'POST',
    body: JSON.stringify({ scope, scope_id: scopeId, mandatory }),
  })
}

export function markFalsePositive(id: string, note = '', toolCallId = ''): Promise<RuleCandidate> {
  return request(`/api/rules/${encodeURIComponent(id)}/false-positive`, {
    method: 'POST',
    body: JSON.stringify({ note, tool_call_id: toolCallId, source: 'operator' }),
  })
}

export function rejectCandidate(id: string): Promise<void> {
  return request(`/api/rules/pending/${encodeURIComponent(id)}/reject`, { method: 'POST' })
}

export function retireRule(id: string): Promise<void> {
  return request(`/api/rules/${encodeURIComponent(id)}/retire`, { method: 'POST' })
}

// ── 单事件策略试运行 ──

export function trialRun(body: {
  host_id?: string
  group_id?: string
  tool_name: string
  params?: Record<string, unknown>
  intent?: string
  include_watcher?: boolean
}): Promise<TrialRunResult> {
  return request('/api/trial-run', {
    method: 'POST',
    body: JSON.stringify(body),
  }, LONG_REQUEST_TIMEOUT_MS)
}

// ── Watcher 诊断 ──

export function getWatcherDiagnostics(limit = 50): Promise<{ entries: WatcherDiagnosticsEntry[]; count: number }> {
  return request(`/api/watcher/diagnostics?limit=${limit}`)
}

// ── 系统自检 ──

export function runSelfCheck(): Promise<SelfCheckResult> {
  return request('/api/system/self-check', { method: 'POST' }, LONG_REQUEST_TIMEOUT_MS)
}

// ── 事后审计队列──────────────────────────────────────────────────────────────

export function getReviews(priority = '', limit = 200): Promise<{ reviews: ReviewItem[]; count: number }> {
  const qs = new URLSearchParams({ limit: String(limit) })
  if (priority) qs.set('priority', priority)
  return request(`/api/reviews?${qs.toString()}`)
}

export function resolveReview(
  toolCallId: string,
  resolution: 'confirmed' | 'rejected' | 'false_positive' | 'suggest_rule',
  note = '',
): Promise<{ ok: boolean; review: ReviewItem }> {
  return request(`/api/reviews/${encodeURIComponent(toolCallId)}/resolve`, {
    method: 'POST',
    body: JSON.stringify({ resolution, note }),
  })
}

export function getNotificationAttempts(toolCallId: string): Promise<{ attempts: Array<{ id: number; channel: string; status: string; error: string; attempt: number; created_at: string }> }> {
  return request(`/api/notifications?tool_call_id=${encodeURIComponent(toolCallId)}`)
}

export function listUsers(): Promise<{ users: AdminUser[] }> {
  return request('/api/users')
}

export function createUser(username: string, password: string, role: string): Promise<AdminUser> {
  return request('/api/users', {
    method: 'POST',
    body: JSON.stringify({ username, password, role }),
  })
}

export function updateUserActive(userId: number, active: boolean): Promise<AdminUser> {
  return request(`/api/users/${userId}`, {
    method: 'PATCH',
    body: JSON.stringify({ active }),
  })
}

export function resetUserPassword(userId: number, password: string): Promise<{ ok: boolean }> {
  return request(`/api/users/${userId}/reset-password`, {
    method: 'POST',
    body: JSON.stringify({ password }),
  })
}

export function auditExportUrl(format: 'json' | 'html', range = '24h'): string {
  return `/api/audit/export?format=${format}&range=${encodeURIComponent(range)}`
}

// ── Skills ──

export async function listSkills(hostId?: string): Promise<SkillSummary[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  const r: { skills: SkillSummary[] } = await request(`/api/skills${qs}`)
  return r.skills
}

export function getSkillScan(scanId: string | number): Promise<SkillScan> {
  return request(`/api/skills/scans/${encodeURIComponent(scanId)}`)
}

export async function getSkillVersions(name: string): Promise<SkillVersionSummary[]> {
  const r: { versions: SkillVersionSummary[] } = await request(`/api/skills/${encodeURIComponent(name)}/versions`)
  return r.versions
}

export function getSkillScanDiff(scanId: string | number, otherId: string | number): Promise<SkillDiff> {
  return request(`/api/skills/scans/${encodeURIComponent(scanId)}/diff/${encodeURIComponent(otherId)}`)
}
