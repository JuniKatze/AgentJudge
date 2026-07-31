# Supervision 编排流程

`supervision.pipeline.ApprovalPipeline` 是实时监督的唯一编排中心。

```mermaid
flowchart TD
  A[Pointer approval_request] --> B[解析主机/组/会话]
  B --> C[冻结配置版本与规则快照]
  C --> D[广播待处理事件]
  D --> E{Honeytoken / Hidden ASCII}
  E -->|命中| X[拒绝]
  E -->|通过| F{确定性规则}
  F -->|deny| X
  F -->|ask| O[待人工审批]
  F -->|通过| G{Skill Contract}
  G -->|deny| X
  G -->|ask| O
  G -->|通过| H{DataFlow}
  H -->|deny| X
  H -->|ask| O
  H -->|通过| I[Watcher 语义研判]
  I --> J[Policy 只收紧仲裁]
  J -->|ask| O
  J -->|deny| X
  J -->|allow| Q{审计提交成功?}
  Q -->|是| Y[允许]
  Q -->|否| X
  O -->|首个有效操作员| Q
  O -->|超时/无人/断连| X
  X --> Z[回传 Pointer + 广播结果]
  Y --> Z
```

## 关键约束

- 入站消息缺少 `protocolVersion` 时按 v1 兼容；未知版本拒绝处理。
- 同一 `toolCallId` 的人工裁决采用 first-writer-wins，后续提交收到冲突事件。
- 影子规则只计数和广播，不影响当前裁决。
- Watcher 建议只进入候选规则；安全管理员决定影子范围与最终作用域。
- 任何自动或人工放行必须先成功写入审计；写入失败改为拒绝。
- 确定性拒绝可直接回传；即使审计暂时失败也不会扩大权限。
- 只有真实放行的 Source 调用会写入 DataFlow 污点台账。

## 统一裁决

`supervision.decision.Decision` 包含：

```text
action, reason, source, severity, confidence, evidence,
adjusted, ask_level, rule_version, config_version
```

审计行同时保存 `host_id`、`group_id`、`session_id`、`config_version`、
`rule_versions`、最终来源和人工操作者。
