# AgentJudge 再开发文档

本文面向**拿到 AgentJudge 源码做私有化、个性化、功能定制**的企业开发者和 AI 开发
agent。目标：让一个没参与过本项目的人，只凭本仓库和本文，就能读懂系统、安全地改
造、并保持可测试、可升级。涉及技术细节时以当前 `main` 分支代码为准，本文会说明
"去哪个文件看什么"。

## 1. 定位与设计原则

AgentJudge 是面向企业全时助手型 Agent 集群（当前接入 OpenClaw）的实时监督、
规则治理、Skill 体检与审计系统。核心设计原则（见 `DESIGN.md` §2）：

1. **确定性优先**：能由确定性规则判断的行为不依赖 LLM。
2. **地板原则**：确定性安全结论不能被 Watcher 放宽；LLM 只能补充判断或收紧。
3. **Fail-closed**：超时、关键组件异常、必须人工审批但无人处理时默认拒绝。
4. **集中治理、分组生效**：规则/配置集中存储，按全局或主机组生效。
5. **可解释性**：每次裁决记录来源、理由、证据、配置版本、规则版本。
6. **开发期可变性**：数据库结构、内部 API、模块边界不是兼容性承诺；改动必须同步
   更新调用方、清理替代实现并通过测试。
7. **敏感数据最小暴露**：工具参数、模型输入输出、密钥在展示/日志/导出时脱敏。

## 2. 仓库结构与模块职责

```text
AgentJudge/
├── backend/
│   ├── supervision/    # 实时监督编排中心：裁决链、审批状态机、复核队列、试运行
│   ├── engine/         # 确定性规则求值、中央规则库、规则自学习质量（学习/回放/解释）
│   ├── watcher/        # LLM 语义研判、会话记忆、诊断缓冲、备用模型降级
│   ├── skill/          # SkillScan（内容寻址）、合约、风险定级、版本 diff、重定级候选
│   ├── audit/          # 追加式审计、HMAC 完整性、导出
│   ├── setting/        # 全局/主机组配置、主机注册、凭据、签名、脱敏、Vault 适配
│   ├── transport/      # Pointer 连接与 Viewer WebSocket
│   ├── store/          # PG 连接池与版本化迁移
│   ├── adapters/       # 外部通道：邮件/飞书通知
│   ├── systemcheck.py  # 跨域只读自检
│   ├── server.py       # FastAPI 组合入口（所有组件在此接线）
│   └── tests/
├── frontend/           # React 19 + Vite + Tailwind 4 管理端
├── adapters/openclaw/  # OpenClaw 适配插件（拦截/上报/ACK/快照/Skill 同步）
├── example/.env.example
├── DESIGN.md           # 设计事实源（模块、状态机、路线）
└── Makefile
```

依赖方向（禁止反向依赖）：

```text
server → transport / setting / supervision / adapters / systemcheck
supervision → engine / watcher / skill / audit / setting
业务 Repository → store
```

## 3. 本地运行与调试

```bash
make pg-up        # 本地 PG（仅 127.0.0.1:5432）
cp example/.env.example .env
make install
make admin-init   # 交互式创建初始管理员
make build
cd backend && uv run python -m server   # Backend: http://localhost:3001
cd frontend && npm run dev              # 开发热更新: http://localhost:5173（代理到 3001）
```

关键常量：`backend/server.py` `PORT=3001`；自动研判上限
`supervision/pipeline.py` `_DEFAULT_APPROVAL_TIMEOUT_MS=20_000`、
`_WATCHER_PHASE_MAX_SECONDS=15.0`、`_TRANSPORT_RESERVE_SECONDS=1.0`。
v2 不再产生实时人工审批；需要复核的调用进入 `review_items` 事后审计队列。

## 4. 核心数据流

### 4.1 工具调用裁决链（`supervision/pipeline.py`）

Pointer 上报 `approval_request` 后，`_handle_approval_request` 按固定顺序执行各门，
任一门命中即短路（后面的门不再影响结果，但**策略试运行**会展示全部层）：

