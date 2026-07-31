# AgentJudge 架构总览

本文是 [DESIGN.md](../DESIGN.md) 的实现索引；设计冲突时以 DESIGN 为准。

```mermaid
flowchart LR
  A[OpenClaw Agent] --- P[Pointer]
  P <-->|WebSocket /pointer<br/>protocolVersion: 1| T[transport]
  T --> S[supervision]
  S --> E[engine]
  S --> W[watcher]
  S --> K[skill]
  S --> U[audit]
  S --> G[setting]
  E --> DB[(PostgreSQL)]
  K --> DB
  U --> DB
  G --> DB
  F[Frontend] <-->|HTTP API + WebSocket /ws| T
```

## 模块边界

| 模块 | 权威职责 | 不应承担 |
|---|---|---|
| `supervision` | 单次调用编排、待审批、仲裁、Fail-closed | 规则实现、LLM 客户端、SQL、连接管理 |
| `engine` | 确定性求值、规则准入、中央规则库 | 会话编排、人工审批 |
| `watcher` | 语义风险研判和受限会话记忆 | 最终裁决、直接激活规则 |
| `skill` | 内容寻址扫描、合约、部署关系 | 主机连接、最终仲裁 |
| `audit` | 追加式事实记录、HMAC 完整性、查询 | 实时裁决 |
| `setting` | 全局/主机组配置、主机注册、版本记录 | 单机策略个性化 |
| `setting/sign` | 一次性签名审批令牌（HMAC 绑定单事件+有效期） | 业务裁决 |
| `setting/vault` | 外部密钥解析（Vault KV v2 只读适配） | 明文落库 |
| `setting/redact` | 四通道统一脱敏（广播/日志/导出） | 篡改审计事实 |
| `transport` | Pointer 和 Viewer 的连接与消息收发 | 安全判断 |
| `store` | PostgreSQL 连接池、事务基础设施、版本化迁移 | 业务规则 |
| `watcher/diagnostics` | 进程内调用诊断缓冲与发送字段脱敏 | 裁决逻辑 |
| `audit/export` | 审计 JSON/HTML 导出（复用核心事实） | 领域模型扩展 |
| `adapters` | 邮件/飞书通知等外部通道适配 | 业务模型 |
| `systemcheck`（根模块） | 跨域只读自检（PG/时间/Watcher/Pointer/协议/积压/审计） | 修改状态 |

依赖方向：

```text
server → transport / setting / supervision
supervision → engine / watcher / skill / audit / setting
业务 Repository → store
server → adapters / systemcheck（注入式使用，不反向依赖）
```

（旧 `engine.pipeline`、`rules.store`、`store.store_pg` 迁移入口已删除，见 [README.md](../README.md)。）

## 数据权威

- PostgreSQL 是配置、规则、Skill 扫描/部署和审计的权威来源。
- 主机恰好属于一个组；缺省归入 `default`。
- 有效配置是 `global + group`，不提供常规单机覆盖。
- 有效规则是内置基线加中央库中的全局规则和当前组规则。
- SkillScan 由 `(skill_name, package_hash)` 唯一确定；SkillDeployment 记录主机影响面。

## 功能 → 模块 → 页面 映射

| 功能 | 模块 | 页面/入口 |
|---|---|---|
| 实时监督编排、Fail-closed、审批持久化 | `supervision` | 监管 → 实时事务审批 |
| 确定性规则、规则治理、自学习质量（模式解释/晋升建议/误报） | `engine` | 监管 → 规则自学习 |
| 单事件策略试运行（完整裁决链 dry-run） | `supervision/pipeline.simulate_event` | 监管 → 策略试运行 |
| Skill 静态体检、版本对照、风险定级 | `skill` | 报告 → Skill 报告 |
| 会话审计、完整性校验、证据导出 | `audit` + `audit/export` | 审计 → 会话审计（导出按钮） |
| Watcher 研判、诊断、备用模型降级 | `watcher` + `watcher/diagnostics` | 设置 → 系统（Watcher 诊断） |
| 全局/主机组配置、通知与集成 | `setting` + `adapters` | 设置 → 系统（通知与集成） |
| 凭据管理、Vault 解析 | `setting/credentials` + `setting/vault` | API（`/api/credentials`） |
| 系统自检 | `systemcheck` | 设置 → 系统自检 |
| 一次性签名审批（免登录） | `setting/sign` + `supervision` | 公开路由 `/approve/:host/:call` |
| 数据迁移与遗留结构清理 | `store/migrations` | 启动时自动执行 |

## 前端领域

```text
报告      /reports/skills
监管      /supervision/approvals  /supervision/rules  /supervision/trial
审计      /audit/sessions
设置      /settings/hosts  /settings/groups  /settings/system  /settings/selfcheck
公开      /approve/:host/:call（签名审批，不登录）
```

页面规划原则：功能按"监管 / 报告 / 审计 / 设置"四个一级域挂载，不因单个
功能扩张目录；只有跨域或需公开访问的入口（签名审批）才放到受保护路由之外。

```text
报告      /reports/skills
监管      /supervision/approvals  /supervision/rules
审计      /audit/sessions
设置      /settings/hosts  /settings/groups  /settings/system
```
