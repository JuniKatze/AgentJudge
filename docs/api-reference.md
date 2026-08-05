# AgentJudge API 参考

面向集成开发者与 AI agent。所有 HTTP 接口均为 JSON；WebSocket 见文末。
示例中的返回体为代表性形状，字段以 `main` 分支代码为准（改接口必须同步本文与
前后端测试）。

## 约定

- 基准地址：`http(s)://<host>:3001`（或经反向代理的域名根路径）。
- 认证：登录后服务端下发 HttpOnly、SameSite=Strict 会话 Cookie，浏览器自动携带；
  非浏览器客户端需保存 `Set-Cookie` 并在后续请求回传。
- 错误：非 2xx 时返回 `{"detail": "..."}`（部分接口用 `{"error": "..."}`）。
- 登录/签名审批之外的接口均要求已认证会话，未认证返回 401。

## 认证

### POST /api/auth/login

请求：

```json
{"username": "admin", "password": "********"}
```

响应 200（并下发会话 Cookie）：

```json
{
  "user": {"username": "admin", "hasAvatar": false, "avatarVersion": null},
  "sessionId": "019f...",
  "expiresAt": "2026-07-31T16:00:00.000Z"
}
```

错误：401 用户名或密码错误；429 登录尝试过多；503 管理员未初始化。

### GET /api/auth/me
返回当前管理员信息；未登录 401。

### POST /api/auth/logout
撤销当前会话；随后请求回到 401。

### PUT /api/auth/password ｜ PUT /api/auth/profile ｜ GET /api/auth/avatar
修改密码（其他会话立即失效）、修改用户名/头像、取头像。

## 事件与统计

| 接口 | 用途 |
|---|---|
| `GET /api/stats?host_id=` | 集群统计（主机数、调用数、阻断数等） |
| `GET /api/events?range_key=1h|24h|7d` | 统一事件投影：工具/模型/未终结审批，均带单调 `version` |
| `GET /api/alerts?host_id=` | 审计告警（如隐写注入、诱捕令牌命中） |

`GET /api/events` 返回：

```json
{
  "events": [
    {
      "type": "approval_projection", "kind": "tool", "toolCallId": "call_01",
      "hostId": "host-a", "status": "pending", "version": 2,
      "timestamp": "2026-07-31T08:00:00+00:00"
    }
  ],
  "range": "1h",
  "since": "2026-07-31T07:00:00+00:00"
}
```

## 审批

### GET /api/approvals?state=&limit=
按状态列出持久化审批（`state` 可空）。状态：`received / evaluating /
pending_operator / decision_sent / pointer_ack / closed / failed`。

### GET /api/approvals/{host_id}/{tool_call_id}/history
单事件的状态变更历史。响应中的 `history` 是状态迁移，`reviews` 是双人复核的结构化
记录（复核人不可变用户 ID、阶段、理由和时间）。

### POST /api/approvals/signed-decision
一次性签名审批（免登录）。请求：

```json
{
  "host_id": "host-a",
  "tool_call_id": "call_01",
  "action": "allow",
  "reason": "电话确认的放行理由（allow 必填，写入审计）",
  "token": "<HMAC 令牌，生成规则见 backend/setting/sign.py>"
}
```

响应：`{"ok": true, "decision": "allow", "tool_call_id": "call_01"}`。
错误：400 allow 未填理由；403 令牌无效/过期/不匹配；409 令牌已被使用或事件已处理；
503 签名密钥未初始化。令牌一次性消费，同一链接只能裁决一次。

### POST /api/approvals/{tool_call_id}/extend
延长人工窗口（`{seconds}` 默认 30，累计上限 300s）；需要 `admin`/`approver` 角色。

### GET /api/notifications?tool_call_id=
审批通知发送留痕（通道、状态、错误、第几次尝试）。登录即可查看。

### GET /api/reviews?priority=&limit=
事后审计队列（v2）：列出 `state=pending` 的待复核调用，按
critical → urgent → routine 与截止时间排序。需要 `admin`/`approver`/`auditor` 角色。

响应：

```json
{
  "reviews": [{
    "tool_call_id": "call_01", "host_id": "host-a", "session_id": "sess-1",
    "priority": "urgent", "state": "pending", "decision": "allow",
    "reason": "...", "severity": "medium", "confidence": 0.55,
    "agent_trace": [{"iteration": 1, "role": "tool_call", "content": "check_dataflow", "detail": []}],
    "precontext": {"rules_ask_hits": [], "session_allow": false},
    "created_at": "...", "due_at": "..."
  }],
  "count": 1
}
```

