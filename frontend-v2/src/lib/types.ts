// ── Host ──

export interface Host {
  id: string
  name: string
  address: string
  token: string
  enabled: boolean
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
