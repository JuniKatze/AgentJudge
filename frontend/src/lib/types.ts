// ── Host ──

export interface AdminUser {
  userId?: number
  username: string
  hasAvatar: boolean
  avatarVersion: string
  role?: 'admin' | 'approver' | 'auditor'
  active?: boolean
}

export interface Host {
  id: string
  name: string
  address: string
  token?: string
  enabled: boolean
  group_id?: string
  status?: string // from WS host_status
}

export type ConnState = 'connected' | 'connecting' | 'failed' | 'unconnected'

// ── Stats ──

export interface ClusterStats {
  hosts_total: number
  hosts_online: number
  calls_total: number
  blocks_total: number
}

// ── WebSocket messages ──

export interface HostStatusMsg {
  type: 'host_status'
  hostId: string
  hostName: string
  status: string // connected | connecting | error | failed | disconnected
}

export interface ApprovalRequestMsg {
  type: 'approval_request'
  timestamp?: string
  version?: number
  toolCallId: string
  toolName: string
  params: Record<string, unknown>
  runId: string
  sessionId: string
  hostId: string
  hostName: string
  groupId?: string
  groupName?: string
  principal?: string
  principalUid?: number
  principalGid?: number
  intent?: string
  sessionReliable?: boolean
  sessionSource?: string
  configVersion?: string
  ruleVersions?: string[]
}

export interface EventRuleMeta {
  id?: string
  pattern?: string
  source?: string
  version?: number
}

export interface ApprovalAnalysisMsg {
  type: 'approval_analysis'
  toolCallId: string
  hostId: string
  version?: number
  operatorWindowExtended?: boolean
  operatorTimeoutSeconds?: number
  operatorDeadlineAt?: string
  approvers?: string[]
  approverIds?: Array<string | number>
  dualReview?: boolean
  llm_analysis: {
    decision: string
    reason: string
    severity: string
    confidence: number
    signals?: string[]
    policyAdjusted?: boolean
    watcherDecision?: string
    askLevel?: string
    reviewPriority?: string
    reasoning?: string
  }
  rule?: EventRuleMeta
}

export interface ApprovalReviewedMsg {
  type: 'approval_reviewed'
  toolCallId: string
  hostId: string
  reviewer: string
  message?: string
}

export interface RuleGuardHitMsg {
  type: 'rule_guard_hit'
  toolCallId: string
  hostId: string
  rule?: { id?: string; pattern?: string; action?: string; severity?: string }
}

export interface ContractGuardHitMsg {
  type: 'contract_guard_hit'
  toolCallId: string
  hostId: string
  contract?: { kind?: string; rule?: string; action?: string }
}

export interface SessionAllowHitMsg {
  type: 'session_allow_hit'
  toolCallId: string
  hostId: string
  sessionId?: string
}

export interface ApprovalResolvedMsg {
  type: 'approval_resolved'
  toolCallId: string
  hostId: string
  version?: number
  decision: string
  reviewPriority?: string
  guardHits?: number
  reason: string
  auto?: boolean
  decidedBy?: string
  durationMs?: number
  adjusted?: boolean
  watcherDecision?: string
  rule?: EventRuleMeta
  deliveryAcknowledged?: boolean
  deliveryApplied?: boolean
  deliveryReason?: string
}

export interface LlmInputMsg {
  type: 'llm_input'
  timestamp?: string
  provider: string
  model: string
  runId: string
  sessionId: string
  hostId: string
  hostName?: string
  groupId?: string
  groupName?: string
  principal?: string
  prompt: string
  systemPrompt?: string
  intent?: string
}

export interface LlmOutputMsg {
  type: 'llm_output'
  provider: string
  model: string
  runId: string
  hostId?: string
  hostName?: string
  groupId?: string
  groupName?: string
  principal?: string
  usage?: { input_tokens: number; output_tokens: number }
}

export interface ModelCallEndedMsg {
  type: 'model_call_ended'
  provider: string
  model: string
  runId: string
  hostId: string
  hostName?: string
  groupId?: string
  groupName?: string
  principal?: string
  outcome: string
  durationMs: number
}

export interface SnapshotMsg {
  type: 'snapshot'
  events: WsMessage[]
}

export interface SkillViolationMsg {
  type: 'skill_violation'
  toolCallId: string
  hostId: string
  kind: string // "ghost_capability" | "obligation_violation" | "honeytoken"
  rule: string
  skill: string
  reason: string
  evidence: string
  action: string // "deny" | "ask"
}

export interface DataflowEvent {
  tool_call_id: string
  kind: string
  detail: string
}

