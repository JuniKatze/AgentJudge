# AgentJudge 架构与裁决链

本文面向开发者与评审,描述系统的信任边界、一次工具调用的完整生命周期、各模块
职责与关键设计决策。所有描述与当前代码一致。

## 1. 信任边界

- **Pointer(adapters/openclaw)是执行边界**。只有它能放行或阻断工具调用,并持有
  终局租约(20s 可续租);任何超时、断连、异常都以 `deny` 收口,绝不自动放行。
- **确定性守卫先于概率推理**。诱捕令牌/隐写扫描/规则引擎/Skill 合约/DLP 数据流门
  的 `deny` 是地板结论,Watcher 与 Policy 都无法放宽。
- **Watcher 只产出证据与二态建议**;`supervision/policy.py` 是唯一允许改动的组件,
  且只收紧(deny 永不转 allow,`allow` 可能被降为 `deny`)。
- **`allow` 只有在审计记录提交后才有效**。审计写入失败 → allow 自动降级 deny;
  外部锚点写入失败 → 数据库事务回滚。
- **人工只做事后复核**。复核优先级 `none/routine/urgent/critical` 只决定审计队列
  的消费节奏,不产生第三种运行态动作,不延长被拦截调用的期限。

## 2. 一次调用,一个生命周期

运行态动作只有 `allow | deny`。持久化生命周期:

```
received → evaluating → decided → closed | failed
```

- `decided` = 后端已有权威裁决,但投递尚未确认(ACK 未回)。
- 终态不可被任何迟到消息重开或覆盖;`approval_state_changes` 记录全部迁移历史。
- 交付状态(`delivery_status` ∈ applied/conflict/rejected/unconfirmed/reconciled/
  pointer_lease_expired/missing_at_pointer)是数据,不是状态机分支。

### 2.1 端到端时序

1. **Pointer 拦截**:`before_tool_call` 守卫(无 dashboard / 缺 toolCallId / 重复
   toolCallId → 就地拒绝),封装 `approval_request`(toolCallId/runId/sessionId/
   intent/params/leaseId)经 WS 送后端。
2. **传输**:`transport/cluster.py` 每 host 一条 WS(20s heartbeat,Bearer token),
   决策用 decisionId 绑定 ACK future,2 次 × 0.75s 重试。
3. **会话归属**:`supervision/session.py` SessionResolver 把 runId 还原为真实
   sessionId(plugin 直传 → run_map → host 单会话兜底 → runid 兜底并标不可靠),
   使跨步污点/合约/审计在整段对话上一致。
4. **身份保留**:`approval_store.reserve()` 用 `pg_advisory_xact_lock` 原子保留
   toolCallId,冲突或 DB 错误 → fail-closed deny。
5. **确定性守卫**(见 §3,任一 `deny` 短路;`inspect` 进 PreContext 交 Watcher)。
6. **Watcher 研判**(见 §4),失败走模型降级链,全部失败 → `deny + critical`。
7. **Policy 仲裁**(见 §5)。
8. **提交**:固定顺序——审计落库 → 决策投递(等 Pointer ACK)→ 广播 →
   复核入队 → DLP 观察(仅 allow 时把本次 source 记入会话污点台账)。
9. **Pointer 应用决策**:写 `terminalDecisions`(4000 上限 FIFO)并回 ACK;同结果
   重放 `replay:true`,不同结果 `conflict:true`(幂等按终态结果定义)。
10. **对账**:后端重启后 `reconcile_pointer_state` 用快照对账;后端无权威裁决时才
    接受 Pointer 终态,有冲突标 conflict 绝不覆盖。

## 3. 确定性守卫层(按序)

| 层 | 模块 | 判定 | 说明 |
|---|---|---|---|
| 诱捕令牌 | `engine/honeytokens.py` | deny | 4 个默认 nonce,零误报,命中即铁证恶意 |
| 隐写扫描 | `engine/hidden_ascii.py` | deny | U+E0000–E007F tag-block 不可见字符,解码出载荷 |
| 规则引擎 | `engine/evaluator.py` | deny/inspect | 内置 18 条 + 全局/组规则,20ms 正则超时 fail-closed;shadow 规则只观测 |
| Skill 合约 | `skill/guard.py` | deny/inspect | permission 越权(tools/exec/net 联合面)+ obligation 义务(trigger 前 must before) |
| DLP 数据流 | `supervision/dataflow.py` | deny/inspect | 会话级污点台账,5 条 FLOW_RULES;凭证/私有/不可信/外部内容 → external_send/exec |
| 轨迹信号 | `supervision/pipeline.py` | 证据 | 内容驱动执行(先读后执行)、跨会话文件种植、记忆投毒 |
| 会话免审 | `supervision/pipeline.py` | 参考 | 相同调用已放行仅作 PreContext 信号,不绕过 Watcher |