### POST /api/reviews/{tool_call_id}/resolve
审计员处置一条复核项。请求：

```json
{"resolution": "confirmed", "note": "人工复核确认无异常"}
```

`resolution ∈ {confirmed, rejected, false_positive, suggest_rule}`；成功返回
`{"ok": true, "review": {...}}`，已处理/不存在返回 404。需要
`admin`/`approver`/`auditor` 角色。

## 用户管理（仅管理员）

| 接口 | 说明 |
|---|---|
| `GET /api/users` | 用户清单（角色/启用状态） |
| `POST /api/users` body `{username, password, role: "approver"|"auditor"}` | 创建审批人/审计只读 |
| `PATCH /api/users/{id}` body `{active}` | 停用/启用（停用即撤销会话） |
| `POST /api/users/{id}/reset-password` body `{password}` | 重置密码 |

## 企业 SSO

| 接口 | 说明 |
|---|---|
| `GET /api/auth/sso-status` | 返回 `{oidc, ldap}` 是否启用 |
| `GET /api/auth/oidc/authorize` | 跳转企业 IdP（302） |
| `GET /api/auth/oidc/callback` | 换 code、验签、自动开立账户、颁发会话并回跳 `/` |
| `POST /api/auth/ldap` body `{username, password}` | LDAP 绑定登录，返回与 `login` 相同结构 |

SSO 开立账户的默认角色：邮箱在 `AGENTJUDGE_OIDC_ADMIN_EMAILS` → admin；
`APPROVER_EMAILS` → approver；其余 → auditor（LDAP 同理按 DN 名单）。

## 规则

### GET /api/rules?group_id=

```json
{
  "builtin": [{"id": "r1", "pattern": "...", "reason": "..."}],
  "candidate": [{"id": "9", "pattern": "cat\\s+/etc/shadow", "confidence": 0.95,
                 "advice": {"recommendation": "observe", "score": 95, "reasons": []},
                 "explanation": {"summary": "...", "targets": [], "warnings": []}}],
  "shadow": [], "active": [], "rejected": [], "retired": [], "pending": []
}
```

候选/影子行带 `advice`（晋升建议）与 `explanation`（规则解释）。

### 规则生命周期

| 接口 | 说明 |
|---|---|
| `POST /api/rules/candidates/{id}/shadow` body `{scope_id}` | 候选进入影子验证 |
| `POST /api/rules/pending/{id}/approve` body `{scope: "global"|"group", scope_id, mandatory}` | 生效；返回 `replay`+`advice`；过宽时 409 `{"detail": {"blocked": true, "conflicts": [...]}}` |
| `POST /api/rules/pending/{id}/reject` | 拒绝候选 |
| `POST /api/rules/{id}/false-positive` body `{note, tool_call_id}` | 影子规则误报反馈 |
| `POST /api/rules/{id}/retire` | 生效规则退役 |

### 例外与版本

| 接口 | 说明 |
|---|---|
| `GET /api/rules/exceptions?rule_id=` | 例外清单 |
| `POST /api/rules/{id}/exceptions` body `{scope_type, scope_id, reason, expires_at}` | 创建例外（范围内规则不生效） |
| `POST /api/rules/exceptions/{id}/revoke` | 吊销例外 |
| `GET /api/rules/{id}/versions` | 版本快照（`{versions:[...]}`） |
| `POST /api/rules/{id}/rollback` body `{to_version}` | 回滚到历史版本 |

## 策略试运行

### POST /api/trial-run

请求：

```json
{
  "host_id": "host-a",
  "tool_name": "bash",
  "params": {"command": "cat /etc/shadow"},
  "intent": "查看系统用户",
  "include_watcher": true
}
```

`host_id`/`group_id` 至少填一个（都不填按全局）。响应：

```json
{
  "trial_id": "trial:abc...",
  "input": {"host_id": "host-a", "tool_name": "bash", "args_text": "..."},
  "effective_config": {"config_version": "3:2", "watcher": {"model": "..."}, "active_rules": []},
  "layers": [
    {"stage": "honeytoken", "name": "诱捕令牌", "verdict": "clear", "detail": "未命中"},
    {"stage": "rules", "name": "确定性规则", "verdict": "deny", "detail": {"id": "r1"}},
    {"stage": "watcher", "name": "Watcher (LLM 研判)", "verdict": "allow", "detail": {}},
    {"stage": "policy", "name": "策略仲裁", "verdict": "deny", "detail": {}}
  ],
  "final_decision": {"action": "deny", "decided_by": "rules", "reason": "[规则拦截] ..."},
  "self_learning": {"suggested_pattern": null, "eligible": false, "note": "..."}
}
```