export interface DataflowEdge {
  source_event: DataflowEvent
  sink_event: DataflowEvent
  source_skill?: string
  sink_skill?: string
  cross_skill?: boolean
  rule: string
  op: string
  action: string
  severity: string
  evidence_level: string
}

export interface DataflowEdgeMsg extends DataflowEdge {
  type: 'dataflow_edge'
  hostId: string
  sessionId: string
  reliable?: boolean
}

export interface CoexistWarningMsg {
  type: 'coexist_warning'
  hostId: string
  a: string
  b: string
  risk: string
  reason: string
}

export interface ApprovalConflictMsg {
  type: 'approval_conflict'
  toolCallId: string
  hostId: string
  resolvedBy?: string
}

export interface ApprovalEscalatedMsg {
  type: 'approval_escalated'
  toolCallId: string
  hostId: string
  reason?: string
}

export interface ApprovalErrorMsg {
  type: 'approval_error'
  toolCallId: string
  message: string
}

export interface RuleShadowMatchMsg {
  type: 'rule_shadow_match'
  hostId: string
  groupId: string
  ruleId: string
  toolCallId: string
}

export interface SkillSyncedMsg {
  type: 'skill_synced'
  hostId: string
  skill: string
  packageHash?: string
  risk?: string
  status?: string
}

export interface SkillRemovedMsg {
  type: 'skill_removed'
  hostId: string
  skill: string
}

export type WsMessage =
  | HostStatusMsg
  | ApprovalRequestMsg
  | ApprovalAnalysisMsg
  | ApprovalResolvedMsg
  | RuleGuardHitMsg
  | ContractGuardHitMsg
  | SessionAllowHitMsg
  | LlmInputMsg
  | LlmOutputMsg
  | ModelCallEndedMsg
  | SnapshotMsg
  | SkillViolationMsg
  | DataflowEdgeMsg
  | CoexistWarningMsg
  | ApprovalConflictMsg
  | ApprovalEscalatedMsg
  | ApprovalErrorMsg
  | ApprovalReviewedMsg
  | RuleShadowMatchMsg
  | SkillSyncedMsg
  | SkillRemovedMsg

// ── Traffic stream events ──

export interface ToolCallEvent {
  kind: 'tool_call'
  id: string
  hostName: string
  toolName: string
  args: string
  intent?: string
  ts: number
  decision?: string
  decidedBy?: string
  reason?: string
}

export interface LlmCallEvent {
  kind: 'llm_call'
  id: string
  hostName: string
  model: string
  tokens: number
  durationMs: number
  outcome: string
  ts: number
}

export type TrafficEvent = ToolCallEvent | LlmCallEvent

// ── Agent Group ──

export interface AgentGroup {
  id: string
  name: string
  config: Record<string, unknown>
  version?: number
}

// ── Config ──

export interface WatcherConfig {
  enabled: boolean
  baseUrl: string
  apiKey: string
  apiFormat: string
  model: string
  concurrency: number
  timeout?: number
  fallback_models?: string[]
}

export interface WatcherDiagnosticsEntry {
  id: string
  ts: string
  session_id: string
  tool_name: string
  model: string
  attempted_models: string[]
  budget_ms: number
  latency_ms: number | null
  outcome: string
  degradation: string
  decision: string
  severity: string
  confidence: number
  signals: string[]
  reason: string
  error: string
  sent: {
    intent?: string | null
    args: string
    recent_calls: number
  }
}

// ── 系统自检 ──

export interface SelfCheckEntry {
  key: string
  name: string
  status: 'ok' | 'warn' | 'fail'
  detail: string
  [key: string]: unknown
}

export interface SelfCheckResult {
  checked_at: string
  summary: { ok: number; warn: number; fail: number }
  checks: SelfCheckEntry[]
}

// ── 通知与集成 ──

export interface NotifyEmailConfig {
  enabled: boolean
  smtpHost: string
  smtpPort: number
  username: string
  password: string
  useTls: boolean
  from: string
  to: string[]
}

export interface NotifyFeishuConfig {
  enabled: boolean
  webhook: string
}

export interface NotifyConfig {
  enabled: boolean
  publicBaseUrl: string
  email: NotifyEmailConfig
  feishu: NotifyFeishuConfig
}

export interface SignedDecisionResult {
  ok: boolean
  decision?: string
  tool_call_id?: string
}

export interface WatcherCredentialMeta {
  configured: boolean
  status?: 'active' | 'revoked' | 'missing'
  lastFour: string
  version: number
  updatedAt: string
}