| 顺序 | 门 | 实现 | 命中效果 |
|---|---|---|---|
| 1 | 诱捕令牌 | `engine/honeytokens.py` | deny（铁证恶意） |
| 2 | 隐写扫描 | `engine/hidden_ascii.py` | deny（不可见 Unicode 注入） |
| 3 | 确定性规则 | `engine/evaluator.py`（内置 + 中央库） | deny / ask→PreContext |
| 4 | Skill 合约 | `skill/guard.py`（permission + obligation） | deny / ask→PreContext |
| 5 | 数据流门 | `supervision/dataflow.py`（会话级污点台账） | deny / ask→PreContext |
| 6 | Watcher Agent | `watcher/agent.py` + `tools.py`（多轮工具调查） | allow / deny |
| 7 | 策略仲裁 | `supervision/policy.py`（只收紧，二态） | allow / deny + review_priority |

最终 `allow` 会经 `_dlp.observe` 把本次读取染入会话污点台账（被拦截的读取不污染），
`deny` 直接送达 Pointer；`review_priority != none` 的调用写入
`supervision/review_store.py`（表 `review_items`），由审计员按 SLA 消费。
v2 消灭了 `ask`：规则/合约/数据流门的 ask 命中全部收集进 `PreContext` 交给
watcher agent 综合研判，不再 `_escalate_to_operator`。

试运行入口：`pipeline.simulate_event()`（DESIGN §15 第 5 项），复用同一套门但零副作用
（不交付、不落库、不广播、不登记，使用合成会话）。

### 4.2 审批状态机与持久化（DESIGN §13）

```text
received → evaluating → pending_operator → decision_sent → pointer_ack → closed
                                                        └─────────────→ failed
```

> v2 说明：正常裁决链已不再产生 `pending_operator`（watcher/Policy 恒输出
> allow/deny）。本状态机与下面的窗口/SLA/双人复核/无人值守机制保留用于兼容
> 旧前端与旧测试路径，Phase 2 将清理；新复核走 `review_items` 审计队列。

- 实现：`supervision/approval_store.py`（表 `approval_states` + `approval_state_changes`）。
- **终态不可重开**；`version` 单调递增，广播与 `/api/events` 投影都携带 version，
  前端按版本丢弃旧消息（`frontend/src/lib/store.ts` 的 `isStale`）。
- **幂等**：裁决携带 `decisionId`；Pointer 按终态结果判重（同一终态重放不重复执行，
  不同终态报 conflict）。
- **对账**：`pipeline.reconcile_pointer_state()` 在 Backend 重启后恢复有效审批、
  幂等重放未确认裁决、关闭孤儿事件（两端互相找不到的 fail-closed）。
- **运营参数**：人工窗口时长（`ops.approvalWindowSeconds`，15–300s）、审批 SLA
  （`ops.approvalSlaSeconds`，到期广播 `approval_escalated` 并再次通知）、窗口续期
  （`extend_operator_window`，累计上限 300s）与免审白名单（`ops.allowlist`，仅对
  确定性门全部放行后的 allow 生效，不豁免规则/合约/DLP）。
- **角色与留痕**：admin/approver/auditor 三角色（`AuthStore` + 服务端会话身份）；
  放行必填理由（WS 与签名入口均校验）；通知尝试写入 `notification_attempts`。
- **运行租约与复核**：pending 注册表落 PG（`pending_asks`，原子 first-writer-wins），
  但 Backend 当前通过 PostgreSQL advisory lock 强制单运行实例；按主机组使用不可变用户 ID
  分配审批人（`agent_groups.config.approverIds`，旧 `approvers` 仅兼容读取）；高危事件双人
  复核（`ops.dualReviewSeverities`，两次复核分别写入 `approval_reviews`，首次放行广播
  `approval_reviewed`）；会话级免审（`ops.sessionAllow`，v2 仅作为 PreContext
  参考信号，不再自动放行）。
- **无人值守判断**：Server 按认证会话维护在线身份，pipeline 对每条 pending 结合角色与
  `_approvers` 判断是否存在合格审批人；审计只读不计入。普通断连使用宽限期，主动退出、
  停用或凭据撤销只立即拒绝因此失去最后审批人的事件。

### 4.3 规则生命周期与质量（`engine/repository.py` + `engine/learning.py`）

```text
事件积累 → Watcher suggested_pattern(static) → 候选 → 影子 → 生效 → 退役
                                      └──────────────→ 拒绝
```

- 入队门槛：`rule_type == "static"` 且 `confidence >= 0.8`
  （`MIN_CANDIDATE_CONFIDENCE`）。
- 候选合并：`same_candidate_key`（工具选择器 + pattern 骨架）→ `support_count++`。
- 过宽/冲突检查：`admission_conflicts`（内置良性语料）、`pattern_conflict_warnings`，
  仅记入 evidence，不阻断入队；晋升时若命中良性语料会 **blocked**。
