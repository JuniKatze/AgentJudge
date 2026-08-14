# AgentJudge API 对接指南

本文面向甲方集成工程师,描述 AgentJudge 后端 HTTP API 与 WebSocket 协议的
完整对接契约。所有路径、方法、权限、参数与状态码均直接取自源码
(`backend/api/*.py`、`backend/server.py`),可与代码逐条核对。

相关文档:[../README.md](../README.md)(总览)、[architecture.md](architecture.md)
(裁决链与模块设计)。认证与 SSO 细节见 [sso.md](sso.md),部署与运维见
[deployment.md](deployment.md)、[operations.md](operations.md)。

## 1. 概览

### 1.1 服务入口

- FastAPI 单体应用,由 `backend/server.py` 装配;默认监听 `localhost:3001`
  (`PORT = 3001`),启动命令:`cd backend && uv run python -m server`。
- 全部业务端点位于 `/api/*`;健康检查与指标在 `/health/*`、`/metrics`;
  静态前端由 `/` 与 `/assets/*` 提供,未匹配的浏览器导航(带 `Accept: text/html`)
  回退到 SPA 外壳,API 未匹配路径返回 `404 {"detail":"Not Found"}`。

### 1.2 认证模型

- **会话 Cookie**:登录成功后服务端下发 `agentjudge_session` Cookie
  (`HttpOnly`、`SameSite=strict`、`path=/`;HTTPS 或
  `AGENTJUDGE_COOKIE_SECURE=1` 时附加 `Secure`),有效期 12 小时
  (`time_budget.SESSION_TTL_S = 12*60*60`)。所有受保护端点凭该 Cookie 识别
  会话,服务端每次请求触达会话(可滑动续期)。
- **两角色**:`admin`(管理员)与 `auditor`(审计员)。权限依赖链:
  - `require_auth` — 无有效会话 → `401 {"detail":"unauthorized"}`;
  - `require_admin` — 角色非 `admin` → `403 {"detail":"需要管理员权限"}`;
  - `require_auditor` — 角色非 `admin`/`auditor` → `403 {"detail":"需要审计权限"}`。
- **SSO**:可选启用 OIDC 与 LDAP(`GET /api/auth/sso-status` 查询启用状态)。
  SSO 登录成功的用户自动建档为 `sso:<username>`(截断至 40 字符),角色由
  OIDC claims / LDAP 结果映射;详见 [sso.md](sso.md)。
- **登录限流**:同一来源 IP 在 5 分钟窗口内失败 5 次(`LOGIN_MAX_FAILURES=5`,
  `LOGIN_WINDOW_S=300`)后,登录类端点返回 `429`。

### 1.3 待命写围栏

双副本(或多副本)部署时,PostgreSQL advisory lock 选出唯一 **active** 实例,
其余为 **standby**。HTTP 中间件(server.py `active_runtime_write_fence`)在
standby 实例上拦截所有**非 GET/HEAD/OPTIONS** 且路径以 `/api/` 开头、但不以
`/api/auth/` 开头的请求,返回:

```
409 {"detail": "当前实例为待命节点，请通过活动节点执行写操作", "code": "standby_instance"}
```

读端点可在任意副本执行;写操作必须打到 active 实例(建议由负载均衡按
`/health/ready` 中的 `supervisionActive` 路由)。

### 1.4 /metrics 的 Bearer Token

`GET /metrics` 独立于会话体系,使用请求头 `Authorization: Bearer <token>`
与 `AGENTJUDGE_METRICS_TOKEN` 环境变量做常数时间比较:

- 未配置该环境变量 → `404`(端点视为不存在);
- Token 缺失或不匹配 → `401` + `WWW-Authenticate: Bearer`;
- 成功 → Prometheus 文本格式(`text/plain; version=0.0.4; charset=utf-8`),
  指标见 [operations.md](operations.md) 与 `backend/api/metrics.py`。

### 1.5 通用约定

- 请求体为 JSON,采用严格契约(`extra="forbid"`,未知字段 → `422`);
  字符串自动去空白。响应模型 `extra="allow"`(前端 openapi-ts 生成契约)。
