# AgentJudge 文档

本目录是 AgentJudge 的设计实现索引文档；设计冲突时以根目录 [DESIGN.md](../DESIGN.md) 为准。

## 文档列表

| 文档 | 内容 |
|---|---|
| [architecture-overview.md](./architecture-overview.md) | 系统架构总览：模块边界、依赖方向、数据权威、前端领域 |
| [pipeline-detail.md](./pipeline-detail.md) | Supervision 实时监督编排流程与统一裁决结构 |
| [runtime-business-flow.md](./runtime-business-flow.md) | 运行时业务时序流、规则治理流与 Skill 体检流 |
| [render.py](./render.py) | 工具脚本：将文档内 Mermaid 代码块渲染为 PNG |

## 渲染文档图表

文档中的 Mermaid 图可渲染为 PNG：

```bash
npm run docs:render
```

输出位于 `docs/rendered/`（已加入 `.gitignore`，不会提交入库）。
