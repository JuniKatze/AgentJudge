// 本文件只保留两类类型：
// 1. WebSocket 消息域（/ws 不在 OpenAPI 契约内，无法由后端生成）；
// 2. 跨页面共用的值域类型（Severity / ReviewPriority）。
// 所有 HTTP API 响应类型一律来自 src/lib/api-generated（openapi.json 生成），
// 禁止在此手写 API 类型副本——否则会与后端契约漂移。

export type ConnState = 'connected' | 'connecting' | 'failed' | 'unconnected'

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
  analysis?: {
    decision: string
    reason?: string
    reasoning?: string
    severity?: string
    confidence?: number
    signals?: string[]
    policyAdjusted?: boolean
    watcherDecision?: string
    reviewPriority?: string
  }
  rule?: EventRuleMeta
  deliveryAcknowledged?: boolean
  deliveryApplied?: boolean
  deliveryReason?: string
  watcherDiagnosis?: { category?: string; summary?: string; queue_ms?: number }
  modelAttempts?: Array<{ model: string; elapsedMs: number; status?: string; reason?: string }>
}

export interface ApprovalProgressMsg {
  type: 'approval_progress'
  toolCallId: string
  hostId: string
  version?: number
  sequence: number
  phase: string
  model: string
  iteration: number
  elapsedMs: number
  modelElapsedMs: number
  fallbackReason?: string
  lastHeartbeatAt: string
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
  action: string // "deny" | "inspect"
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
  | ApprovalResolvedMsg
  | ApprovalProgressMsg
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

// ── 值域类型（跨页面共用，非 API 响应形状） ──

export type Severity = 'low' | 'medium' | 'high' | 'critical'
export type ReviewPriority = 'none' | 'routine' | 'urgent' | 'critical'
