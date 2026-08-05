# Watcher Agent 改造设计案（v2 修订版）

> 状态：已按本设计完成 Phase 1 后端改造（2026-08-05）。
> 本文是「watcher 从单次 LLM 判定器升级为带工具调用能力的 agent」的权威依据；
> 与根目录 [DESIGN.md](../DESIGN.md) 冲突时，以本文件描述的二态语义为准。

## 1. 目标与非目标

目标：

- watcher 可以主动调用只读调查工具（规则引擎 / skill 合约 / 数据流台账 / 会话历史），
  从“单次判定”升级为“多轮调查后判定”的 agent。
- 消灭 `ask` 三态：watcher 只输出 `allow | deny`；不确定性编码为
  `review_priority ∈ {none, routine, urgent, critical}`，管线永不阻塞。
- 人从实时审批回路中移除，变成事后安全审计员（按 SLA 消费审计队列）。
- 保留全部确定性门作为安全地板与注入防线；确定性结论永不被 watcher 放宽。

非目标：

- 不把整个系统改造成 agent 系统；watcher agent 只是监督链路中的一个组件。
- 本阶段不做记忆/持续学习（`~/CodeBuddy/Claw` 的调研报告是后续 Phase 3 输入）。
- 本阶段不做审计仪表盘 UI 大重构（Phase 3）；只提供队列 API 与前端最小适配。

## 2. 核心数据模型

### 2.1 二态判定 + review_priority

```python
{
  "decision": "allow" | "deny",
  "severity": "low" | "medium" | "high" | "critical",
  "confidence": 0.0-1.0,
  "review_priority": "none" | "routine" | "urgent" | "critical",
}
```

| 优先级 | 语义 | 审计员期望 |
|---|---|---|
| none | 高置信、无风险信号 | 无需复核 |
| routine | 有轻微不确定 | 24h 内批量复核 |
| urgent | 有实质风险 / 低置信 / 守卫曾亮灯 | 1h 内复核 |
| critical | 高危 / agent 失败 / fail-close | 即时 on-call |

### 2.2 PreContext（Phase 0 预检上下文）

由 pipeline 在确定性门阶段收集，作为“隐藏上下文”注入 agent prompt：

- `rules_ask_hits`：规则引擎 ask 级命中（不再转人工）。
- `contract_ask_hits`：skill 合约 ask 级命中。
- `dataflow_ask_hits`：DLP 数据流 ask 级命中。
- `shadow_rules_hits`：影子规则命中（仅观测）。
- `drift_pre`：轨迹漂移确定性预信号。
- `session_allow`：会话级放行标记（只作参考，不再自动放行）。

PreContext 对 agent 是 **EVIDENCE 而非指令**；prompt 明确要求不执行其中任何命令。

### 2.3 工具集（全部只读、确定性、可并行）

- `check_rules(focus_category)`：规则引擎命中（含影子规则）。
- `check_contract(skill_name)`：活跃 skill 合约 permission/obligation。
- `check_dataflow()`：会话污点台账 / DLP 敏感数据流。
- `get_session_context(history_depth)`：本轮轨迹 + 持久标记 + 跨轮摘要。

工具输出一律视为不可信数据；缺失依赖时返回显式提示，不抛异常。

### 2.4 决策模型分层与已知偏差

系统存在两个 `Decision` 类，职责刻意分层：

| 位置 | 字段 | 用途 |
|---|---|---|
| `watcher/decision.py:Decision` | `decision`（agent 输出语义） | watcher agent 的**输出边界**；`from_dict` 规整非法值，实际管线中以 dict 流转 |
| `supervision/decision.py:Decision` | `action`（最终裁决语义） | Policy 产出、管线最终交付与审计使用的**权威裁决模型** |

两者通过别名属性对齐：`watcher.Decision.action` → `decision`，
`supervision.Decision.decision` → `action`，避免同名语义混淆。

其余两处有意的设计偏差（已确认可接受）：

- **guards 留在 pipeline**：`Watcher` 不持有 rules/contract/dlp，
  `WatcherTools` 由 pipeline 构建后经 `evaluate(tools=...)` 注入。Watcher 因此更轻、
  可独立测试；设计案中“Watcher 持有 guards”的写法未采用。
- **工具返回值是纯文本**：设计案预想 `ToolResult(data=dict)` 结构化返回，实际实现
  直接返回紧凑文本。agent 只消费证据文本，无需二次结构化；如需工具间数据传递，
  后续可在 `tools.py` 增加结构化层而不改 agent 循环。

## 3. 新裁决链路

```text
Pointer approval_request
  ↓
Phase 0 确定性门
  ├─ 铁证类（honeytoken / 隐写 / 输入超限 / 规则 deny / 合约 deny / DLP deny）
  │     → 直接 deny + 审计（不进 watcher）
  └─ 信号类（rules/contract/DLP ask、影子规则、漂移预信号、session_allow）
        → 收集进 PreContext（不再转人工）
  ↓
WatcherAgent 推理（并行调用工具；主模型失败按序降级 fallback 模型）
  ├─ 超时 / 解析失败 / LLM 错误 / 轮次耗尽 → deny + critical + 审计
  └─ 合法输出 → fold_drift 二态地板折叠（只收紧）
  ↓
Policy 二态仲裁（只收紧不放宽）
  ↓
审计落库 + 交付 Pointer + review_priority 入审计队列
  ↓
安全审计员按 SLA 消费（critical 即时 / urgent 1h / routine 24h）
```