- 错误统一为 FastAPI 格式 `{"detail": ...}`;写围栏额外带 `code` 字段。
- 审计/复核/事件类响应经掩码策略(`masking`)处理,工具参数、Watcher 研判等
  敏感字段按配置脱敏(`setting/redact.py` 的 `redact_params`)。
- 端点总数:**92 个 HTTP 端点 + 1 个 WebSocket(`/ws`)**,按路由文件统计:
  `auth.py` 15、`hosts.py` 14、`settings.py` 7、`providers.py` 6、
  `rules.py` 13、`runtime.py` 2、`skills.py` 10、`audit.py` 21、
  `server.py` 4(另有 `/ws`)。

## 2. 端点分域清单

权限图例:**公开** = 无需认证;**登录** = 任意有效会话(require_auth);
**admin** = 仅管理员; **auditor** = 管理员或审计员(require_auditor)。

### 2.1 认证 `/api/auth/*`(auth.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/api/auth/login` | 公开 | 用户名密码登录;成功下发会话 Cookie,返回 `{user, sessionId, expiresAt}`;未初始化 `503`(`make admin-init`)、凭据错 `401`、限流 `429` |
| GET | `/api/auth/status` | 公开 | 查询系统是否已初始化、当前是否已认证、用户信息 |
| POST | `/api/auth/logout` | 公开 | 注销当前会话、清除 Cookie、断开该会话的 WebSocket(关闭码 4000) |
| GET | `/api/auth/sso-status` | 公开 | 返回 `{oidc, ldap}` 是否启用 |
| GET | `/api/auth/oidc/authorize` | 公开 | 构造 OIDC 授权 URL 并 302 跳转;未启用 `404`,配置不可解析 `503` |
| GET | `/api/auth/oidc/callback` | 公开 | OIDC 回调:校验 state/nonce(10 分钟 TTL)、换 token、建档 `sso:<username>`、303 回跳 `/` |
| POST | `/api/auth/ldap` | 公开 | LDAP 用户名密码登录(限流同 login),成功后建档并下发 Cookie |
| GET | `/api/auth/me` | 登录 | 当前用户信息(角色/头像版本等) |
| PUT | `/api/auth/profile` | 登录 | 更新用户名与头像(`avatarDataUrl` 为 data URL,仅 PNG/JPEG/WebP,≤512KB;`removeAvatar` 可移除) |
| PUT | `/api/auth/password` | 登录 | 修改密码(须携带当前密码;成功后踢掉该用户其他会话) |
| GET | `/api/auth/avatar` | 登录 | 头像二进制,带 `ETag`/`Cache-Control: private, max-age=3600`;未设置 `404` |
| GET | `/api/users` | admin | 用户列表 |
| POST | `/api/users` | admin | 创建用户(`role` ∈ `admin`/`auditor`,默认 `auditor`);重名 `409` |
| PATCH | `/api/users/{user_id}` | admin | 启用/停用用户(`active`);停用时断开该用户所有 WebSocket |
| POST | `/api/users/{user_id}/reset-password` | admin | 重置用户密码并踢掉其会话 |

### 2.2 主机与分组 `/api/hosts`、`/api/groups`(hosts.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/api/hosts` | 登录 | 主机列表(含实时连线状态,`status` 缺省 `disconnected`;响应不含 token) |
| POST | `/api/hosts` | admin | 注册主机(`name`/`address`/`token`/`group_id`);address 经 Pointer URL 归一化校验,重名 `409`,token 入凭据库 `agent_token:{host_id}` |
| POST | `/api/hosts/{host_id}/connect` | admin | 发起对该主机的 WS 连接 |
| POST | `/api/hosts/{host_id}/disconnect` | admin | 断开连接并广播 `host_status` |
| DELETE | `/api/hosts/{host_id}` | admin | 删除主机(吊销凭据、停止连接),`204` |
| GET | `/api/hosts/{host_id}/config` | 登录 | 主机生效配置(掩码 apiKey/邮箱密码/飞书 webhook),附 `config_version` 形如 `{全局版本}:{组版本}` |
| GET | `/api/hosts/{host_id}/rules` | 登录 | 主机生效规则集合 + `builtin_count`/`active_count` |
| PUT | `/api/hosts/{host_id}` | admin | 更新主机(name/address/token/group_id/enabled);token 更新走凭据库,enabled 变化联动连接启停 |
| GET | `/api/groups` | 登录 | 分组列表 |
| POST | `/api/groups` | admin | 创建分组(`name`),`201` |
| GET | `/api/groups/{group_id}` | 登录 | 分组详情(含 `version`) |
| PUT | `/api/groups/{group_id}` | admin | 更新分组名称与配置(`config` 含 watcher/policy/dlp/ops 等) |
| DELETE | `/api/groups/{group_id}` | admin | 删除分组,`204`;组内仍有主机 `409` |
| PUT | `/api/groups/{group_id}/config` | admin | 覆盖式写分组配置,`204`(watcher.concurrency 越界 `422`) |

