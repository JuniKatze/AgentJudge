import type {
  // 认证 / 用户
  AuthStatusView,
  LoginRequest as ApiLoginRequest,
  LoginResultView,
  SsoStatusView,
  ApiAuthOkResult as OkResult,
  ApiProvidersOkResult as ProviderOkResult,
  PasswordReset as ApiPasswordReset,
  PasswordUpdate as ApiPasswordUpdate,
  ProfileUpdate as ApiProfileUpdate,
  UserCreate as ApiUserCreate,
  UserUpdate as ApiUserUpdate,
  UserView,
  UserListView,
  // 审计域（统一投影与统计）
  StatsView,
  SessionListView,
  SessionDetailView,
  BlockListView,
  BlockRow,
  EvalView,
  AlertListView,
  AlertRow,
  RuleHitListView,
  RuleHitRow,
  TimeSeriesView,
  TimeBucketRow,
  IntegrityView,
  DiagnosticsView,
  ReviewListView,
  ReviewResolveView,
  NotificationListView,
  ApprovalCancelView,
  // 事件台账（统一审计投影）
  LedgerSnapshot,
  // 规则治理
  RulesBundleView,
  RuleCandidateRow,
  RuleApprovalResultView,
  FalsePositive as ApiFalsePositive,
  ManualRule,
  RuleApproval as ApiRuleApproval,
  RuleReview as ApiRuleReview,
  RuleShadow as ApiRuleShadow,
  // 试运行与系统自检
  TrialRequest as ApiTrialRequest,
  TrialResultView,
  SelfCheckView,
  // 技能治理
  SkillListView,
  SkillSummary,
  SkillScan,
  SkillVersionListView,
  SkillVersionSummary,
  SkillDiff,
  // hosts / groups / config / providers（既有生成契约）
  GroupConfig as ApiGroupConfig,
  GroupCreate as ApiGroupCreate,
  GroupUpdate as ApiGroupUpdate,
  GroupView as ApiGroup,
  HostCreate as ApiHostCreate,
  HostUpdate as ApiHostUpdate,
  HostView as ApiHost,
  ProviderCreate as ApiProviderCreate,
  ProviderList as ApiProviderList,
  ProviderProbe as ApiProviderProbe,
  ProviderUpdate as ApiProviderUpdate,
  ProviderView as ApiProvider,
  SettingsUpdate as ApiSettingsUpdate,
  SettingsView as ApiSettings,
  ReviewResolution as ApiReviewResolution,
} from './api-generated'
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
    if (error instanceof TypeError) {
      throw new Error('无法连接后端服务')
    }
    throw error
  } finally {
    clearTimeout(timer)
  }
}

// ── Administrator authentication ──

export function getAuthStatus(): Promise<AuthStatusView> {
  return request('/api/auth/status')
}

