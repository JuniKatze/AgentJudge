# AgentJudge 运行时业务流

```mermaid
sequenceDiagram
  participant A as OpenClaw Agent
  participant P as Pointer
  participant T as Backend Transport
  participant S as Supervision
  participant D as PostgreSQL
  participant F as Frontend

  T->>P: 建立 ws://host/pointer
  P->>T: skill_sync(protocolVersion=1)
  T->>S: 扫描并登记 SkillDeployment
  S->>D: 复用/写入 SkillScan
  loop 每 2 秒检查清单，仅在变化时传输
    P->>T: skill_sync / skill_removed
    T->>S: 增量扫描或更新部署状态
    S->>D: 写入新版本或标记 removed
    S-->>F: skill_synced / skill_removed
  end

  A->>P: before_tool_call
  P->>T: approval_request(toolCallId)
  T->>S: handle_message(host, raw)
  S->>F: approval_request
  S->>S: 确定性门 + Watcher + Policy

  alt 自动拒绝
    S->>T: approval_decision deny
    T->>P: deny
    P-->>A: block
  else 需要人工
    S->>F: approval_analysis ask
    F->>S: approval_decision + operator
    S->>D: 追加审计
    alt 审计成功且操作员允许
      S->>T: approval_decision allow
      T->>P: allow
      P-->>A: execute
    else 拒绝、冲突、超时或审计失败
      S->>T: approval_decision deny
      T->>P: deny
      P-->>A: block
    end
  else 自动允许
    S->>D: 先追加审计
    alt 审计成功
      S->>T: approval_decision allow
      T->>P: allow
      P-->>A: execute
    else 审计失败
      S->>T: approval_decision deny
      T->>P: deny
      P-->>A: block
    end
  end
```

## 规则治理流

```mermaid
stateDiagram-v2
  [*] --> candidate: Watcher 静态建议
  candidate --> shadow: 安全管理员选择主机组
  shadow --> active: 审批为 group/global
  candidate --> rejected
  shadow --> rejected
  active --> retired
```

## Skill 体检流

```mermaid
flowchart LR
  P[Pointer 文件同步] --> H[计算 package_hash]
  H --> C{扫描是否已存在}
  C -->|否| S[静态扫描 + 合约生成]
  C -->|是| R[复用 SkillScan]
  S --> R
  R --> D[更新 host + skill 的 SkillDeployment]
  D --> F[报告展示版本风险和主机影响面]
```
