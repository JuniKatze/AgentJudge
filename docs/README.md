# AgentJudge 文档

AgentJudge 的设计事实源是根目录 [DESIGN.md](../DESIGN.md)；本文目录是面向不同角色的
操作与开发文档。设计冲突时以 DESIGN.md 为准。

## 文档清单

| 文档 | 读者 | 回答什么问题 |
|---|---|---|
| [deployment.md](./deployment.md) | 运维/实施 | 怎么从公开仓库把系统部署到企业服务器、接入 Agent 集群（当前为 OpenClaw） |
| [user-guide.md](./user-guide.md) | 监控人员（零基础） | 每个页面有什么、怎么用、异常怎么理解 |
| [development.md](./development.md) | 甲方开发者/AI agent | 系统怎么实现的、怎么安全地私有化改造 |
| [api-reference.md](./api-reference.md) | 集成开发者 | 每个 API 怎么调、请求/响应长什么样 |
| [runbook.md](./runbook.md) | 运维 | 上线后怎么巡检、处置故障、轮换密钥、备份恢复 |
| [security-checklist.md](./security-checklist.md) | 安全/合规/验收 | 部署与交付前逐项自查 |
| [acceptance.md](./acceptance.md) | 验收/交付 | 审批能力增强的逐项验收步骤与预期结果 |
| [project-history.md](./project-history.md) | 开发者/维护者 | 项目为什么这样设计、经历过哪些重构、当前边界是什么 |
| [watcher-agent-design.md](./watcher-agent-design.md) | 开发者/验收 | Watcher Agent 二态化改造的设计依据、策略语义与迁移说明 |

## 怎么选

- 第一次部署：先读 [deployment.md](./deployment.md)，验收时对照其"验收清单"。
- 日常值班：只看 [user-guide.md](./user-guide.md) 即可。
- 要改代码/集成：读 [development.md](./development.md) 建立全局观，
  具体接口查 [api-reference.md](./api-reference.md)。
- 系统上线后：把 [runbook.md](./runbook.md) 和
  [security-checklist.md](./security-checklist.md) 纳入企业运维制度。