### 2.3 配置与凭据 `/api/config`、`/api/credentials`(settings.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/api/config` | admin | 全量设置快照(敏感值掩码)+ `watcherLimits` + `watcherCredential` + `version` |
| PUT | `/api/config` | admin | 保存设置,`204`;必须携带读回的 `version`——缺失/非法 `428`,版本冲突 `409`(提示刷新重试),watcher 运行时激活失败 `503` |
| POST | `/api/config/test` | admin | 用请求体中的 watcher 配置(可引用凭据库或 provider)做一次真实模型调用探测 |
| POST | `/api/config/models` | admin | 探测模型列表(anthropic 格式返回内置清单) |
| DELETE | `/api/config/watcher-credential` | admin | 吊销 watcher API key 并停用运行时 |
| GET | `/api/credentials` | admin | 凭据元数据列表(configured/status/lastFour/version/updatedAt) |
| DELETE | `/api/credentials/{name}` | admin | 吊销指定凭据;若为 watcher 当前所选,同步清除运行时 key |

### 2.4 模型服务 `/api/model-providers`(providers.py)

全部端点 `admin`(router 级同时挂 `require_auth` + `require_admin`)。

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/api/model-providers` | admin | 模型服务列表(含 `credential_configured`) |
| POST | `/api/model-providers` | admin | 创建模型服务(`name`/`api_format` openai\|anthropic/`base_url`/`api_key`),`201`;创建后重建运行时客户端 |
| PUT | `/api/model-providers/{provider_id}` | admin | 更新(必带 `version` 乐观锁,冲突 `409`),随后重建运行时客户端 |
| DELETE | `/api/model-providers/{provider_id}` | admin | 删除;若被 watcher 配置引用则解除引用并重配运行时 |
| POST | `/api/model-providers/{provider_id}/test` | admin | 连通性探测(真实拉取模型目录),失败 `400` |
| POST | `/api/model-providers/{provider_id}/fetch-models` | admin | 拉取模型目录落库(设置 `models_fetched_at`)并重建客户端 |

### 2.5 规则治理 `/api/rules`(rules.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/api/rules` | 登录 | 规则包:内置规则 + 全局/分组规则(可选 `group_id` 过滤) |
| POST | `/api/rules` | admin | 创建手工规则候选(`pattern`/`source_tool`/`reason`/`group_id`/`action` deny\|inspect/`severity`),`201`;重复模式 `409` |
| POST | `/api/rules/candidates/{candidate_id}/shadow` | admin | 候选规则进入影子观测(`scope_id` 限定范围);状态不对 `409` |
| POST | `/api/rules/pending/{candidate_id}/approve` | admin | 批准候选:落库 + 最近 7 天事件回放(replay,2 秒预算)+ 晋升建议(`promotion_advice`);被 `blocked` 时 `409` |
| POST | `/api/rules/candidates/{candidate_id}/activate` | admin | 直接激活候选(复用批准逻辑,同样附带回放与建议) |
| POST | `/api/rules/pending/{candidate_id}/reject` | admin | 拒绝候选,`204` |
| POST | `/api/rules/{rule_id}/false-positive` | admin | 标记误报(附 `note`/`tool_call_id`) |
| POST | `/api/rules/{rule_id}/retire` | admin | 退役活动规则,`204` |
| GET | `/api/rules/exceptions` | 登录 | 例外列表(可选 `rule_id` 过滤;数字字符串按规则 ID 查) |
| POST | `/api/rules/{rule_id}/exceptions` | admin | 创建例外(`scope_type` global\|group\|host、`scope_id`、`reason`、可选 `expires_at`) |
| POST | `/api/rules/exceptions/{exception_id}/revoke` | admin | 撤销例外,`204` |
| GET | `/api/rules/{rule_id}/versions` | 登录 | 规则版本历史 |
| POST | `/api/rules/{rule_id}/rollback` | admin | 回滚到 `to_version`(≥1),返回回滚后的规则行 |

