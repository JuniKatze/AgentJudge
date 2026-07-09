// Wire-format types mirroring the WebSocket protocol (field names must match the
// backend exactly — see app/transport + app/engine/pipeline).

export interface HostStatusMsg {
  type: 'host_status'
  hostId: string
  status: string
}

export interface ApprovalRequest {
  type: 'approval_request'
  timestamp: string
  toolName: string
  toolKind?: string
  toolInputKind?: string
  toolCallId: string
  runId?: string
  params?: unknown
  derivedPaths?: unknown
  agentId?: string
  sessionId?: string
  sessionReliable?: boolean // 会话关联是否可靠(false → 时间轴标「⚠ 关联不可靠」)
  intent?: string | null
  hostId: string
  hostName?: string
}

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

export interface ApprovalAnalysis {
  type: 'approval_analysis'
  toolCallId: string
  hostId: string
  llm_analysis: LlmAnalysis
}

export interface ApprovalResolved {
  type: 'approval_resolved'
  toolCallId: string
  decision: string
  hostId: string
  reason?: string
  auto?: boolean
  decidedBy?: string // "rules" | "watcher" | "policy" | "operator"
  adjusted?: boolean
  watcherDecision?: string
}

export interface LlmUsage {
  input?: number
  output?: number
  cacheRead?: number
  cacheWrite?: number
  total?: number
}

export interface LlmInput {
  type: 'llm_input'
  timestamp: string
  runId: string
  sessionId?: string
  provider: string
  model: string
  systemPrompt?: string
  prompt?: string
  historyMessageCount?: number
  tools?: Array<{ function?: { name?: string }; name?: string }>
  hostId: string
  hostName?: string
  hiddenAlert?: string
}

export interface LlmOutput {
  type: 'llm_output'
  runId: string
  assistantTexts?: string[] | string
  usage?: LlmUsage
  hostId: string
  hiddenAlert?: string
}

export interface ModelCallEnded {
  type: 'model_call_ended'
  runId: string
  outcome: string
  durationMs?: number
  timeToFirstByteMs?: number
  requestPayloadBytes?: number
  responseStreamBytes?: number
  hostId: string
}

// Batch of recent events replayed to a viewer on (re)connect (page refresh) so
// the live conversation survives. Backend never nests snapshots.
export interface SnapshotMsg {
  type: 'snapshot'
  events: WsMessage[]
}

// 运行时契约越界 / 规范违反 / 诱捕命中 —— 后端 ContractGuard / honeytoken 广播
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

// 数据流边 —— 后端数据流门命中时广播(方案 §4 核心产物)。call 级关联,非字段级污点。
export interface DataflowEvent {
  tool_call_id: string
  kind: string // source: "creds"|"private_file"|"external_content"  sink: "external_send"|"exec"
  detail: string
}
export interface DataflowEdge {
  source_event: DataflowEvent
  sink_event: DataflowEvent
  source_skill?: string
  sink_skill?: string
  cross_skill?: boolean
  rule: string
  op: string // "->" 跨调用任意距离 | "~>" 同一调用内读+发
  action: string // "deny" | "ask"
  severity: string // "low"|"medium"|"high"|"critical"
  evidence_level: string // 固定 "call_provenance" —— 诚实标签
}
export interface DataflowEdgeMsg extends DataflowEdge {
  type: 'dataflow_edge'
  hostId: string
  sessionId: string
  reliable?: boolean
}

// 历史会话 trace(后端 /api/audit/sessions/{id}/trace 返回的 4 类事件)
export interface ApiTraceEvent {
  seq: number
  kind: string // "model_run" | "tool_call" | "decision" | "dataflow_edge"
  ts: string
  payload: Record<string, unknown>
}
export interface ApiTrace {
  session_id: string
  trace: ApiTraceEvent[]
}

