// ── Host ──

export interface Host {
  id: string
  name: string
  address: string
  token: string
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
  host_id: string
  host_name: string
  status: string // connected | connecting | error | failed | disconnected
}

export interface ApprovalRequestMsg {
  type: 'approval_request'
  toolCallId: string
  toolName: string
  params: Record<string, unknown>
  runId: string
  sessionId: string
  hostId: string
  hostName: string
  intent?: string
}

export interface ApprovalAnalysisMsg {
  type: 'approval_analysis'
  toolCallId: string
  decision: string
  severity: string
  confidence: number
  reasoning: string
}

export interface ApprovalResolvedMsg {
  type: 'approval_resolved'
  toolCallId: string
  finalAction: string
  decidedBy: string
  finalReason: string
}

export interface LlmInputMsg {
  type: 'llm_input'
  provider: string
  model: string
  runId: string
  sessionId: string
  hostId: string
  prompt: string
}

export interface LlmOutputMsg {
  type: 'llm_output'
  provider: string
  model: string
  runId: string
  usage?: { input_tokens: number; output_tokens: number }
}

export interface ModelCallEndedMsg {
  type: 'model_call_ended'
  provider: string
  model: string
  runId: string
  hostId: string
  outcome: string
  durationMs: number
}

export interface SnapshotMsg {
  type: 'snapshot'
  events: WsMessage[]
}

export type WsMessage =
  | HostStatusMsg
  | ApprovalRequestMsg
  | ApprovalAnalysisMsg
  | ApprovalResolvedMsg
  | LlmInputMsg
  | LlmOutputMsg
  | ModelCallEndedMsg
  | SnapshotMsg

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
}

// ── Config ──

export interface WatcherConfig {
  enabled: boolean
  baseUrl: string
  apiKey: string
  apiFormat: string
  model: string
  concurrency: number
}

export interface OpsConfig {
  noViewerGraceSeconds: number
}

export interface DlpConfig {
  enabled: boolean
  trustedHosts: string[]
}

export type Severity = 'low' | 'medium' | 'high' | 'critical'
export type PolicyAction = 'allow' | 'ask' | 'deny'

export interface PolicyConfig {
  maxAutoAllowSeverity: Severity
  minAllowConfidence: number
  fallbackAction: PolicyAction
  denyDowngrade: boolean
  denyDowngradeBelow: number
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

// ── Rules ──

export interface BuiltinRule {
  id: string
  pattern: string
  reason: string
}

export interface ActiveRule extends BuiltinRule {
  source_tool?: string
  confidence?: number
  rule_type?: string
  approved_at?: string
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
}

export interface RulesBundle {
  builtin: BuiltinRule[]
  active: ActiveRule[]
  pending: RuleCandidate[]
}

export interface HostConfigView {
  global: { watcher: WatcherConfig; policy: PolicyConfig; dlp: DlpConfig }
  override: Record<string, unknown>
  effective: { watcher: WatcherConfig; policy: PolicyConfig; dlp: DlpConfig }
}

export interface HostRulesView {
  globalActive: BuiltinRule[]
  disabled: string[]
  added: ActiveRule[]
  pending: RuleCandidate[]
}

// ── Trace ──

export interface ApiTraceEvent {
  seq: number
  kind: string
  ts: string
  payload: Record<string, unknown>
}

export interface ApiTrace {
  session_id: string
  trace: ApiTraceEvent[]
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
}

export interface SkillSummary {
  name: string
  risk: string
  status: string
  hash: string
}

export interface SkillRevisionCandidate {
  skill: string
  field: string
  from: string
  to: string
  kind: string
  observed_behavior: string
  execution_status: string
  evidence_level: string
  confidence: string
  reason: string
  evidence: number[]
}

export interface SkillRevisionRow {
  skill: string
  observed_edges: number
  candidate: SkillRevisionCandidate | null
}

// ── Event cards (ToolCallCard / ApiCallCard) ──

export interface LlmAnalysis {
  decision: string
  reason?: string
  reasoning?: string
  severity?: string
  confidence?: number
  signals?: string[]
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
  analysis?: LlmAnalysis
  decision?: string
  decisionReason?: string
  auto?: boolean
  decidedBy?: string
  adjusted?: boolean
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

// ── LLM analysis / usage (mirror frontend/src/lib/types.ts) ──

export interface LlmAnalysis {
  decision: string
  reason?: string
  reasoning?: string
  severity?: string
  confidence?: number
  signals?: string[]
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

// ── Skill violation / dataflow (mirror frontend/src/lib/types.ts) ──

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

// ── Audit trace (mirror frontend/src/lib/types.ts) ──

export interface ApiTraceEvent {
  seq: number
  kind: string
  ts: string
  payload: Record<string, unknown>
}

export interface ApiTrace {
  session_id: string
  trace: ApiTraceEvent[]
}

// ── Skill revision candidates (mirror frontend/src/lib/types.ts) ──

export interface SkillRevisionCandidate {
  skill: string
  field: string
  from: string
  to: string
  kind: string
  observed_behavior: string
  execution_status: string
  evidence_level: string
  confidence: string
  reason: string
  evidence: number[]
}

export interface SkillRevisionRow {
  skill: string
  observed_edges: number
  candidate: SkillRevisionCandidate | null
}

// ── Eval (mirror frontend/src/lib/types.ts) ──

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

// ── Skill contract / capabilities (mirror frontend/src/lib/types.ts) ──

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
}

export interface SkillSummary {
  name: string
  risk: string
  status: string
  hash: string
}

// ── Audit blocks / sessions / stats (mirror frontend/src/lib/types.ts) ──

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

// ── Config: watcher / ops / dlp / policy (mirror frontend/src/lib/types.ts) ──

export interface WatcherConfig {
  enabled: boolean
  baseUrl: string
  apiKey: string
  apiFormat: string
  model: string
  concurrency: number
}

export interface OpsConfig {
  noViewerGraceSeconds: number
}

export interface DlpConfig {
  enabled: boolean
  trustedHosts: string[]
}

export type Severity = 'low' | 'medium' | 'high' | 'critical'
export type PolicyAction = 'allow' | 'ask' | 'deny'

export interface PolicyConfig {
  maxAutoAllowSeverity: Severity
  minAllowConfidence: number
  fallbackAction: PolicyAction
  denyDowngrade: boolean
  denyDowngradeBelow: number
}

// ── Audit sessions / calls (mirror frontend/src/lib/types.ts) ──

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

// ── Stats (mirror frontend/src/lib/types.ts) ──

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

// ── Rules (mirror frontend/src/lib/types.ts) ──

export interface BuiltinRule {
  id: string
  pattern: string
  reason: string
}

export interface ActiveRule extends BuiltinRule {
  source_tool?: string
  confidence?: number
  rule_type?: string
  approved_at?: string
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
}

export interface RulesBundle {
  builtin: BuiltinRule[]
  active: ActiveRule[]
  pending: RuleCandidate[]
}

// ── Per-host config / rules views (mirror frontend/src/lib/types.ts) ──

export interface HostConfigView {
  global: { watcher: WatcherConfig; policy: PolicyConfig; dlp: DlpConfig }
  override: Record<string, unknown>
  effective: { watcher: WatcherConfig; policy: PolicyConfig; dlp: DlpConfig }
}

export interface HostRulesView {
  globalActive: BuiltinRule[]
  disabled: string[]
  added: ActiveRule[]
  pending: RuleCandidate[]
}