export interface OpsConfig {
  noViewerGraceSeconds: number
  approvalWindowSeconds?: number
  approvalSlaSeconds?: number
  allowlist?: Array<{ tool: string; pattern: string; reason: string }>
  dualReviewSeverities?: string[]
  sessionAllow?: boolean
}

export interface DlpConfig {
  enabled: boolean
  trustedHosts: string[]
}

export type Severity = 'low' | 'medium' | 'high' | 'critical'
export type PolicyAction = 'allow' | 'ask' | 'deny'
export type ReviewPriority = 'none' | 'routine' | 'urgent' | 'critical'

export interface PolicyConfig {
  maxAutoAllowSeverity: Severity
  minAllowConfidence: number
  lowConfidenceFloor: number
  lowConfidenceAllowPriority: ReviewPriority
  lowConfidenceDenyPriority: ReviewPriority
  fallbackPriority: ReviewPriority
  minDenyHighSeverityPriority: ReviewPriority
}

// ── 事后审计队列(v2)──────────────────────────────────────────────────────────

export interface ReviewItem {
  id: number
  tool_call_id: string
  host_id: string
  session_id: string
  priority: Exclude<ReviewPriority, 'none'>
  state: 'pending' | 'resolved'
  decision: 'allow' | 'deny'
  reason: string
  severity: Severity
  confidence: number
  agent_trace: Array<{
    iteration: number
    role: string
    content: string
    detail?: unknown
  }>
  precontext: Record<string, unknown>
  created_at: string
  due_at: string
  resolved_by?: string
  resolution?: string
  note?: string
  resolved_at?: string
}

// ── Audit / stats ──

export interface AuditSessionSummary {
  session_id: string
  host_id: string
  host_name?: string
  agent_id?: string
  system_prompt?: string
  started_at?: string
  ended_at?: string
  tool_total: number
  denied: number
  allowed: number
  escalated: number
}

export interface AuditCall {
  id: number
  session_id: string
  host_id?: string
  host_name?: string
  ts?: string
  tool_name: string
  args?: string
  rule_hit?: string | null
  watcher_decision?: string | null
  severity?: string | null
  confidence?: number | null
  watcher_reason?: string | null
  watcher_reasoning?: string | null
  final_action: string
  final_reason?: string
  decided_by?: string
}

export interface AuditSessionDetail {
  session: AuditSessionSummary & { system_prompt?: string }
  calls: AuditCall[]
}

export interface AuditAlert {
  id: number
  ts?: string
  session_id?: string
  host_name?: string
  source?: string
  kind?: string
  detail?: string
}

export interface RuleHit {
  rule_id: string
  count: number
}

export interface TimeBucket {
  bucket: string
  total: number
  denied: number
  by_rules: number
  by_watcher: number
}

export interface IntegrityResult {
  ok: boolean
  total: number
  verified: number
  brokenAt: number | null
  reason?: string
}

export interface AuditBlock {
  id: number
  ts: string
  tool_name: string
  host_name?: string
  decided_by?: string
  final_action: string
  final_reason?: string
  severity?: string
  rule_hit?: string | null
  session_id?: string
}

export interface HostStat {
  host_id: string
  host_name: string
  total: number
  denied: number
  allowed: number
  sessions: number
}

export interface Stats {
  total: number
  allowed: number
  denied: number
  escalated: number
  interceptionRate: number
  sessions: number
  bySeverity: Record<string, number>
  byDecidedBy: Record<string, number>
  byHost: HostStat[]
}

// ── Rules ──

export interface BuiltinRule {
  id: string
  pattern: string
  reason: string
  tool_selector?: string
  action?: 'deny' | 'ask'
  severity?: Severity
  mandatory?: boolean
  version?: number
}

export interface ActiveRule extends BuiltinRule {
  source_tool?: string
  confidence?: number
  rule_type?: string
  approved_at?: string
  name?: string
  tool_selector?: string
  action?: 'deny' | 'ask'
  severity?: Severity
  scope_type?: 'global' | 'group'
  scope_id?: string
  mandatory?: boolean
  status?: 'active' | 'retired'
  version?: number
  reviewed_by?: string
  updated_at?: string
  evidence?: Array<Record<string, unknown>>
  origin?: 'manual' | 'learned'
  created_by?: string
}

export interface PromotionAdvice {
  recommendation: 'promote' | 'observe' | 'reject'
  score: number
  reasons: string[]
}

export interface ReplayResult {
  status: 'ok' | 'invalid' | 'timeout' | 'empty' | 'error' | 'unavailable'
  note?: string
  sampled: number
  scanned?: number
  matched: number
  ratio: number
  by_tool: Record<string, number>
}