### 2.6 试运行与自检(runtime.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/api/trial-run` | admin | 试运行:对一条虚构工具调用跑完整裁决链(`host_id` 或 `group_id` 指定生效配置;`tool_name`/`params`/`intent`/`include_watcher`),**不落审计** |
| GET | `/api/system/self-check` | 登录 | 运行时自检(系统组件健康汇总) |

### 2.7 Skill `/api/skills`(skills.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| POST | `/api/skills/scan` | admin | 扫描技能目录:根路径必须位于 `AGENTJUDGE_SKILL_SCAN_ROOTS`(`:` 分隔)之内,越界 `403`;非目录 `400`;产出 contract + findings + risk 并落库 |
| GET | `/api/skills` | 登录 | 技能清单(可选 `host_id`) |
| GET | `/api/skills/scans/{scan_id}` | 登录 | 单次扫描明细 |
| GET | `/api/skills/scans/{scan_id}/diff/{other_id}` | 登录 | 两次扫描 diff(技能名不同 `400`) |
| GET | `/api/skills/deployments` | 登录 | 部署记录(可选 `skill_name`/`package_hash`) |
| GET | `/api/skills/revisions` | 登录 | 依据审计数据流边计算建议修订(可选 `host_id`) |
| POST | `/api/skills/revisions/{skill}/approve` | admin | 批准修订候选(apply 到目标风险档),无候选 `404` |
| POST | `/api/skills/revisions/{skill}/reject` | admin | 拒绝修订,`204` |
| GET | `/api/skills/{name}/versions` | 登录 | 技能版本列表(按扫描历史) |
| GET | `/api/skills/{name}` | 登录 | 技能详情,不存在 `404` |

### 2.8 审计、复核与运营读端点(audit.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/api/watcher/diagnostics` | auditor | Watcher 研判诊断条目(可选 `limit`,默认 50) |
| GET | `/api/reviews` | auditor | 复核队列(`state` ∈ pending\|resolved、`priority`、`limit` 默认 200);非法 state `400` |
| POST | `/api/reviews/{tool_call_id}/resolve` | auditor | 提交复核结论(`resolution` ∈ confirmed\|rejected\|false_positive\|suggest_rule,`note` ≤2000);已处理 `404` |
| GET | `/api/approvals` | 登录 | 审批状态列表(可选 `state`、`limit` 默认 200) |
| GET | `/api/approvals/{host_id}/{tool_call_id}/history` | 登录 | 单次调用的状态迁移历史 + 关联复核记录 |
| POST | `/api/approvals/{host_id}/{tool_call_id}/cancel` | auditor | 取消进行中的研判(用户取消);已结束 `404` |
| GET | `/api/notifications` | 登录 | 通知投递尝试记录(可选 `tool_call_id`) |
| GET | `/api/audit/sessions` | 登录 | 审计会话列表(服务端分页:可选 `limit`/`offset`/`host_id`/`query`/`outcome`,返回 `total`+`summary`) |
| GET | `/api/events` | 登录 | **事件台账**(三源调和 + offset 分页),见 §5 |
| GET | `/api/audit/sessions/{session_id}/trace` | 登录 | 会话完整轨迹 |
| GET | `/api/audit/sessions/{session_id}` | 登录 | 会话详情,不存在 `404` |
| GET | `/api/audit/export` | 登录 | 导出审计(`range` ∈ 1h\|24h\|7d 默认 24h、`format` ∈ json\|html 默认 json、可选 `host_id`);返回附件下载,文件名 `agentjudge-audit-{时间戳}.{json|html}`;导出按掩码策略处理 |
| GET | `/api/audit/eval` | 登录 | 标签评测与在线评测(可选 `host_id`) |
| GET | `/api/stats` | 登录 | 审计统计(可选 `host_id`) |
| GET | `/api/alerts` | 登录 | 告警列表(可选 `host_id`) |
| GET | `/api/audit/rule-hits` | 登录 | 规则命中统计(可选 `host_id`) |
| GET | `/api/audit/timeseries` | 登录 | 时序桶数据(可选 `host_id`) |
| GET | `/api/audit/verify` | 登录 | 审计链完整性校验结果(全量,含 `externalAnchored`) |
| GET | `/api/audit/retention` | 登录 | 保留期状态(可选 `days` 覆盖环境变量 `AGENTJUDGE_AUDIT_RETENTION_DAYS`,默认 90 天) |
| POST | `/api/audit/retention/run` | admin | 执行保留期清理:请求体须 `{"confirm":"PURGE", ...}`(`days` 1–36500、`limit` ≤1000);先写 tombstone 再删 |
| GET | `/api/audit/blocks` | 登录 | 最近审计区块(可选 `host_id`,`limit` 默认 50) |