export function login(username: string, password: string): Promise<LoginResultView> {
  const body: ApiLoginRequest = { username, password }
  return request('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getSsoStatus(): Promise<SsoStatusView> {
  return request('/api/auth/sso-status')
}

export function ldapLogin(username: string, password: string): Promise<LoginResultView> {
  const body: ApiLoginRequest = { username, password }
  return request('/api/auth/ldap', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function logout(): Promise<OkResult> {
  return request('/api/auth/logout', { method: 'POST' })
}

export function updateAdminProfile(input: ApiProfileUpdate): Promise<UserView> {
  return request('/api/auth/profile', {
    method: 'PUT',
    body: JSON.stringify(input),
  })
}

export function changeAdminPassword(input: ApiPasswordUpdate): Promise<OkResult> {
  return request('/api/auth/password', {
    method: 'PUT',
    body: JSON.stringify(input),
  })
}

export function adminAvatarUrl(user: UserView): string {
  return `/api/auth/avatar?v=${encodeURIComponent(user.avatarVersion || '')}`
}

// ── Hosts ──

export function getHosts(): Promise<ApiHost[]> {
  return request('/api/hosts')
}

export function addHost(name: string, address: string, token: string, group_id?: string): Promise<ApiHost> {
  const body: ApiHostCreate = { name, address, token, group_id }
  return request('/api/hosts', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function updateHost(id: string, patch: ApiHostUpdate): Promise<ApiHost> {
  return request(`/api/hosts/${id}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteHost(id: string): Promise<void> {
  return request(`/api/hosts/${id}`, { method: 'DELETE' })
}

export function connectHost(id: string): Promise<ApiHost> {
  return request(`/api/hosts/${id}/connect`, { method: 'POST' })
}

export function disconnectHost(id: string): Promise<ApiHost> {
  return request(`/api/hosts/${id}/disconnect`, { method: 'POST' })
}

// ── Stats / 事件台账 ──

export function getStats(hostId?: string): Promise<StatsView> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request(`/api/stats${qs}`)
}

export type LedgerQuery = {
  view?: string
  host?: string
  group?: string
  risk?: string
  decision?: string
  review?: string
  source?: string
  query?: string
}

export function getRuntimeEvents(range = 'all', limit = 20, offset = 0, extra: LedgerQuery = {}): Promise<LedgerSnapshot> {
  // 服务端契约参数名是 range（/api/events，openapi 已声明）；曾误发 range_key
  // 被 FastAPI 静默忽略导致恒按默认 1h 出数。分页为服务端 offset 模式：
  // 翻页/改每页条数/改时间范围都会带新的 limit+offset 重新请求。
  const qs = new URLSearchParams({ range, limit: String(limit), offset: String(offset) })
  for (const [key, value] of Object.entries(extra)) {
    if (value) qs.set(key, value)
  }
  return request(`/api/events?${qs.toString()}`)
}

// ── Groups ──

export function getGroups(): Promise<ApiGroup[]> {
  return request('/api/groups')
}

export function createGroup(name: string): Promise<ApiGroup> {
  const body: ApiGroupCreate = { name }
  return request('/api/groups', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function updateGroup(id: string, patch: ApiGroupUpdate): Promise<ApiGroup> {
  return request(`/api/groups/${id}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteGroup(id: string): Promise<void> {
  return request(`/api/groups/${id}`, { method: 'DELETE' })
}

export function updateGroupConfig(id: string, config: ApiGroupConfig): Promise<void> {
  return request(`/api/groups/${id}/config`, {
    method: 'PUT',
    body: JSON.stringify(config),
  })
}

// ── Config ──

export function getConfig(): Promise<ApiSettings> {
  return request('/api/config')
}

export function putSystemConfig(config: ApiSettingsUpdate): Promise<void> {
  return request('/api/config', {
    method: 'PUT',
    body: JSON.stringify(config),
  })
}

// ── 模型服务（Model Providers）─────────────────────────────────────────────

export function listModelProviders(): Promise<ApiProviderList> {
  return request('/api/model-providers')
}

export function createModelProvider(input: ApiProviderCreate): Promise<ApiProvider> {
  return request('/api/model-providers', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function updateModelProvider(
  id: string,
  patch: ApiProviderUpdate,
): Promise<ApiProvider> {
  return request(`/api/model-providers/${encodeURIComponent(id)}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteModelProvider(id: string): Promise<ProviderOkResult> {
  return request(`/api/model-providers/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export function fetchProviderModels(id: string): Promise<ApiProviderProbe> {
  return request(
    `/api/model-providers/${encodeURIComponent(id)}/fetch-models`,
    { method: 'POST' },
    LONG_REQUEST_TIMEOUT_MS,
  )
}

export function testModelProvider(id: string): Promise<ApiProviderProbe> {
  return request(
    `/api/model-providers/${encodeURIComponent(id)}/test`,
    { method: 'POST' },
    LONG_REQUEST_TIMEOUT_MS,
  )
}

// ── Audit Sessions ──

export function getAuditSessions(limit = 20, offset = 0, extra: { hostId?: string; query?: string; outcome?: string } = {}): Promise<SessionListView> {
  const qs = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  if (extra.hostId) qs.set('host_id', extra.hostId)
  if (extra.query) qs.set('query', extra.query)
  if (extra.outcome && extra.outcome !== 'all') qs.set('outcome', extra.outcome)
  return request<SessionListView>(`/api/audit/sessions?${qs.toString()}`)
}

export function getAuditSession(id: string): Promise<SessionDetailView> {
  return request(`/api/audit/sessions/${encodeURIComponent(id)}`)
}

export function getAuditBlocks(limit = 50, hostId?: string): Promise<BlockRow[]> {
  const qs = hostId ? `?limit=${limit}&host_id=${encodeURIComponent(hostId)}` : `?limit=${limit}`
  return request<BlockListView>(`/api/audit/blocks${qs}`).then(r => r.blocks)
}

// ── Audit Stats / Eval ──

export function getEval(hostId?: string): Promise<EvalView> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request(`/api/audit/eval${qs}`)
}

export function getAlerts(hostId?: string): Promise<AlertRow[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request<AlertListView>(`/api/alerts${qs}`).then(r => r.alerts)
}

export function getRuleHits(hostId?: string): Promise<RuleHitRow[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request<RuleHitListView>(`/api/audit/rule-hits${qs}`).then(r => r.hits)
}

export function getTimeseries(hostId?: string): Promise<TimeBucketRow[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  return request<TimeSeriesView>(`/api/audit/timeseries${qs}`).then(r => r.buckets)
}

export function getAuditVerify(): Promise<IntegrityView> {
  return request('/api/audit/verify')
}

// ── Rules ──

export function getRules(groupId?: string): Promise<RulesBundleView> {
  const qs = groupId ? `?group_id=${encodeURIComponent(groupId)}` : ''
  return request(`/api/rules${qs}`)
}

export function createRuleCandidate(input: ManualRule): Promise<RuleCandidateRow> {
  return request('/api/rules', {
    method: 'POST',
    body: JSON.stringify(input),
  })
}

export function startShadow(id: string, scopeId?: string): Promise<RuleCandidateRow> {
  const body: ApiRuleShadow = { scope_id: scopeId || '' }
  return request(`/api/rules/candidates/${encodeURIComponent(id)}/shadow`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function approveCandidate(
  id: string,
  scope: 'global' | 'group' = 'group',
  scopeId = '',
  mandatory = false,
): Promise<RuleApprovalResultView> {
  const body: ApiRuleApproval = { scope, scope_id: scopeId, mandatory }
  return request(`/api/rules/pending/${encodeURIComponent(id)}/approve`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function markFalsePositive(id: string, note = '', toolCallId = ''): Promise<RuleCandidateRow> {
  const body: ApiFalsePositive = { note, tool_call_id: toolCallId }
  return request(`/api/rules/${encodeURIComponent(id)}/false-positive`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function rejectCandidate(id: string): Promise<void> {
  const body: ApiRuleReview = {}
  return request(`/api/rules/pending/${encodeURIComponent(id)}/reject`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function retireRule(id: string): Promise<void> {
  const body: ApiRuleReview = {}
  return request(`/api/rules/${encodeURIComponent(id)}/retire`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

// ── 单事件策略试运行 ──

export function trialRun(body: ApiTrialRequest): Promise<TrialResultView> {
  return request('/api/trial-run', {
    method: 'POST',
    body: JSON.stringify(body),
  }, LONG_REQUEST_TIMEOUT_MS)
}

// ── Watcher 诊断 ──

export function getWatcherDiagnostics(limit = 50): Promise<DiagnosticsView> {
  return request(`/api/watcher/diagnostics?limit=${limit}`)
}

// ── 系统自检 ──

export function runSelfCheck(): Promise<SelfCheckView> {
  return request('/api/system/self-check', undefined, LONG_REQUEST_TIMEOUT_MS)
}

// ── 事后审计队列──────────────────────────────────────────────────────────────

export function getReviews(options: { state?: '' | 'pending' | 'resolved'; priority?: string; limit?: number } = {}): Promise<ReviewListView> {
  const qs = new URLSearchParams({ limit: String(options.limit ?? 200) })
  if (options.state) qs.set('state', options.state)
  if (options.priority) qs.set('priority', options.priority)
  return request(`/api/reviews?${qs.toString()}`)
}

export function resolveReview(
  toolCallId: string,
  resolution: 'confirmed' | 'rejected' | 'false_positive' | 'suggest_rule',
  note = '',
): Promise<ReviewResolveView> {
  const body: ApiReviewResolution = { resolution, note }
  return request(`/api/reviews/${encodeURIComponent(toolCallId)}/resolve`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getNotificationAttempts(toolCallId: string): Promise<NotificationListView> {
  return request(`/api/notifications?tool_call_id=${encodeURIComponent(toolCallId)}`)
}

export function cancelApproval(hostId: string, toolCallId: string): Promise<ApprovalCancelView> {
  return request(`/api/approvals/${encodeURIComponent(hostId)}/${encodeURIComponent(toolCallId)}/cancel`, {
    method: 'POST',
  })
}

export function listUsers(): Promise<UserListView> {
  return request('/api/users')
}

export function createUser(
  username: string,
  password: string,
  role: NonNullable<ApiUserCreate['role']>,
): Promise<UserView> {
  const body: ApiUserCreate = { username, password, role }
  return request('/api/users', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function updateUserActive(userId: number, active: boolean): Promise<UserView> {
  const body: ApiUserUpdate = { active }
  return request(`/api/users/${userId}`, {
    method: 'PATCH',
    body: JSON.stringify(body),
  })
}

export function resetUserPassword(userId: number, password: string): Promise<OkResult> {
  const body: ApiPasswordReset = { password }
  return request(`/api/users/${userId}/reset-password`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function auditExportUrl(format: 'json' | 'html', range = '24h'): string {
  return `/api/audit/export?format=${format}&range=${encodeURIComponent(range)}`
}

// ── Skills ──

export async function listSkills(hostId?: string): Promise<SkillSummary[]> {
  const qs = hostId ? `?host_id=${encodeURIComponent(hostId)}` : ''
  const r: SkillListView = await request(`/api/skills${qs}`)
  return r.skills
}

export function getSkillScan(scanId: string | number): Promise<SkillScan> {
  return request(`/api/skills/scans/${encodeURIComponent(scanId)}`)
}

export async function getSkillVersions(name: string): Promise<SkillVersionSummary[]> {
  const r: SkillVersionListView = await request(`/api/skills/${encodeURIComponent(name)}/versions`)
  return r.versions
}

export function getSkillScanDiff(scanId: string | number, otherId: string | number): Promise<SkillDiff> {
  return request(`/api/skills/scans/${encodeURIComponent(scanId)}/diff/${encodeURIComponent(otherId)}`)
}