- 质量信号：`promotion_advice`（置信度/影子命中/误报/语料/历史回放 → 分数与建议）、
  `replay_pattern`（晋升前历史样本回放）、`explain_pattern`
  （`engine/explain.py`，纯函数生成人话解释）。
- **例外审批**：`rule_exceptions`（全局/主机组范围、可限期、可吊销），
  `effective_rules` 对命中例外的规则跳过。
- **版本回滚**：每次激活/回滚写 `rule_versions` 快照，`rollback_rule` 恢复并递增版本。

### 4.4 Skill 管线（`skill/` + `adapters/openclaw/skill-sync.js`）

- Pointer 按元数据签名（文件+size+mtime）轮询（默认 2s），连接时全量同步，
  之后增量发送 `skill_sync` / `skill_removed`。
- Backend 收包：内容未变只刷新部署心跳；变化才重扫（静态扫描 + 可选的
  Watcher LLM 精修）并 `upsert` 新版本（按 `package_hash` 内容寻址）。
- 版本对照：`skill/diff.py`（风险方向、子分、findings、Can/Must/Cannot、声明差异）。
- 风险重定级：`skill/reback.py` 用运行时数据流证据 × 静态契约生成"契约修正候选"，
  必须人工 approve 才生效，永不自动收紧、永不降级。
- 风险定级：`skill/risk.py` 五信号加权 + 硬规则下限表（FLOOR_RULES）。

### 4.5 Watcher Agent（`watcher/`）

- `agent.py`：多轮 tool-calling 推理循环；并行工具、全局超时 fail-close、
  推理轨迹（`watcher_agent_trace`）与失败分类（timeout/llm_error/parse_failure）。
- `tools.py`：四个只读调查工具（`check_rules` / `check_contract` /
  `check_dataflow` / `get_session_context`），依赖缺失时返回显式提示。
- `decision.py`：二态 `Decision` 与 `PreContext`（Phase 0 守卫发现的隐藏上下文）。
- `watcher.py`：LLM 客户端、`_call_agent_llm` 方言适配（OpenAI/Anthropic）、
  `evaluate(precontext/tools)`、备用模型降级链（`watcher_attempts` 记录尝试链）；
  每次 LLM 调用按剩余预算覆盖客户端超时（`with_options`），试运行路径同样注入
  PreContext 与调查工具，判定与生产链路可比。
- `diagnostics.py`：进程内诊断缓冲；`GET /api/watcher/diagnostics` 供系统页展示。
- 会话记忆：`watcher/history.py` 维护每会话最近调用、意图、flagged 信号。

### 4.6 自学习回流

Watcher 输出 `deny` 时可能携带 `suggested_pattern`（由提示词约束为最小 Python
正则）；pipeline（`_handle_approval_request` 末尾）只对 `suggested_rule_type == "static"`
的候选入队（DESIGN §6.2）。置信度 ≥0.75 的 deny 同时会写入会话 flagged 信号，
与规则入队是两条独立路径。Watcher 本身不激活任何规则。

### 4.7 审计链（`audit/store.py`）

- 每次裁决写 `tool_calls`/`sessions`/`model_runs`/`dataflow_edges` 等表，
  HMAC-SHA256 链式签名（`_row_hmac(prev, values)`，v2 元数据覆盖）。
- `verify_integrity()` 按会话重算链并校验 `audit_tips`，前端"审计概览"展示。
- v2 后 `tool_calls` 持久化 `review_priority` 与 `agent_trace`（HMAC v3 覆盖，
  旧 v2 行按旧列校验），审计页可按复核优先级过滤历史裁决。
- 导出：`audit/export.py`（JSON 数据包 / 独立 HTML），默认按 `masking.export` 脱敏。
- 完整性边界：HMAC 能发现保留会话中的改写，不能独立证明整段会话未从数据库删除；生产
  合规需要把定期导出写入外部只追加存储，并保留数据库访问审计。

## 5. API 参考

所有 API 前缀 `/api`，JSON 收发；除登录与签名审批外均需会话 Cookie。主要端点：