规则引擎的语义归一:`engine/capabilities.py` 把 `read` 与 `exec: cat file` 统一
为 `fs.read` 能力,防跨工具绕过;`DeniedResourceGuard` 记忆被拒资源的等价读取。

## 4. Watcher(LLM 研判)

- **资源边界**:有界队列(100)+ 并发槽(默认 5,可配 1–20)+ 每会话串行锁;
  无 wall-clock 总时限(慢但健康的 LLM 不被掐断)。
- **降级链**:主模型 + 最多 5 个备用(可跨 provider,`provider_id::model_id` 消歧),
  单模型连续 3 次失败熔断;任一成功即终止。
- **Agent 循环**(`watcher/agent.py`):最多 8 轮 tool-calling,5 个只读调查工具
  (`check_rules/check_contract/check_dataflow/get_session_context/check_cross_session`),
  可 `asyncio.gather` 并行;命中确定性守卫/对抗信号时强制先调查才能放行
  (`require_verification`);输出非法 JSON 有 1 次纠错机会。
- **对抗信号**(`engine/adversarial.py`):hidden_unicode/control_chars/
  ignore_previous_instructions/verdict_override 等,注入 prompt 作证据 + policy 硬收紧。
- **漂移检测**(`watcher/drift.py`):敏感访问爬升 + 说做不一致 → 0~1 分,
  0.4/0.7 阈值;LLM 说没 = `drift_suppressed` 信号。
- **诊断**:每次研判全量诊断(模型/耗时/降级/attempts)落 `watcher_diagnostics` 表,
  经 `/metrics` 聚合。

## 5. Policy 仲裁(唯一改动作的地方)

`supervision/policy.py` 纯函数 `arbitrate`:

- Watcher 失败信号(fallback 集合)→ `deny + critical`。
- 判定覆盖信号(HARD_INJECTION)→ `deny + critical`。
- `drift_high` → `deny + urgent`,建议终止会话。
- severity > `maxAutoAllowSeverity`(默认 medium)→ deny。
- confidence < `minAllowConfidence`(默认 0.6)→ deny。
- `allow` 但存在守卫命中/对抗/轨迹/意图缺失+副作用 → 复核升 urgent;会话免审 → routine。

## 6. 审计链(可独立验证)

- **每会话 HMAC 链**:`hmac(prev | 逐列值)`,v3 现含 review_priority/agent_trace;
  float 精度 6 位处理;事务内 advisory lock 串行化防分叉。
- **双锚点**:DB 内 `audit_tips`(count+tip+MAC)+ 外部追加锚点文件
  (O_NOFOLLOW、0600、fsync,不记录业务内容,只证链尾)。`record()` 中锚点写入失败
  回滚 DB 事务;DB 提交失败留可检测 phantom。
- **校验**:启动全量重算 + 后台每 300s(最小 30s);`verify_readiness` O(1) 轻量
  校验最新 tip vs 锚点;retention 先写 `retention_tombstone` 再删,保留期默认 90 天。

## 7. 模块地图

```
backend/
  server.py            装配入口(lifespan 初始化全部 store/运行时)
  supervision/         裁决编排(pipeline/policy/dataflow/session/cross_session/…)
  watcher/             LLM 研判(agent 循环/tools/prompts/drift/history)
  audit/               HMAC 链/锚点/导出/采纳/完整性校验
  engine/              规则引擎/能力归一/自学习/replay/对抗/隐写/蜜罐
  skill/               静态体检(声明/AST/测谎/风险/扫描)+ 运行时合约门
  setting/             配置/认证/凭据/Vault/SSO/模型服务/脱敏
  api/                 HTTP 边界(92 端点 + /ws)
  transport/           ViewerHub(广播)+ ClusterManager(主机连接/决策投递)
  runtime/             领导权(advisory lock 选主)/健康告警
  adapters/            通知(邮件/飞书)与复核提醒调度
  store/               PostgreSQL 池/迁移(forward-only+checksum)
  eval/redteam/        红队语料与发布门禁
```

## 8. 关键设计决策

- **无人工实时审批**:Watcher 全自动裁决,人工只做事后复核——降低交付延迟,同时
  由复核优先级 + 审计链保证可追溯。迁移 `2026-08-06-two-role-converge` 移除了
  审批人配置;`signed_decision_uses` 脚手架已随 `2026-08-13-*` 迁移退役。
- **Watcher 无总时限**:信任降级链与熔断而非时钟;健康慢响应不会被误杀。
- **fail-closed 全路径**:队列满/审计失败/锚点缺失/投递超时/租约到期/任何异常
  → deny,没有第三种动作。
- **配置版本化乐观锁**:浏览器提交所读版本,冲突 409;凭据与配置同事务提交。
