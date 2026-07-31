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
| `transport` | Pointer 和 Viewer 的连接与消息收发 | 安全判断 |
| `store` | PostgreSQL 连接池和事务基础设施 | 业务规则 |

依赖方向：

```text
server → transport / setting / supervision
supervision → engine / watcher / skill / audit / setting
业务 Repository → store
```

（旧 `engine.pipeline`、`rules.store`、`store.store_pg` 迁移入口已删除，见 [README.md](../README.md)。）

## 数据权威

- PostgreSQL 是配置、规则、Skill 扫描/部署和审计的权威来源。
- 主机恰好属于一个组；缺省归入 `default`。
- 有效配置是 `global + group`，不提供常规单机覆盖。
- 有效规则是内置基线加中央库中的全局规则和当前组规则。
- SkillScan 由 `(skill_name, package_hash)` 唯一确定；SkillDeployment 记录主机影响面。

## 前端领域

```text
报告      /reports/skills
监管      /supervision/approvals  /supervision/rules
审计      /audit/sessions
设置      /settings/hosts  /settings/groups  /settings/system
```