| 方法 路径 | 用途 |
|---|---|
| `POST /api/auth/login` `GET /api/auth/me` `PUT /api/auth/password` `PUT /api/auth/profile` `GET /api/auth/avatar` | 认证与管理员账户 |
| `GET /api/stats` `GET /api/events` | 统计、统一事件投影（带 version） |
| `GET /api/approvals` `GET /api/approvals/{host}/{call}/history` `POST /api/approvals/signed-decision` | 审批状态、历史、签名审批 |
| `GET /api/rules` | 规则全集（候选/影子/生效/拒绝/退役 + advice + explanation） |
| `POST /api/rules/candidates/{id}/shadow` `POST /api/rules/pending/{id}/approve` `POST /api/rules/pending/{id}/reject` | 规则生命周期 |
| `POST /api/rules/{id}/false-positive` `POST /api/rules/{id}/retire` | 误报反馈、退役 |
| `GET /api/rules/exceptions` `POST /api/rules/{id}/exceptions` `POST /api/rules/exceptions/{id}/revoke` | 例外审批 |
| `GET /api/rules/{id}/versions` `POST /api/rules/{id}/rollback` | 版本与回滚 |
| `POST /api/trial-run` | 单事件策略试运行（仅管理员） |
| `GET /api/skills` `GET /api/skills/{name}` `GET /api/skills/{name}/versions` `GET /api/skills/scans/{id}/diff/{other}` `GET /api/skills/deployments` `GET /api/skills/revisions` `POST /api/skills/revisions/{skill}/approve\|reject` | Skill 报告、diff、重定级 |
| `GET /api/audit/sessions` `GET /api/audit/sessions/{id}` `GET /api/audit/sessions/{id}/trace` `GET /api/audit/verify` `GET /api/audit/export` `GET /api/audit/rule-hits` `GET /api/audit/blocks` `GET /api/audit/timeseries` | 审计查询与导出 |
| `POST /api/approvals/{tool_call_id}/extend` | 延长人工窗口（审批人/管理员） |
| `GET /api/notifications?tool_call_id=` | 审批通知发送留痕（含重试） |
| `GET/POST /api/users` `PATCH /api/users/{id}` `POST /api/users/{id}/reset-password` | 审批人/用户管理（管理员） |
| `GET /api/auth/sso-status` `GET /api/auth/oidc/authorize` `GET /api/auth/oidc/callback` `POST /api/auth/ldap` | 企业 SSO（OIDC 授权码 / LDAP 绑定） |
| `GET /api/watcher/diagnostics` | Watcher 诊断 |
| `POST /api/system/self-check` | 系统自检 |
| `GET /config` `PUT /config` `POST /config/test` `POST /config/models` | 全局配置 |
| `GET/POST /hosts` `POST /hosts/{id}/connect\|disconnect` `GET/POST /groups` `GET/PUT/DELETE /groups/{id}` `PUT /groups/{id}/config` | 主机与主机组 |
| `GET /api/credentials` `DELETE /api/credentials/{name}` | 凭据元数据/吊销 |

WebSocket：Viewer `/ws`（`hub.broadcast` 推送，`snapshot` 重连恢复）；
Backend→Pointer：兼容 `host:port`（开发期映射为 `ws://.../pointer`）和显式
`wss://.../pointer`；私有 CA/mTLS 由部署环境提供（`transport/cluster.py`）。

## 6. 数据库

全部在 PostgreSQL，启动时各 store 幂等建表，`store/migrations.py` 负责版本化迁移
（`schema_migrations` 记账）。当前业务表：

| 域 | 表 |
|---|---|
| 配置 | `config_global` `setting_changes` `agents` `agent_groups` |
| 规则 | `rule_candidates` `rules_active` `rule_exceptions` `rule_versions` |
| 审批 | `approval_states` `approval_state_changes` `approval_reviews` `decision_deliveries` |
| 审计 | `sessions` `tool_calls` `model_runs` `dataflow_edges` `alerts` `audit_tips` `eval_runs` |
| Skill | `skill_info` `skill_contract` `skill_scans` `skill_deployments` |
| 凭据 | `system_credentials` `credential_changes` |
| 认证 | `admin_user` `admin_sessions` `auth_events` |
| 通知留痕 | `notification_attempts` |
| 在途审批 | `pending_asks`（重启恢复与 first-writer-wins；当前运行租约仍限制为单实例） |
| 事后审计队列 | `review_items`（v2:按 review_priority/SLA 排序的待复核调用） |
| 迁移 | `schema_migrations` |

## 7. 配置体系

### 7.1 环境变量（`.env`，见 `example/.env.example`）