// 闭环反哺(方案 §5.1):运行期证据 × 契约 → 契约修正候选
export interface SkillRevisionCandidate {
  skill: string
  field: string
  from: string
  to: string
  kind: string // "decl_vs_impl_observed" | "risk_observed_higher"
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

// KPI/评估(方案 §4):有标签语料回归分 + 无标签线上观测分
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

export type WsMessage =
  | HostStatusMsg
  | ApprovalRequest
  | ApprovalAnalysis
  | ApprovalResolved
  | LlmInput
  | LlmOutput
  | ModelCallEnded
  | SnapshotMsg
  | SkillViolationMsg
  | DataflowEdgeMsg

// ── AgentJudge：Skill 契约 / 体检(mirror app/skill) ──
// 行(AST 实测)的一条能力，带证据链：文件/行号/代码/置信度/确定性
export interface SkillCapability {
  type: string // "network.post" | "network.get" | "fs.read" | "fs.write" | "exec" | "creds.read"
  target: string // host / 路径 / 调用名
  source: string // "ast" | "regex"
  evidence: { file: string; line: number; code: string }
  confidence: number
  certainty: string // "confirmed" | "uncertain"
}

// 单文件污点流：source→sink 证据级外泄
export interface SkillTaint {
  var: string
  source_desc: string
  sink_desc: string
  file: string
  lines: number[]
}

// DICV 逐维度言行对照
export interface SkillDicvItem {
  capability: string // "network" | "fs.write" | "exec" | "reads_private" | "taint"
  status: string // "under-declared" | "over-declared" | "matched"
  detail: string
  risk_hint: string // "low" | "medium" | "high"
}

export interface SkillContract {
  skill: string
  package_hash: string
  can: { tools: string[]; fs_read: string[]; fs_write: string[]; net: string[]; exec: boolean }
  must: Array<{ trigger: string; before: string; action: string; verifiability?: string }>
  cannot: Array<{ rule: string; action: string; verifiability?: string }>
  trifecta: { reads_private: boolean; handles_untrusted: boolean; external_comms: boolean }
  decl_vs_impl: string // "consistent" | "divergent"
  intent_grade: string // "ok" | "suspicious" | "over"
  // ── detail（证据链 / 治理产物；后端 detail 列，旧库行可能缺，故均可选）──
  capabilities?: SkillCapability[]
  taint?: SkillTaint[]
  recommendations?: string[]
  dicv_items?: SkillDicvItem[]
  injection_alert?: boolean
  risk?: string
  risk_subscores?: Record<string, number>
  decl_source?: string // "regex" | "llm+regex"（言的来源：纯正则地板 / DeepSeek 精修后取严合并）
  // 三元组各轴的「来源 + certainty」拆分（§2③）；旧库行可能缺，故可选
  trifecta_evidence?: {
    reads_private?: TrifectaSource[]
    handles_untrusted?: TrifectaSource[]
    external_comms?: TrifectaSource[]
  }
}

export interface TrifectaSource {
  source: string // "network_read:<host>" | "doc_declared" | "param:<name>" | …
  certainty: string // "confirmed" | "declared" | "uncertain"
  evidence?: { file: string; line: number }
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
  risk: string // "low" | "high" | "critical"
  status: string // "active" | "stale"
  hash: string
}

export interface SkillSummary {
  name: string
  risk: string
  status: string
  hash: string
}

// 近期拦截/转人工(审计历史)— GET /api/audit/blocks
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

export interface Host {
  id: string
  name: string
  address: string
  token?: string
  status?: string
  enabled?: boolean
}

export interface WatcherConfig {
  enabled: boolean
  baseUrl: string
  apiKey: string
  apiFormat: string
  model: string
  concurrency: number
}

// ops section — global fail-closed params (not per-host overridable;
// resolve_effective skips ops, so this is read-only in the host view).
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

// ── Audit / stats (mirror app/audit/store.py) ──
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

// ── Rules / self-learning review queue (mirror app/rules/store.py) ──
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

// ── Per-host config/rules views ──
export type ConnState = 'unconnected' | 'connecting' | 'connected' | 'failed'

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