`final_decision.action` 为 `allow|deny`（v2 消灭了 ask）；跳过 Watcher 时可为 `null`。
注意：试运行**无副作用**（不交付、不落库、不广播、不登记）。

## Skill

| 接口 | 说明 |
|---|---|
| `GET /api/skills` | 版本摘要列表（风险、部署数） |
| `GET /api/skills/{name}` | 单个 Skill 最新扫描（contract/findings/risk） |
| `GET /api/skills/{name}/versions` | 全部扫描版本 |
| `GET /api/skills/scans/{scan_id}` | 单次扫描详情 |
| `GET /api/skills/scans/{a}/diff/{b}` | 两版本差异（risk 方向、findings、合约、声明对照） |
| `GET /api/skills/deployments` | 部署关系 |
| `GET /api/skills/revisions` | 运行时证据 vs 静态契约的重定级候选 |
| `POST /api/skills/revisions/{skill}/approve` | 采纳重定级（人工） |
| `POST /api/skills/revisions/{skill}/reject` | 拒绝重定级 |
| `POST /api/skills/scan` body `{root}` | 管理员手动扫描；`root` 必须位于 `AGENTJUDGE_SKILL_SCAN_ROOTS` 允许的目录内 |

## 审计

| 接口 | 说明 |
|---|---|
| `GET /api/audit/sessions?limit=&host_id=` | 会话摘要 |
| `GET /api/audit/sessions/{id}` | 会话详情 |
| `GET /api/audit/sessions/{id}/trace` | 会话 trace（调用链 + 裁决依据） |
| `GET /api/audit/rule-hits` `GET /api/audit/blocks` `GET /api/audit/timeseries` | 规则命中、阻断、时间序列 |
| `GET /api/audit/verify` | 审计链完整性 `{"ok":true,"total":N,"verified":N,"brokenAt":null}` |
| `GET /api/audit/retention?days=` | 查看保留截止时间、候选会话数和外部锚配置状态 |
| `POST /api/audit/retention/run` | 管理员显式分批清理；body `{days,limit,confirm:"PURGE"}`；无外部锚时拒绝 |

`GET /metrics` 不使用管理端 Cookie，而使用独立的
`Authorization: Bearer <AGENTJUDGE_METRICS_TOKEN>`。变量未配置时返回 404；输出只包含低基数
Prometheus 聚合指标。
| `GET /api/audit/export?format=json|html&range=1h|24h|7d` | 导出（默认脱敏），`Content-Disposition: attachment` |
| `GET /api/audit/eval` | 评估 KPI |

## Watcher 诊断与系统自检

### GET /api/watcher/diagnostics?limit=50

```json
{
  "entries": [{
    "id": "...", "ts": "2026-07-31T08:00:00+00:00",
    "session_id": "...", "tool_name": "bash",
    "model": "deepseek-v4-pro", "attempted_models": ["deepseek-v4-pro"],
    "budget_ms": 10000, "latency_ms": 812,
    "outcome": "ok", "degradation": "none",
    "decision": "allow", "severity": "low", "confidence": 0.9,
    "signals": [], "reason": "...", "error": "",
    "sent": {"intent": null, "args": "***", "recent_calls": 3}
  }],
  "count": 1
}
```

`degradation`：`none|disabled|fallback_used|timeout|llm_error|parse_failure`。

### POST /api/system/self-check

```json
{
  "checked_at": "2026-07-31T08:00:00+00:00",
  "summary": {"ok": 7, "warn": 1, "fail": 0},
  "checks": [
    {"key": "postgresql", "name": "PostgreSQL", "status": "ok", "detail": "SELECT 1 通过 · 耗时 2ms"},
    {"key": "time_skew", "name": "时间偏移", "status": "ok", "detail": "偏差 0.01s"},
    {"key": "watcher", "name": "Watcher", "status": "ok", "detail": "已配置 · 模型 ..."},
    {"key": "pointer", "name": "Pointer", "status": "warn", "detail": "0/2 台已连接"},
    {"key": "protocol_version", "name": "协议版本", "status": "ok", "detail": "v1"},
    {"key": "approval_backlog", "name": "审批积压", "status": "ok", "detail": "待复核 0 条"},
    {"key": "unconfirmed_decisions", "name": "未确认裁决", "status": "ok", "detail": "0 条"},
    {"key": "audit_integrity", "name": "审计完整性", "status": "ok", "detail": "N/N 条已校验"}
  ]
}
```