部署引导类：`AGENTJUDGE_DB_DSN`、`AGENTJUDGE_ADMIN_USERNAME/PASSWORD`、
`AGENTJUDGE_CREDENTIAL_MASTER_KEY_FILE`、`AGENTJUDGE_AUDIT_HMAC_KEY_FILE`、
`AGENTJUDGE_AUDIT_HMAC_KEY`（直给值）、`AGENTJUDGE_WATCHER_API_KEY`（一次性迁移）、
`AGENTJUDGE_SIGNING_SECRET`、`AGENTJUDGE_SKILL_SCAN_ROOTS`、
`AGENTJUDGE_VAULT_ADDR/TOKEN/PATH`。

企业 SSO（可选）：`AGENTJUDGE_OIDC_ISSUER/CLIENT_ID/CLIENT_SECRET/REDIRECT_URI/
SCOPES/ADMIN_EMAILS/APPROVER_EMAILS`（OIDC 授权码）与 `AGENTJUDGE_LDAP_URL/
BASE_DN/BIND_TEMPLATE/ADMIN_DNS/APPROVER_DNS`（LDAP 绑定，DN 列表用分号分隔）。

### 7.2 运行配置（PostgreSQL `config_global` JSONB，管理端可改）

| 段 | 关键字段 |
|---|---|
| `watcher` | enabled / baseUrl / apiFormat / model / concurrency / timeout / fallback_models / credential |
| `policy` | maxAutoAllowSeverity / minAllowConfidence / fallbackAction / denyDowngrade 等 |
| `dlp` | enabled / trustedHosts |
| `ops` | noViewerGraceSeconds / approvalWindowSeconds / approvalSlaSeconds / allowlist |
| `ops`（增强） | dualReviewSeverities / sessionAllow |
| `agent_groups.config` | approverIds（该组可处理的不可变用户 ID；approvers 仅兼容旧配置） |
| `notify` | enabled / publicBaseUrl / email / feishu |
| `masking` | enabled / broadcast / logs / export |

密钥类不存明文 JSONB：Watcher Key、SMTP 密码、飞书 Webhook 和 Agent Token 均在加密
凭据库（`system_credentials`，Fernet 信封加密），配置和主机表只留非敏感字段或空值，
查询接口仅返回掩码/是否配置。

### 7.3 凭据与 Vault

- `setting/credentials.py`：命名凭据（`watcher_api_key` 等），主密钥文件默认
  `backend/data/secrets/credentials.master.key`（0600），生产用
  `AGENTJUDGE_CREDENTIAL_MASTER_KEY_FILE` 挂载。
- `setting/vault.py`：按 `AGENTJUDGE_VAULT_*` 从 Vault KV v2 只读解析，未配置回退。
- `watcher.credential` 选择当前使用的 Provider 凭据名。

## 8. 前端开发

### 8.1 页面与路由（`frontend/src/App.tsx`、`components/Layout.tsx`）

| 路由 | 页面 |
|---|---|
| `/login` | 登录（公开） |
| `/approve/:hostId/:toolCallId` | 签名审批（公开，免登录） |
| `/reports/skills` `/reports/skills/:scanId` | Skill 报告 / 详情 |
| `/supervision/approvals` `/supervision/rules` `/supervision/trial` | 自动裁决与复核 / 规则自学习 / 策略试运行 |
| `/audit/sessions` `/audit/sessions/:sessionId` | 会话审计 |
| `/settings/hosts` `/settings/groups` `/settings/selfcheck` | 主机 / 主机组 / 系统自检 |
| `/settings/system/watcher` `/settings/system/notify` `/settings/system/account` | 系统（左侧二级导航）：Watcher 与策略 / 通知与集成 / 管理员账户 |

### 8.2 约定

- `lib/api.ts`：统一 `request()`（JSON、401 跳登录、detail 序列化）。
- `lib/store.ts`：WebSocket 事件 reducer；审批消息按 `version` 丢弃过期事件。
- 设计令牌：Tailwind 4 语义色（`bg-surface-1`、`text-accent`、`text-signal-*`），
  修改品牌色看 `frontend/src/index.css`。
- 新页面三步：建 `pages/Xxx.tsx` → `App.tsx` 加路由 → `Layout.tsx` 加目录项与面包屑。
- 中文文案目前硬编码在页面内（无 i18n 框架）；如需多语言需自建。

## 9. Pointer 插件开发

