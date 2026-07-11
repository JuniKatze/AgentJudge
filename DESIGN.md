# AgentJudge 系统架构设计

## 1. 系统定位

面向 OpenClaw Agent 集群的实时监督审计系统。三层组件：

- **pointer/** — 装在每个 Agent 上的 Node.js 插件，拦截工具调用、上报 LLM 遥测、同步 Skill 文件
- **backend/** — Python (FastAPI) 中心监督服务器，运行 7 道安全决策门，持久化审计日志
- **frontend/** — React 单页 Dashboard，7 个页面（集群总览 / 主机列表 / 主机详情 / 实时流量 / 技能体检 / 审计追溯 / 安全策略）

## 2. 运行时架构

```
Agent (OpenClaw + pointer 插件)
  │  WebSocket ws://host:18789/pointer
  ▼
ClusterManager ──▶ ApprovalPipeline (7 道门)
                      │
                      ├─ ❶ Honeytoken Check        (零误报蜜罐)
                      ├─ ❷ Hidden ASCII Scan       (Unicode 隐写)
                      ├─ ❸ Rules Engine            (确定性正则)
                      ├─ ❹ Contract Guard          (运行时契约)
                      ├─ ❺ DataFlow Guard          (跨步外泄)
                      ├─ ❻ LLM Watcher             (AI 研判)
                      └─ ❼ Policy Arbitrate         (策略仲裁，只收紧)
                      │
                      ▼ allow / deny / ask
                      │
                      ▼ AuditStore.record()   (HMAC 防篡改链)
```

### 七道决策门详解

| 顺序 | 门名 | 类型 | 说明 |
|------|------|------|------|
| ❶ | Honeytoken | 确定性 | 预植入诱饵令牌（AWS/Azure 风格、路径蜜罐），一旦命中即为铁证恶意，零误报 |
| ❷ | Hidden ASCII | 确定性 | 扫描参数/意图中的不可见 Unicode Tag Block 注入（隐写攻击），近似零误报 |
| ❸ | Rules Engine | 确定性 | 双源正则引擎（Builtin + Active），毫秒级匹配已知危险模式；命中即 deny，省去下游 LLM 调用 |
| ❹ | Contract Guard | 确定性 | 根据活跃 Skill 的权限契约（can/must/cannot）做运行时校验，违规可 deny 或 ask |
| ❺ | DataFlow Guard | 确定性 | 跨步骤污点追踪：读取敏感来源 + 后续外发到外部出口 = 拦截/转人工，产生数据流边 |
| ❻ | LLM Watcher | AI | 经前 5 道确定性门筛过后仍存疑的调用，交由 LLM 做语义级威胁研判 |
| ❼ | Policy Arbitrate | 规则 | 最终仲裁：可收紧不可放宽（allow → ask），绝不放松（deny 永不降级为 allow） |

Fail-closed 原则贯穿全链路：Watcher 不可用 → 回退策略；Viewer 全部断开 → 宽限期后自动 deny 所有待审批项。

## 3. 存储架构（PostgreSQL 单库）

### 连接池

`agentjudge.store.pg` — 基于 `asyncpg` 的单例连接池（min=2, max=10），通过环境变量 `AGENTJUDGE_DB_DSN` 或分项 `DB_HOST/PORT/NAME/USER/PASS` 配置。

### 数据库表

**配置与注册（`agentjudge/store/store_pg.py`）：**
- `config_global` — 单行全局配置（watcher / policy / dlp / ops），JSONB
- `agent_groups` — Agent 分组定义，含可选的组级 config JSONB
- `agents` — Agent 注册信息（id / name / address / token / enabled / group_id / config）

**审计与追踪（`agentjudge/audit/`）：**
- `tool_calls` — 每次工具调用的裁决记录，含 `session_seq`（会话内序列号）和 `hmac`（会话级防篡改链）
- `sessions` — 会话元数据（host / agent / system_prompt / 起止时间）
- `model_runs` — LLM 调用边界事件（phase=start/end），供时间轴回放
- `dataflow_edges` — 数据流边（source→sink），含 skill 归因、可信度标记
- `alerts` — 非阻塞安全告警（如中间接注入检测）
- `audit_tips` — 每个会话的 HMAC 链尾锚点（防截断篡改）
- `eval_runs` — 离线回归评估快照

**规则治理（`agentjudge/rules/store.py`）：**
- `rules_active` — 已批准的自学习规则（unique on pattern）
- `rule_candidates` — 待审核的规则候选（准入门+去重）

**技能体检（`agentjudge/skill/store.py`）：**
- `skill_info` — 技能基本信息（name UNIQUE / hash / risk / status）
- `skill_contract` — 契约版本历史（can / must / cannot / trifecta / findings / detail，均 JSONB）

## 4. 配置与状态管理

### 配置分层（3 层合并）

```
全局默认 (config_global)
  └─ Agent 组 (agent_groups.config)
       └─ Agent 个体覆盖 (agents.config)
```

合并逻辑在 `store_pg.resolve_effective(global_cfg, group_cfg, host_override)`：每个 section（watcher / policy / dlp）逐层覆盖，个体 > 分组 > 全局。

### 配置 section

| Section | 关键字段 |
|---------|---------|
| watcher | enabled, baseUrl, apiKey, apiFormat, model, concurrency, timeout |
| policy | maxAutoAllowSeverity, minAllowConfidence, fallbackAction, denyDowngrade, askHighSeverity, askHighConfidence |
| dlp | enabled, trustedHosts |
| ops | noViewerGraceSeconds |

API Key 支持 `{{ENV_VAR}}` 模板引用，运行时从环境变量解析，持久化时自动剥离保护。

### 运行时状态（全内存，单实例绑定）

| 状态 | 持有者 | 生命周期 |
|------|--------|---------|
| 会话工具调用历史 | SessionHistory | 会话持续期间 |
| 污点账本（DLP 跨步追踪） | DataFlowGuard | 会话持续期间 |
| runId→sessionId 映射 | SessionResolver | 会话持续期间 |
| 系统提示词缓存 | ApprovalPipeline | 最近 2000 条 |
| Viewer WebSocket 集合 | ViewerHub | Viewer 连接期间 |
| Agent WebSocket 连接 | ClusterManager | Agent 连接期间 |
| 待审批事件队列 | ApprovalPipeline._pending_asks | 审批流程期间 |

## 5. 审批分级（Ask Triage）

Policy.arbitrate 将 `ask` 状态分为两级：

- **ask_high**：严重度 ≥ `askHighSeverity`（默认 high）且置信度 ≥ `askHighConfidence`（默认 0.8）→ 实时告警，必须立刻处理
- **ask_low**：其余所有 `ask` → 聚合队列，可批量审查

裁决源矩阵：

| 来源 | 决策 | ask_level |
|------|------|-----------|
| Watcher LLM 研判 | deny/ask/allow | 按严重度+置信度 |
| Policy 收紧 (allow→ask) | ask | 按严重度+置信度 |
| Policy 降级 (deny→ask) | ask | 固定 low |
| DLP dataflow ask | ask | high（critical/high 严重度）/ low（其他） |
| Contract guard ask | ask | 固定 low |

## 6. HMAC 防篡改链

每会话独立链（非全局顺序），设计要点：

- `tool_calls.session_seq` — 会话内自增序列号（1, 2, 3, ...）
- `tool_calls.hmac` — HMAC-SHA256(prev_hmac | row_values)，prev_hmac 来自同一会话的上一条记录
- `audit_tips` — 每会话的尾锚点（{count, tip, mac}），mac = HMAC(count|tip)，防截断篡改
- key 路由：环境变量 `AGENTJUDGE_AUDIT_HMAC_KEY` → `data/audit.hmac.key`（持久化随机 32 字节）
- `verify_integrity()` 方法：逐会话重建链并校验尾锚点，发现断裂即报告

## 7. Skill 静态分析流水线

```
Skill 文件 (LOADED_SKILL.md + 附属文件)
       │
       ▼
  ① model          加载并解析 skill 结构（LoadedSkill 数据类）
       │
       ▼
  ② scanner        IOC 扫描：提示词注入(PI)、危险代码(DC)、混淆/编码(OB)，正则匹配，毫秒级
       │
       ▼
  ③ capability     单文件 AST 污点分析：声明-实现差距检测（声明了 has_side_effects 却执行了 rm/subprocess？）
       │
       ▼
  ④ declaration    声明提取：can/must/cannot 三要素 + trifecta（reads_private / writes_files / external_comms）
       │
       ▼
  ⑤ dicv           DICV 风险栅格（Declaration-Implementation Cross Validation）：交叉验证声明与实现
       │
       ▼
  ⑥ risk            加权综合定级（low/medium/high/critical）：硬规则下限 + 加权分数，含 risk_subscores
       │
       ▼
  ⑦ contract        SkillContract 整合：含 LLM 精修（Watcher 已配 DeepSeek 时注入，否则退回纯正则地板）
```

### 运行时契约检查（Contract Guard）

pipeline 中根据活跃 skill 列表动态解析 SkillContract，执行两类检查：

- **permission check**：工具的 can/cannot 权限匹配
- **obligation check**：跨调用的 must 义务追踪（需结合 SessionHistory 近期调用轨迹）

### 组合泄密预警（Coexist）

运行时会话级检测：若活跃 skill 集合中存在「A 读私有数据 + B 能外发」的危险配对，广播一次性 `coexist_warning`（非逐调用拦截——真外泄那刻由 DLP 数据流门拦截）。

## 8. 闭环反哺（Reback）

纯函数管线（不碰 DB / 不调 LLM）：

```
运行时观测 (dataflow_edges) × 静态契约 (trifecta)
       │
       ▼
  classify_evidence     三档: critical / high / mark
       │
       ▼
  compute_revisions     对每个被数据流边归因的 skill
                        产出 {skill, observed_edges, candidate|None}
                        candidate = risk 升级提案（修正契约定级）
```

- 高危规则（creds_to_external 等）命中 → critical
- 多次高置信非高危边 → high
- 单条低置信边 → mark（仅标记，不升级）

## 9. 规则治理（三层）

| 层级 | 存储表 | 说明 |
|------|--------|------|
| builtin | `agentjudge/engine/builtin_rules.json` | 开发者维护的基线规则，随代码发布 |
| active | `rules_active`（PG） | 已批准的自学习规则，含准入门（admission_conflicts: 禁止匹配常见安全命令） |
| pending | `rule_candidates`（PG） | Watcher 建议的候选规则，待管理员审核 |

自学习准入条件：`static` 类型 + 有效正则 + confidence ≥ 0.8 + 去重（不在 active / pending 中）。

## 10. WebSocket 协议

### Agent ↔ 后端（pointer WebSocket）

| 消息类型 | 流向 | 频率 |
|---------|------|------|
| `skill_sync` | Agent → 后端 | Agent 连接时 1 次 |
| `approval_request` | Agent → 后端 → Viewer | 每次工具调用 |
| `approval_analysis` | 后端 → Viewer | 每次 LLM 研判完成 |
| `approval_resolved` | 后端 → Viewer | 每次裁决完成 |
| `approval_decision` | Viewer → 后端 → Agent | 运维手动审批 |
| `llm_input` / `llm_output` / `model_call_ended` | Agent → 后端 → Viewer | 每次 LLM 调用 |
| `host_status` | 后端 → Viewer | 连接状态变化时 |
| `snapshot` | 后端 → Viewer | Viewer 重连时 |
| `skill_violation` | 后端 → Viewer | 契约/蜜罐命中时 |
| `dataflow_edge` | 后端 → Viewer | 数据流门命中时 |
| `coexist_warning` | 后端 → Viewer | 组合泄密危险配对检测到 |

### Viewer WebSocket（Dashboard `/ws`）

- 认证：`AGENTJUDGE_DASHBOARD_TOKEN` 环境变量或 `token` 查询参数
- 重连时自动推送 `snapshot`（最近 400 条可回放事件）+ 全量 `host_status`
- 无 Viewer 时：等待 `noViewerGraceSeconds`（默认 20s）后自动 deny 所有待审批项（fail-closed）

## 11. 前端 Dashboard（7 页面）

| 页面 | 路由 | 功能 |
|------|------|------|
| 集群总览 | `/` | 汇总 KPI（拦截率/会话数/严重度分布）+ 在线主机状态 |
| 主机列表 | `/hosts` | Agent 注册/启停/分组管理 + 连接状态 |
| 主机详情 | `/hosts/:id` | 单主机配置覆盖 + 规则禁用/追加 |
| 实时流量 | `/traffic` | 实时工具调用卡片流 + 审批按钮 + 数据流边时间轴 |
| 技能体检 | `/skills` | Skill 扫描入口 + 契约/风险/findings 浏览 |
| 审计追溯 | `/audit` | 会话列表 + 时间轴回放 + HMAC 完整性验证 + 统计图表 |
| 安全策略 | `/rules` | 规则三层管理（builtin 查看 / active 管理 / pending 审批） + Policy 阈值配置 |

## 12. 设计原则

1. **Fail-closed**：任何异常（超时、断连、LLM 不可用）→ 拒绝或转人工，安全底线不妥协
2. **地板原则**：确定性规则结果不能被 LLM 覆盖，LLM 只能收紧不能放松
3. **HMAC 防篡改**：审计日志的完整性校验按会话独立链维护，支持运行时验证
4. **Pointer 协议稳定**：Agent 侧 pointer 插件协议保持向后兼容
5. **PostgreSQL 单后端**：所有持久化均由 asyncpg 连接池承载，配置/规则/审计/skill 统一入库