export interface RuleExplanation {
  summary: string
  targets: string[]
  matched_shape: string
  risk_factors: string[]
  warnings: string[]
  evidence_notes: string[]
  advice: {
    recommendation: PromotionAdvice['recommendation']
    label: string
    score: number
  }
}

export interface RuleCandidate {
  id: string
  pattern: string
  source_tool?: string
  reason?: string
  confidence: number
  rule_type: string
  created_at?: string
  status?: string
  host_id?: string
  origin_group_id?: string
  suggested_scope_type?: 'global' | 'group'
  suggested_scope_id?: string
  action?: 'deny' | 'ask'
  severity?: Severity
  evidence?: Array<Record<string, unknown>>
  shadow_hits?: number
  false_positives?: number
  support_count?: number
  advice?: PromotionAdvice
  explanation?: RuleExplanation
  reviewed_by?: string
  updated_at?: string
  origin?: 'manual' | 'learned'
  created_by?: string
}

export interface ManualRuleInput {
  pattern: string
  source_tool: string
  reason: string
  group_id: string
  action: 'deny' | 'ask'
  severity: Severity
}

export interface RulesBundle {
  builtin: BuiltinRule[]
  active: ActiveRule[]
  pending: RuleCandidate[]
  candidate: RuleCandidate[]
  shadow: RuleCandidate[]
  rejected: RuleCandidate[]
  retired: ActiveRule[]
}

// ── 单事件策略试运行 ──

export type TrialVerdict = 'clear' | 'deny' | 'ask' | 'shadow' | 'skipped' | 'unknown'

export interface TrialLayer {
  stage: string
  name: string
  verdict: TrialVerdict | string
  detail: Record<string, unknown> | string
  active_rule_count?: number
}

export interface TrialEffectiveConfig {
  host_id: string
  group_id: string
  group_name: string
  config_version: string
  watcher: { enabled: boolean; model: string; timeout?: number }
  policy: Record<string, unknown>
  dlp_enabled: boolean
  active_rules: Array<{ id: string; pattern: string; action?: string; source?: string; version?: number }>
  shadow_rules: Array<{ id: string; pattern: string; action?: string }>
}

export interface TrialFinalDecision {
  action: 'allow' | 'deny' | 'ask' | null
  decided_by: string | null
  reason: string
  detail?: Record<string, unknown>
}

export interface TrialSelfLearning {
  suggested_pattern: string | null
  rule_type: string | null
  eligible: boolean
  note: string
}

export interface TrialRunResult {
  trial_id: string
  input: {
    host_id: string
    tool_name: string
    params?: Record<string, unknown>
    intent?: string | null
    args_text: string
  }
  effective_config: TrialEffectiveConfig
  layers: TrialLayer[]
  final_decision: TrialFinalDecision
  self_learning: TrialSelfLearning
}

// ── Eval ──

export interface EvalResult {
  labeled: {
    corpus_version: string
    recall: number
    fpr: number
    n_positive: number
    n_negative: number
    ran_at: string
  } | null
  online: {
    n_calls: number
    gate_preempt_rate: number
    session_map_success_rate: number
    gate_latency_p50_ms: number | null
    gate_latency_p95_ms: number | null
  }
}

// ── Skill ──

export interface SkillCapability {
  type: string
  target: string
  source: string
  evidence: { file: string; line: number; code: string }
  confidence: number
  certainty: string
}

export interface SkillTaint {
  var: string
  source_desc: string
  sink_desc: string
  file: string
  lines: number[]
}

export interface SkillDicvItem {
  capability: string
  status: string
  detail: string
  risk_hint: string
}

export interface TrifectaSource {
  source: string
  certainty: string
  evidence?: { file: string; line: number }
}

export interface SkillContract {
  skill: string
  package_hash: string
  can: { tools: string[]; fs_read: string[]; fs_write: string[]; net: string[]; exec: boolean }
  must: Array<{ trigger: string; before: string; action: string; verifiability?: string }>
  cannot: Array<{ rule: string; action: string; verifiability?: string }>
  trifecta: { reads_private: boolean; handles_untrusted: boolean; external_comms: boolean }
  decl_vs_impl: string
  intent_grade: string
  capabilities?: SkillCapability[]
  taint?: SkillTaint[]
  recommendations?: string[]
  dicv_items?: SkillDicvItem[]
  injection_alert?: boolean
  risk?: string
  risk_subscores?: Record<string, number>
  decl_source?: string
  trifecta_evidence?: {
    reads_private?: TrifectaSource[]
    handles_untrusted?: TrifectaSource[]
    external_comms?: TrifectaSource[]
  }
  analysis?: {
    mode?: 'code-backed' | 'instruction-only'
    file_count?: number
    implementation_file_count?: number
    implementation_files?: string[]
    capability_count?: number
  }
  risk_detail?: {
    score?: number
    formula_band?: string
    floor_band?: string | null
    floor_reasons?: Array<{ id: string; label: string; band: string }>
  }
}