`adapters/openclaw/` 是 OpenClaw 适配插件（ES Module），入口 `index.js` 注册四块：

| 文件 | 职责 |
|---|---|
| `approval.js` | 拦截工具调用：上报 `approval_request`，等待 `approval_decision` |
| `observers.js` | 观察 LLM 调用，上报 `llm_input` / `llm_output` / `model_call_ended` |
| `dashboard-conn.js` | 暴露 `/pointer` WebSocket；上报 pending/terminal 快照；ACK 幂等 |
| `skill-sync.js` | 全量 + 增量同步 Skill（元数据签名轮询） |
| `lifecycle.js` | 会话生命周期注册 |
| `state.js` | 模块级共享状态（pending、terminalDecisions、快照） |

协议：所有消息带 `protocolVersion: 1`。关键消息类型：`approval_request`、
`approval_analysis`、`approval_resolved`、`approval_window(+ack)`、
`approval_decision(+ack)`、`approval_state_snapshot`、`skill_sync`、`skill_removed`。

改动协议必须同步 Backend 解析与测试（`adapters/openclaw/tests/` + 后端对应测试）。

## 10. 测试

```bash
make test        # 全量：后端 pytest + 前端 tsc + Pointer node --test
make test-fast   # 跳过 22 个 slow 标记测试（开发时用）
```

- 数据库隔离：测试强制使用 `_test` 结尾的库（`tests/conftest.py` 拒绝非测试库），
  每个用例前 TRUNCATE 全部业务表。
- 新增测试请放在 `backend/tests/test_<模块>.py`；慢用例加 `pytest.mark.slow`。
- 后端 `--durations=8` 会输出最慢用例，优化时优先看它。
- 本地仅跑受影响模块：`cd backend && AGENTJUDGE_DB_DSN=... uv run pytest tests/test_rules_store.py`。

## 11. 私有化/定制指南

| 需求 | 改哪里 |
|---|---|
| 品牌（Logo/名称/色调） | `frontend/src/assets/brand-logo.jpg`、`index.css` 令牌、`Layout.tsx` 品牌块 |
| 改默认策略 | 管理端"系统/主机组"即可；代码默认值在 `setting/service.py` `DEFAULT_CONFIG` |
| 加确定性规则 | 直接入库（候选→生效），或扩展 `engine/builtin_rules.json` 内置基线 |
| 加新通知通道（钉钉/企微等） | `adapters/notify.py` 增加 `_send_<通道>`，在
  `send_approval_notification` 注册；pipeline 侧无需改动（`set_notifier` 注入） |
| 对接企业 SSO | 已内置 OIDC 授权码 + LDAP 绑定适配（`setting/sso.py`）；扩展时替换
  角色映射或增加 SAML 渠道即可 | 
| 数据脱敏策略 | `setting/redact.py` 扩展敏感键/模式；`masking` 配置逐通道开关 |
| 审计字段扩展 | 改 `audit/store.py` 的写入/查询并同步 `export.py` 与前端详情 |
| 离线/内网 | 见部署文档 §8；Watcher 指向内网模型网关即可 |
| 多实例 Backend | 当前不支持；`RuntimeLease` 用 PostgreSQL advisory lock 拒绝第二实例。
  审批持久化/对账只承诺单实例重启恢复 |

## 12. 升级与迁移

- 新增结构变更一律写成迁移（`store/migrations.py`，幂等 SQL），不要改历史迁移。
- `schema_migrations` 保证只应用一次；启动自动执行，失败则整个迁移回滚。
- 升级顺序：备份 → 拉新代码 → `make install && make build` → 重启。
- 业务数据迁移在正式发布路径建立前按"开发期可变性"处理：允许重建开发库。

## 13. 快速索引（改需求时从哪入手）

- "某命令没被拦" → `engine/builtin_rules.json` / 规则自学习入队逻辑 `engine/repository.enqueue_candidate`。
- "判定太保守/太激进" → `supervision/policy.py` + `setting/service.py` 默认策略。
- "审批流程卡住" → `supervision/approval_store.py` + `pipeline.reconcile_pointer_state` + 系统自检。
- "Watcher 老超时" → `watcher/watcher.py`（超时/降级）+ 系统页 Watcher 诊断。
- "新页面" → 第 8.2 节三步流程。
- "新通知渠道" → `adapters/notify.py`。
- "审计没记录/查不到" → `audit/store.py` + `pipeline._audit_record` 调用点。