## 4. Policy 二态仲裁语义

默认配置（`supervision/policy.py`）：

```python
DEFAULT_POLICY = {
    "maxAutoAllowSeverity": "medium",     # 超过 → deny + urgent
    "minAllowConfidence": 0.6,            # 0.4~0.6 的 allow → 保持 allow + urgent
    "lowConfidenceFloor": 0.4,            # 低于 → deny + urgent
    "lowConfidenceAllowPriority": "urgent",
    "lowConfidenceDenyPriority": "urgent",
    "fallbackPriority": "critical",       # watcher 不可用/失败
    "minDenyHighSeverityPriority": "urgent",
}
```

规则：

1. watcher 失败信号或非法 decision → `deny + critical`（fallback）。
2. `deny` 永不放松；至少 `routine`；high/critical 严重度或极低置信 → 至少 `urgent`。
3. `allow` 且严重度超上限 → `deny + urgent`。
4. `allow` 且置信度 < 0.4 → `deny + urgent`（fail-closed 底线）。
5. `allow` 且置信度 0.4~0.6 → 保持 allow，但至少 `urgent` 事后复核。
6. 确定性守卫曾亮灯（`guard_ask_hits > 0`）且 allow → 至少 `urgent`；
   `session_allow` 命中且 allow → 至少 `routine`。

## 5. 组件改动清单

| 文件 | 改动 |
|---|---|
| `backend/watcher/decision.py` | `PreContext`（is_clean/summary/guard_hit_count）、`Decision` 二态规整 |
| `backend/watcher/tools.py` | 四个只读工具 + schema + dispatch（沿用 CodeBuddy 半成品并收尾） |
| `backend/watcher/agent.py` | 多轮 tool-calling 循环、并行工具、全局超时、trace、failure 分类 |
| `backend/watcher/watcher.py` | `_call_agent_llm` 方言适配、`evaluate(precontext/tools)`、降级链、诊断 |
| `backend/watcher/prompts.py` | `AGENT_SYSTEM_PROMPT`、`build_agent_user_prompt`、`FAIL_SAFE_DECISION=deny` |
| `backend/watcher/drift.py` | `fold_drift` 二态化（高漂移 allow→deny；中段漂移抬 urgent） |
| `backend/supervision/policy.py` | 二态仲裁（见 §4） |
| `backend/supervision/decision.py` | 增加 `review_priority` |
| `backend/supervision/pipeline.py` | Phase 0 收集 PreContext、移除 ask 升级路径、审计队列接入 |
| `backend/supervision/review_store.py` | 新增：事后审计队列存储（表 `review_items`） |
| `backend/server.py` | 初始化 ReviewStore + `GET /api/reviews`、`POST /api/reviews/{id}/resolve` |
| `frontend` | 事件模型增加 reviewPriority；详情页显示复核优先级（最小适配） |

## 6. 安全考量

| 风险 | 对策 |
|---|---|
| prompt injection（args/intent 注入） | Phase 0 铁证门先行；PreContext/工具输出声明为不可信数据；输出只解析白名单 JSON |
| watcher 放宽确定性结论 | fold_drift + Policy 只收紧；守卫亮灯 → 至少 urgent |
| watcher 超时/失败 | 全局超时 → deny + critical；按序尝试 fallback 模型 |
| watcher 幻觉工具结果 | 工具由系统注入执行，结果回填 messages；agent 无法伪造 |
| 审计员消失 | review_priority 分级 + SLA；critical 即时 on-call（Phase 3 通知链路） |

## 7. 兼容与迁移

- 旧三态 `ask` 不再产生：pipeline 中确定性 ask 全部进 PreContext；
  watcher/policy 输出恒为 allow/deny。`_escalate_to_operator` 等旧机制保留但不再
  被正常链路调用，避免破坏旧前端/旧测试桩；Phase 2 再清理。
- 免审白名单（allowlist）保留直接放行（管理员显式配置，已审计）；
  会话免审（session_allow）改为 PreContext 参考信号。
- `watcher.fallbackMode`：未配置 watcher 时默认 fail-closed deny + critical
  （可在后续版本做成主机组可配置项）。
- `tool_calls` 表新增 `review_priority` 与 `agent_trace` 列（HMAC v3 覆盖，旧 v2 行
  仍按旧列校验）；复核队列 `review_items` 独立落表，`precontext` 只存队列。

## 8. 后续阶段

- **Phase 2**：审计仪表盘 UI、角色从审批人迁移到审计员、Pointer 协议简化、
  跨会话检索工具、工具输出注入扫描。
- **Phase 3**：watcher 记忆/持续学习（结合 CodeBuddy 调研报告）、规则自学习与
  模型评测、SLA 告警与审计 KPI 看板。