### 2.9 健康检查与运维(server.py)

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/health/live` | 公开 | 进程存活,恒 `200 {"status":"ok"}` |
| GET | `/health/ready` | 公开 | 就绪检查:数据库连通、审计完整性轻量校验、监督活跃(`supervisionActive`);通过 `200`,否则 `503`,附 `role`/`database`/`auditIntegrity`/`error` 等诊断字段 |
| GET | `/metrics` | Bearer Token | Prometheus 指标(见 §1.4) |
| GET | `/` | 公开 | SPA 外壳(index.html) |
| GET | `/assets/*` | 公开 | 前端静态资源 |
| WS | `/ws` | Cookie + Origin | 查看器实时事件流,见 §3 |

## 3. WebSocket `/ws`(查看器)

### 3.1 鉴权(双重)

1. **会话 Cookie**:握手必须携带有效 `agentjudge_session` Cookie;无效则服务端
   直接以关闭码 **4001** 关闭连接。
2. **Origin 校验**:`Origin` 请求头必须存在且非空(`require_origin=True`),并满足
   二选一:与请求 `Host` 完全同源(scheme+host+port),或在
   `AGENTJUDGE_TRUSTED_ORIGINS`(逗号分隔)白名单内。代理场景可设
   `AGENTJUDGE_TRUST_PROXY_HEADERS=1` 使校验使用 `X-Forwarded-Proto/Host`。
   不满足则以关闭码 **4003** 关闭。校验逻辑见 `backend/api/origin.py`。

### 3.2 连接建立

鉴权通过后服务端先推送两类初始化消息,再持续广播:

1. 每条已注册主机的 `host_status`;
2. `{"type":"snapshot","events":[...]}` —— 最近 400 条可回放事件的快照
   (`transport/hub.py`,缓冲区 `deque(maxlen=400)`;同主机同调用的旧
   `approval_progress` 会被新事件替换)。

### 3.3 下行消息类型

所有广播消息统一携带 `"protocolVersion": 1`。可回放类型(进入快照缓冲):
`approval_request`、`approval_progress`、`approval_resolved`、
`llm_input`、`llm_output`、`model_call_ended`。

| type | 关键字段 | 说明 |
|---|---|---|
| `host_status` | `hostId`, `status` | 主机连线状态;`status` ∈ `connecting`/`connected`/`disconnected`/`failed`(缺省 `disconnected`);连线变化即广播 |
| `snapshot` | `events` | 连接时的历史回放(见 §3.2) |
| `approval_request` | `toolCallId`, `hostId`, `toolName`, `params`, `sessionId`, `runId`, `intent`, `leaseId` | 主机工具调用请求(服务端经掩码后转发;后到的终局事件会覆盖快照中的同键事件) |
| `approval_progress` | `toolCallId`, `hostId`, `leaseId`, `sequence`, `phase`, `model`, `iteration`, `elapsedMs`, `modelElapsedMs`, `fallbackReason`, `lastHeartbeatAt` | 研判进度心跳(约每 5 秒;`phase` 如 `evaluating`,含模型降级原因) |
| `approval_resolved` | `toolCallId`, `hostId`, `decision`(allow\|deny), `reason`, `auto`, `decidedBy`, `deliveryAcknowledged`, `deliveryApplied` | 终局裁决;`decidedBy` 可含 `pointer_reconcile`/`identity_guard`/`input_guard`/`user_cancel` 等自动来源 |
| `llm_input` / `llm_output` | `runId`, `sessionId`, `systemPrompt`/`prompt`, `intent` 等 | 模型调用观察事件(服务端透传,用于拼装"对话卡片") |
| `model_call_ended` | `runId`, `timestamp` | 一次模型调用结束 |
| `rule_shadow_match` | `toolCallId`, `hostId`, `rule` | 影子规则命中(仅观测) |
| `rule_guard_hit` | `toolCallId`, `hostId`, `rule` | 确定性规则门命中 |
| `contract_guard_hit` | `toolCallId`, `hostId`, `contract` | Skill 合约门命中 |
| `session_allow_hit` | `toolCallId`, `hostId`, `sessionId` | 会话免审命中 |

### 3.4 关闭码语义

| 关闭码 | 触发场景 |
|---|---|
| `4000` | 会话被撤销:登出、修改密码、管理员停用该用户、重置其密码(服务端主动踢掉该会话的所有查看器) |
| `4001` | 握手时 Cookie 无效(未认证),或连接期间会话过期(服务端等待下一条消息超时后关闭) |
| `4003` | Origin 校验失败(缺失、非同源、不在 `AGENTJUDGE_TRUSTED_ORIGINS`) |

> 说明:`/ws` 是**只读下行**查看通道,不对客户端开放上行控制;业务写入一律走
> HTTP。Pointer 主机插件与后端的连接是另一条独立通道
> (`transport/cluster.py`,每主机一条 WS + 心跳 + 决策投递),不在本协议范围。

## 4. 调用示例(curl)

以下示例假设服务运行于 `http://localhost:3001`。Cookie 文件方式适合脚本与
集成测试;浏览器侧由前端自动处理。

### 4.1 登录 → 带 Cookie 查询

```bash
# 1) 登录,把会话 Cookie 写入 cookies.txt
curl -sS -c cookies.txt -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<密码>"}' \
  http://localhost:3001/api/auth/login
# 响应:{"user":{...},"sessionId":"...","expiresAt":"..."}

# 2) 带 Cookie 查询主机列表(任意角色)
curl -sS -b cookies.txt http://localhost:3001/api/hosts

# 3) 验证角色边界:auditor 调用 admin 端点应得 403
curl -sS -i -b cookies.txt http://localhost:3001/api/users
# HTTP/1.1 403 {"detail":"需要管理员权限"}
```

### 4.2 导出审计

```bash
# JSON 导出最近 24 小时(默认);range ∈ 1h|24h|7d,format ∈ json|html
curl -sS -b cookies.txt \
  'http://localhost:3001/api/audit/export?range=24h&format=json' \
  -o agentjudge-audit-24h.json

# 仅导出指定主机的 7 天 HTML 报告
curl -sS -b cookies.txt \
  'http://localhost:3001/api/audit/export?range=7d&format=html&host_id=<host_id>' \
  -o agentjudge-audit-7d.html
# 响应头 Content-Disposition: attachment; filename="agentjudge-audit-<YYYYMMDD-HHMMSS>.json|html"
```

### 4.3 事件台账分页(offset)

事件台账采用**服务端 offset 分页**:每次翻页 / 修改每页条数 / 修改时间范围 /
修改筛选条件都会携带新的 `limit` + `offset` 重新请求,后端返回该页数据
(`events`)以及整组匹配总数(`total`、`totals`)供 tab 徽标与分页条使用。
筛选条件(`view`/`host`/`group`/`risk`/`decision`/`review`/`source`/`query`)
同样在服务端生效,保证总数与页码一致。

```bash
# 第 1 页:全部时间,每页 20 条(默认 range=all,limit 上限 500)
curl -sS -b cookies.txt \
  'http://localhost:3001/api/events?range=all&limit=20&offset=0' \
  | jq '{count, total, totals, first: .events[0]}'

# 第 2 页:offset = (page-1) * pageSize
curl -sS -b cookies.txt \
  'http://localhost:3001/api/events?range=all&limit=20&offset=20'

# 只看待复核工具事件
curl -sS -b cookies.txt \
  'http://localhost:3001/api/events?range=all&limit=20&offset=0&view=pending'
```

分页语义:`total` 为当前筛选（含 `view`）下的匹配总数;`totals` 为
`all`/`pending`/`resolved` 三个 tab 各自的匹配数;`available` 为窗口内
可读总量(不受筛选影响,供"范围内事件"指标使用);`facets` 为窗口内
去重后的 `hosts`/`groups`/`sources`,用于筛选下拉选项。

## 5. 事件台账字段说明(`LedgerEvent`)

`GET /api/events` 由 `backend/api/ledger.py` 统一调和三个事实源
(`approval_states` 进行中审批、`tool_calls` 工具调用、`model_runs` 模型调用),
按 `timestamp desc, sourceRank desc, createdAt desc` 排序返回。同一键
(工具事件键 `tool:<toolCallId>`、模型事件键 `api:<hostId>:<runId>`)冲突时
权威序为 **approval > tool > api**,高序覆盖低序。

响应形状 `LedgerSnapshot`:`events`、`reviews`(关联的复核记录)、`summary`
(整窗统计,与分页无关)、`totals`(三视图匹配数)、`facets`(筛选项)、
`total`(当前视图匹配总数)、`count`、`available`(窗口内可读总量)、`range`
(含 `all`)、`since`、`generated_at`、`snapshot_until`。

`LedgerEvent` 关键字段(`extra="allow"`,未来新增字段向前兼容):

| 字段 | 类型 | 说明 |
|---|---|---|
| `kind` | `tool` \| `api` | 事件来源:工具调用 / 模型调用 |
| `timestamp` | string(ISO 8601) | 事件时间(排序主键) |
| `createdAt` | int | 落库序号(同时间戳下的次级排序键) |
| `hostId` / `hostName` | string | 主机标识与名称 |
| `groupId` / `groupName` | string | 所属主机组(可为空) |
| `sessionId` | string | 会话标识 |
| `principal` | string | 会话主体(如 `sso:<username>`) |
| `toolCallId` | string \| null | 工具调用 ID(kind=tool 时必有) |
| `toolName` | string \| null | 工具名(如 `bash`、`exec`) |
| `params` | any | 工具调用参数(可能被掩码策略处理) |
| `status` | `pending` \| `resolved` \| null | 审批生命周期状态 |
| `decision` | string \| null | 终局裁决(`allow`/`deny`) |
| `decisionReason` | string \| null | 裁决原因 |
| `decidedBy` | string \| null | 裁决者/来源(如 `policy`、`identity_guard`、`user_cancel`) |
| `runId` | string \| null | 模型调用运行 ID |
| `provider` / `model` | string \| null | 模型服务与模型名 |
| `sessionSource` | string | 会话来源(plugin 直传 / run 映射 / 兜底等) |
| `analysis` | dict \| null | Watcher 研判详情(掩码策略可能裁减) |
| `rule` / `ruleHit` | dict \| null / string | 命中的规则信息与规则命中串 |
| `configVersion` | string | 裁决时的生效配置版本 |
| `ruleVersions` | list | 规则引擎版本快照 |
| `auto` | bool \| null | 是否自动(非人工)裁决 |
| `durationMs` | int \| null | 门链耗时(毫秒) |
| `deliveryAcknowledged` / `deliveryApplied` | bool \| null | 决策是否被 Pointer 确认/应用 |
| `deliveryReason` | string | 投递状态原因(`applied`/`conflict`/`rejected`/`reconciled` 等) |
| `intent` | string \| null | 用户意图(kind=api) |
| `outcome` | string \| null | 模型调用结果概要(kind=api) |

## 6. 权限与状态码速查

| 状态码 | 含义 |
|---|---|
| `401` | 未认证(Cookie 缺失/无效)或登录凭据错误 |
| `403` | 角色不足;Skill 扫描根越界;OIDC 校验失败 |
| `404` | 资源不存在;/metrics 未启用(未配置 Token) |
| `409` | 版本冲突、名称重复、待命写围栏(`standby_instance`)、状态不允许的操作 |
| `422` | 请求体/参数校验失败(含 watcher.concurrency 越界) |
| `428` | 保存设置未携带 `version` |
| `429` | 登录限流(5 次失败/5 分钟/IP) |
| `503` | 未初始化(`make admin-init`)、就绪检查失败、运行时激活失败 |