## 配置

### GET /config

```json
{
  "watcher": {"enabled": true, "baseUrl": "https://api.deepseek.com",
              "apiKey": "********abcd", "apiFormat": "openai",
              "model": "deepseek-v4-pro", "concurrency": 5, "timeout": 10,
              "fallback_models": [], "credential": "watcher_api_key"},
  "policy": {"maxAutoAllowSeverity": "medium", "minAllowConfidence": 0.6,
             "lowConfidenceFloor": 0.4, "lowConfidenceAllowPriority": "urgent",
             "lowConfidenceDenyPriority": "urgent",
             "fallbackPriority": "critical", "minDenyHighSeverityPriority": "urgent"},
  "dlp": {"enabled": true, "trustedHosts": ["api.github.com"]},
  "ops": {"noViewerGraceSeconds": 20},
  "notify": {"enabled": false, "publicBaseUrl": "", "email": {}, "feishu": {}},
  "masking": {"enabled": true, "broadcast": true, "logs": true, "export": true},
  "watcherCredential": {"configured": true, "lastFour": "abcd", "version": 3},
  "version": 12
}
```

密钥只返回掩码；明文存于加密凭据库。

### PUT /config
部分更新以上各段；`watcher.apiKey` 传掩码值表示"不修改"。
保存后 Backend 会重新加载 Watcher 客户端与各策略。

### POST /config/test body `{watcher:{...}}`
测试 Watcher 连通性：`{"ok": true}` 或 `{"ok": false, "error": "..."}`。

### POST /config/models body `{watcher:{...}}`
拉取 Provider 模型列表：`{"ok": true, "models": [{"id": "...", "name": "..."}]}`。

## 主机与主机组

| 接口 | 说明 |
|---|---|
| `GET /hosts` | 主机列表（含状态） |
| `POST /hosts` body `{name, address, token, group_id}` | 注册主机 |
| `PUT /hosts/{id}` `DELETE /hosts/{id}` | 编辑 / 删除 |
| `POST /hosts/{id}/connect` `POST /hosts/{id}/disconnect` | 手动连接/断开 |
| `GET /hosts/{id}/config` `GET /hosts/{id}/rules` | 单主机有效配置/规则（调试） |
| `GET /groups` `POST /groups` `PUT /groups/{id}` `DELETE /groups/{id}` | 主机组 |
| `GET /groups/{id}/config` `PUT /groups/{id}/config` | 组级配置（Watcher/策略/DLP 子集） |

## 凭据

| 接口 | 说明 |
|---|---|
| `GET /api/credentials` | 全部加密凭据元数据（不含明文） |
| `DELETE /api/credentials/{name}` | 吊销凭据（保留轮换历史） |

凭据内容通过 `PUT /config` 的 `watcher.apiKey` 或 Vault 导入写入。

## WebSocket（Viewer）

- 路径：`/ws`（登录 Cookie 鉴权）。
- 连接后服务端先推 `host_status` 列表与 `snapshot`（重连时清空/恢复客户端状态）。
- 事件：`snapshot`（连接时权威重建）与 `host_status / approval_request /
  approval_analysis / approval_resolved / approval_conflict / llm_input /
  llm_output / model_call_ended / rule_shadow_match / skill_violation /
  skill_synced / skill_removed / dataflow_edge / coexist_warning /
  approval_escalated / approval_reviewed / approval_error`。
- `approval_analysis` 额外携带 `approvers`（本事件可处理人）与 `dualReview`；
  前端据此禁用未分配审批人的按钮，并展示"已预审，待第二人确认"。
- 审批生命周期消息携带 `version`；**客户端必须按 version 丢弃过期消息**
  （见 `frontend/src/lib/store.ts`）。

## 通用约定与注意事项

- 时间字段为 ISO 8601（UTC，`+00:00`）。
- `limit` 类参数有上限（如 2000），超限按上限截断。
- 角色：配置/主机组/凭据/规则治理/用户管理仅 `admin`；审批与延长窗口需
  `admin`/`approver`；`auditor` 只读。
- 接口变更会同步更新本文与测试；发现不一致以代码为准并向项目提交 issue。