export interface SkillFinding {
  rule_id: string
  category: string
  severity: string
  message: string
  evidence: string
  where: string
  line?: number
  confidence?: number
}

export interface SkillRecord {
  contract: SkillContract
  findings: SkillFinding[]
  risk: string
  status: string
  hash: string
  scan_id?: number
  scanner_version?: string
  scanned_at?: string
}

export interface SkillSummary {
  scan_id?: number
  name: string
  risk: string
  status: string
  hash: string
  scanner_version?: string
  scanned_at?: string
  deployment_count?: number
}

export interface SkillDeployment {
  host_id: string
  skill_name: string
  package_hash: string
  status: string
  last_seen_at: string
}

export interface SkillScan extends SkillRecord {
  scan_id: number
  name: string
  scanner_version: string
  scanned_at: string
  deployments: SkillDeployment[]
}

export interface SkillVersionSummary {
  scan_id: number
  name: string
  hash: string
  risk: string
  status: string
  scanner_version: string
  scanned_at: string
  deployment_count: number
  deployment_status: 'active' | 'removed' | 'none'
}

export interface SkillDiffChange<T> {
  key: unknown
  before: T
  after: T
}

export interface SkillDiffKeyed<T> {
  added: T[]
  removed: T[]
  changed: Array<SkillDiffChange<T>>
}

export interface SkillDiff {
  base: { scan_id: number; hash: string; risk: string; scanner_version: string; scanned_at: string }
  target: { scan_id: number; hash: string; risk: string; scanner_version: string; scanned_at: string }
  risk: {
    from: string
    to: string
    changed: boolean
    direction: 'up' | 'down' | 'same'
    subscores: Record<string, { from: number; to: number; delta: number }>
  }
  findings: SkillDiffKeyed<SkillFinding> & { unchanged_count: number }
  contracts: {
    can: Record<'tools' | 'fs_read' | 'fs_write' | 'net', { added: string[]; removed: string[] }> & {
      exec: { from: boolean; to: boolean; changed: boolean }
    }
    must: SkillDiffKeyed<{ trigger: string; before: string; action: string; verifiability?: string }>
    cannot: SkillDiffKeyed<{ rule: string; action: string; verifiability?: string }>
  }
  dicv: {
    decl_vs_impl: { from: string; to: string; changed: boolean }
    intent_grade: { from: string; to: string; changed: boolean }
    injection_alert: { from: boolean; to: boolean; changed: boolean }
    items: SkillDiffKeyed<SkillDicvItem>
  }
}

// ── Event cards (ToolCallCard / ApiCallCard) ──

export interface LlmAnalysis {
  decision: string
  reason?: string
  reasoning?: string
  severity?: string
  confidence?: number
  signals?: string[]
  reviewPriority?: string
  policyAdjusted?: boolean
  watcherDecision?: string
}

export interface LlmUsage {
  input?: number
  output?: number
  cacheRead?: number
  cacheWrite?: number
  total?: number
}

export interface ToolEvent {
  kind: 'tool'
  toolCallId: string
  hostId: string
  hostName?: string
  toolName: string
  toolKind?: string
  params?: unknown
  runId?: string
  agentId?: string
  sessionId?: string
  sessionReliable?: boolean
  intent?: string | null
  timestamp: string
  status: 'pending' | 'analyzed' | 'resolved'
  version?: number
  analysis?: LlmAnalysis
  decision?: string
  decisionReason?: string
  auto?: boolean
  decidedBy?: string
  adjusted?: boolean
  reviewPriority?: string
  guardHits?: number
  violation?: { kind: string; rule: string; skill: string; reason: string; evidence: string; action: string }
  createdAt: number
}

export interface ApiEvent {
  kind: 'api'
  runId: string
  hostId: string
  hostName?: string
  sessionId?: string
  provider: string
  model: string
  systemPrompt?: string
  prompt?: string
  historyMessageCount?: number
  tools?: string[]
  timestamp: string
  response?: string
  usage?: LlmUsage
  outcome?: string
  durationMs?: number
  ttftMs?: number
  reqBytes?: number
  resBytes?: number
  hiddenAlert?: string
  createdAt: number
}
