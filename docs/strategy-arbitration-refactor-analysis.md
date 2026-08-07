# 策略仲裁重构分析报告

> 日期：2026-08-07
> 范围：`supervision/policy.py` 及其上下游（watcher 判定边界、pipeline 仲裁落地、策略配置链路、试运行）
> 目的：为“策略仲裁部分重构”划定边界，明确现状、问题、建议范围与验收标准。

## 1. 结论摘要

“策略仲裁”在代码里不是一个孤立模块，而是一条横跨三层代码的语义链：

1. **判定产出**：`watcher/` 产出二态判定 dict（含 severity / confidence / signals / review_priority / drift）。
2. **仲裁决策**：`supervision/policy.py` 的 `Policy.arbitrate()` 按操作员阈值“只收紧不放宽”。
3. **仲裁落地**：`supervision/pipeline.py` 在 arbitrate 之后做防御性 fail-closed、审计、投递、复核入队、DLP 记账。

另外还有两个“影子仲裁点”：`watcher/drift.py` 的 `fold_drift()`（漂移地板折叠，同样实现“只收紧”）和 `pipeline.py` 里大量手写 deny 早退分支（identity / input-size / honeytoken / hidden-ascii / rules / contract / DLP / allowlist）。

当前最大的问题不是“逻辑错”，而是**仲裁语义散落、边界类型隐式、配置验证多份实现、生产链路与试运行链路各写一套**。重构的推荐范围是：**统一裁决模型与枚举、把 arbitrate 变成纯函数 + 类型化配置、策略配置单一 schema、抽离仲裁落地动作、让试运行复用同一条裁决链**；不建议这次动 Pointer 协议、审计表结构或 Watcher Agent 内部。

## 2. 现状梳理

### 2.1 模块地图

| 模块 | 职责 | 关键内容 |
|---|---|---|
| `supervision/policy.py`（201 行） | 最终仲裁层 | `Policy.arbitrate()`、`DEFAULT_POLICY`、`FALLBACK_SIGNALS`、阈值收紧 |
| `supervision/decision.py`（41 行） | 统一裁决模型 | `Decision`（action / source / review_priority / adjusted…） |
| `watcher/decision.py`（约 200 行） | Watcher 判定边界 | `Decision`（decision / signals / drift…）、`PreContext`、枚举与规整函数 |
| `watcher/drift.py` | 漂移地板折叠 | `fold_drift()`：drift≥0.7 抬 deny；LLM 漂移 allow 抬 urgent |
| `supervision/pipeline.py`（2137 行） | 单次调用编排 | `_handle_approval_request`、`simulate_event`、仲裁落地、大量 deny 早退 |
| `setting/service.py` | 策略配置持久化 | `DEFAULT_CONFIG["policy"]`、`set_policy()`、`resolve_effective()` 组级覆盖 |
| `supervision/review_store.py` | 复核队列 | 消费 `review_priority`，自带 `SLA_SECONDS` |
| `server.py` | 组装与热更新 | `policy.configure(config_store.policy())`（:270、:1282） |
| `eval/runtime_corpus.py` | 评测运行时 | 直接 `Policy()` 默认构造（:85），Policy 签名变化的兼容检查点 |
| 前端 | 策略配置 UI | `WatcherSettings.tsx`、`GroupSettings.tsx`、`types.ts` |

### 2.2 数据流

```text
Pointer approval_request
        │
        ▼
确定性门（honeytoken / hidden-ascii / rules / contract / DLP）
        │  deny → 早退；ask → 收集进 PreContext
        ▼
Watcher Agent → dict（decision/severity/confidence/signals/drift/...）
        │  fold_drift 先收紧一次（漂移地板）
        ▼
Policy.arbitrate(verdict_dict, eff["policy"])   ← 本次“策略仲裁”核心
        │  只收紧：allow 可转 deny；deny 永不放松
        ▼
防御性 fail-closed（非法 action）→ 审计 → 投递 Pointer
        ▼
review_priority != none → review_items 复核队列
allow → DLP 会话污点记账
```

### 2.3 “策略仲裁”边界定义

设计文档（`DESIGN.md` §5）把第 7 步定义为 `Policy 最终仲裁`，效果为 `allow / deny + review_priority`。实际操作上，**仲裁的输入是 Watcher 的 dict，输出是 `supervision.Decision`，落地动作仍留在 pipeline**，因此重构范围必须同时覆盖“输入边界”“决策本体”“落地动作”三块，否则只改 `policy.py` 无法解决结构性问题。

## 3. 主要问题（重构动机）

### 3.1 裁决模型与枚举三处重复

- `watcher/decision.py:20-21` 有 `_PRIORITY_RANK` / `_SEVERITY_RANK`，另有 `normalize_priority` / `normalize_severity` / `max_priority`。
- `supervision/policy.py:13-16` 又有一套 `SEVERITY_RANK` / `PRIORITY_RANK`，另有 `_sev_rank` / `_prio_rank` / `_max_priority`。
- `watcher/drift.py:11` 直接 `from .decision import _PRIORITY_RANK`（引用私有常量）。
- `setting/service.py:183-184` 的 `_SEVERITIES` / `_PRIORITIES` 是第三份枚举集合。
- `review_store.py:41-45` 的 `SLA_SECONDS` 自建优先级集合且**不含 `none`**，未知优先级在两处行为不同（policy→routine 兜底，store→不入队）。

加一档优先级需要同步 5 个 Python 文件 + 前端 `types.ts`。两个 `Decision` 类（watcher 与 supervision）靠 `action` / `decision` 别名互相“对齐”（`watcher/decision.py:132`、`supervision/decision.py:25`），命名混淆是已知历史债务（提交 `960a221`“收敛两层 Decision 命名混淆”）。

### 3.2 仲裁输入是隐式 dict，契约靠约定

`Policy.arbitrate(llm_result, ...)` 接收裸 dict，字段全是魔法字符串；pipeline 还会在 watcher 返回后**原地注入** `guard_ask_hits` / `session_allow`（`pipeline.py:1503-1505`）。一旦字段名或类型漂移，编译期发现不了，只能靠单元测试兜底。例如置信度解析失败会静默落到 0.0 → 误判 deny（fail-closed 方向安全，但误伤真实放行）。

### 3.3 信号分类法不一致，回退信号无单一来源

`FALLBACK_SIGNALS`（`policy.py:19-29`，9 个信号）的 producer 有三个：Watcher Agent（`watcher_agent_*`）、Watcher 包装层（`watcher.py:557-560` 用 `f"watcher_{last_error_type}"` 动态拼出 `watcher_timeout` / `watcher_llm_error` / `watcher_parse_failure`）、pipeline（`watcher_deadline_budget`，:1462-1470 手写 fallback dict）。

其中 `watcher_llm_error` **不在** `FALLBACK_SIGNALS` 里，目前靠 `watcher.py` 同时附加的 `watcher_agent_failed` 兜住——能工作，但说明信号清单没有单一来源：新增失败路径时漏更新集合，fail-closed 会静默退化。现有测试只覆盖了 9 个信号中的 3 个。

### 3.4 配置验证多份实现，语义不完全一致

- `Policy._normalize()`（`policy.py:70-91`）：运行时 clamp + 强制“复核优先级至少 routine”（安全下限）。
- `ConfigStore.set_policy()`（`service.py:541-559`）：持久化时只接受合法枚举，但**不施加 routine 地板**——`fallbackPriority="none"` 能入库，靠 `_normalize` 运行时再改掉。
- 前端：`WatcherSettings.tsx:243` 起共 4 个优先级下拉框（fallbackPriority、lowConfidenceAllowPriority 等）都允许选 `none`（“不复核”），提交后会被后端静默改掉；`GroupSettings.tsx` 只暴露 3 个键。

2026-08 全量代码审核的 **M-2（策略键三套模型断链）** 就是这类问题的前车之鉴：`DEFAULT_CONFIG["policy"]`、`DEFAULT_POLICY`、`set_policy` 各持一套键集，前端提交的 v2 键被静默丢弃。键名已在 v2 对齐（提交 `3505c9d`），但**验证与默认值仍未收敛为单一 schema**。

### 3.5 配置解析在热路径上重复执行

`arbitrate(verdict, cfg)` 每次调用都做一次完整 `_normalize()`（7 个键 + clamp + 地板强制，`policy.py:118`），生产路径每个工具调用都跑一遍。而配置还有三层来源叠加：构造参数 → `configure()` 全局热加载（`server.py:270`、:1282）→ per-call `eff.get("policy")` 组级覆盖，优先级靠调用方自觉，仲裁层看不到“哪个键是继承的、哪个是组覆盖的”。

### 3.6 仲裁落地动作内联在 2146 行的 pipeline 里

`arbitrate` 之后（`pipeline.py:1543-1619`）依次内联：非法 action 防御、审计失败转 deny、投递、广播、复核入队、DLP 记账。这些动作与“仲裁本身”耦合在同一函数里，导致：

- 生产路径与试运行路径无法复用（试运行在 `simulate_event` 里重新实现整条链，`pipeline.py:1628-1934`，包括 :1789-1825 手工重建 PreContext）。
- 新增一个确定性命中效果（比如新的 deny 原因）时，要同时改 production 早退分支、审计字段、广播字段、trial 的 layer 构造。
- 2026-08 审核的 **L6** 已指出：多个 deny 分支“先投递后审计”，审计失败会留下无审计记录的 deny；这类问题会随重复代码继续蔓延。
- `pipeline.py:1548-1557` 对 `arbitrate` 输出再做一次“非法判级 fail-closed”防御——调用方不信任契约类型，防御性代码进一步分散。

### 3.7 仲裁语义有两处实现：Policy 与 fold_drift

`watcher/drift.py` 的 `fold_drift()` 也在做“只收紧”：drift≥0.7 抬 deny、LLM 漂移 allow 抬 urgent、默认 priority 地板。它比 `Policy` 更早执行，阈值（0.4 / 0.7）却是硬编码，不归操作员配置。**这次重构若想把“仲裁”定义清楚，必须先决定 fold_drift 是 watcher 内部细节还是策略的一部分。**

### 3.8 其他风险点

- `pipeline.py` 仲裁段无顶层异常兜底（审核 **L7**）：异常会让调用卡在 `evaluating`，只能靠 Pointer 超时兜底。
- 多数 pipeline 测试用 `FakePolicy` 桩（`test_pipeline_percall.py` 的 `_Policy` / `_TightPolicy` / `_AskPolicy`），真实 `Policy` 与 pipeline 的端到端组合覆盖偏少。
- `test_policy.py:test_default_policy_shape` **锁死了 `DEFAULT_POLICY` 的键集合**——单一 schema 落地时新增/改名任何键必须显式更新该测试，否则直接红。

## 4. 先行决策项（动手前需要拍板）

1. **`fold_drift` 的定位**：它是 watcher 内部细节（本次不动，只共用枚举、不改阈值），还是策略语义的一部分（阈值归操作员配置、纳入单一 schema）？前者范围小、风险低；后者才是“仲裁语义统一”，工作量与验收标准都要上调。
2. **仲裁落地动作是否进核心范围**：落地动作抽离（审计→投递→广播→入队→DLP 记账）是这次重构里风险最高的一项——它动的是 2146 行 pipeline 的心脏，且与 P4 的“deny 早退样板收敛”本质是同一类工作（都是 pipeline 内联样板收口）。若进核心范围，P3 的工期与验收标准需单独定义。

## 5. 建议重构范围

### 5.1 核心范围（推荐本次做）

1. **统一裁决语义模块**（建议新增 `supervision/verdict.py` 或 `supervision/policy_model.py`）
   - 合并枚举：`SEVERITIES` / `REVIEW_PRIORITIES` / 排序 / `max_priority` / 归一化函数；`review_store.SLA_SECONDS` 引用同一集合。
   - 单一 `FALLBACK_SIGNALS`（含信号常量），watcher、drift、pipeline、policy 全部引用；顺手统一 `watcher_llm_error` / `watcher_agent_llm_error` 命名。
   - 删除 `watcher/decision.py` 与 `policy.py` 中的重复常量，保留公开别名避免外部 import 断裂。

2. **类型化仲裁边界 + 配置解析解耦**
   - 定义 `WatcherVerdict`（watcher 输出）与 `PolicyConfig`（冻结配置 dataclass）。
   - `Policy.arbitrate(verdict, cfg)` 改为纯函数/无副作用；`Policy` 只保留“全局配置持有 + 热更新”职责。
   - **配置解析从 `arbitrate` 中移除**：由 pipeline 层先把 `eff["policy"]` resolve 成冻结 `PolicyConfig` 再传入，同时消灭热路径重复 `_normalize` 与三层配置来源的隐式叠加。
   - 保留一个标注 deprecated 的 dict 兼容适配层，避免测试桩与历史调用点大面积改动；**迁移终点**是测试桩一次性迁移后删除该层（列入 P3 收尾）。

3. **策略配置单一 schema**
   - 新增 policy schema（键、合法值、clamp、至少 routine 地板），同时供 `ConfigStore.set_policy`、`Policy._normalize`、前端类型与文档使用；消除“UI 可选 none、后端静默改掉”的不一致。
   - 显式更新 `test_default_policy_shape` 为对新 schema 的声明；`eval/runtime_corpus.py` 的 `Policy()` 默认构造纳入兼容检查。

4. **抽离仲裁落地动作**
   - 把 `pipeline.py:1543-1619` 的“防御性 fail-closed → 审计 → 投递 → 广播 → 复核入队 → DLP 记账”提取为独立助手（如 `ArbitrationOutcome.apply()`），生产与试运行共用同一套语义，副作用开关控制。

5. **试运行复用同一条裁决链**
   - 把确定性门建模为统一的 stage 列表（verdict + detail + precontext 贡献），生产短路、试运行全量展示；删除 `simulate_event` 里手工重建 `PreContext` 的重复代码（`pipeline.py:1789-1825` 一带）。

### 5.2 建议顺带纳入（可独立成批，风险可控）

- `fold_drift` 改为消费共享枚举/优先级助手（**不改其阈值语义**，仅消除重复实现）。
- 为仲裁链补顶层异常兜底（fail-closed deny，审核 L7）。
- 把多个 deny 早退分支（identity / input-size / honeytoken / scanner / rules / contract / DLP / allowlist）的“投递 + 广播 + 审计”样板收敛为助手（审核 L6）——这是 pipeline 重构，与 5.1-4 同源，建议排在其后。

### 5.3 建议不动（Out of Scope）

- Pointer 线上协议字段与 `approval_resolved` 广播字段名（`reviewPriority` / `adjusted` / `decidedBy` 等）——前端与审计已依赖，保持稳定。
- `review_items` 表结构与审计 HMAC/表结构——除非新增/改名优先级枚举，否则不做迁移。
- Watcher Agent 内部（prompt、工具集、模型降级链）——属于 watcher 重构，不是策略仲裁。
- 前端 UI 重设计——只做配置键/枚举同步，不做视觉或交互改造。
- 两层 `Decision` 的物理合并——涉及审计 HMAC、前端事件模型与迁移，风险高，留作后续独立议题。

## 6. 分阶段计划（粗估）

| 阶段 | 内容 | 粗估 |
|---|---|---|
| P0 | 基线：为“只收紧”不变量补 characterization / property 测试（deny 永不放松、priority 单调、配置 clamp 等价） | 0.5–1 天 |
| P1 | 共享枚举 + 类型化 `WatcherVerdict` / `PolicyConfig` + `arbitrate` 纯函数化 + 配置解析解耦 | 1.5–2.5 天 |
| P2 | 策略配置单一 schema + `test_default_policy_shape` 更新 + 前端/文档同步 | 1–2 天 |
| P3 | 抽离仲裁落地动作；试运行复用统一裁决链；dict 兼容层收尾 | 2.5–4 天 |
| P4（可选） | 确定性门统一 stage 框架、deny 早退样板收敛、顶层异常兜底、fold_drift 共享枚举 | 2–3 天 |

核心范围（P0–P3）约 **6–10 个开发日**；加上 P4 约 **8–13 个开发日**。实际取决于：`fold_drift` 的定位决策、是否接受对 `simulate_event` 做较大改动，以及 5.1-4 是否与 deny 早退收敛合并排期。

## 7. 兼容性与风险

1. **安全不变量优先**：任何重构必须先有“只收紧、fail-closed”的回归测试。`deny` 永远不能变 `allow`；`review_priority` 只能升不能降；审计失败必须 deny。
2. **测试桩兼容**：大量 pipeline 测试用 `FakePolicy` 桩（`test_pipeline_*` 系列），若 `arbitrate` 签名改为类型化输入，需保留 dict 适配层或同步更新桩（迁移终点见 5.1-2）。
3. **配置热更新**：`Policy` 目前同时承担“全局配置 + 单次调用覆盖”，抽成纯函数时要保持 `configure()` 热更新与 `eff.get("policy")` 组级覆盖的既有语义（机制见 5.1-2）。
4. **对外契约**：`GET /config`、`PUT /config`、`/api/trial-run` 的 JSON 形状和 `reviewPriority` 值域不要变；如必须变，先跑前端类型与 API 文档同步。
5. **数据库**：`review_items.priority` 沿用 `none/routine/urgent/critical`；不引入新枚举值，避免迁移。

## 8. 验收标准

- 现有后端测试全绿（2026-08-07 实测 `backend/tests` 全量 588 passed；`test_policy.py` 24 个用例、`test_config_effective.py` 7 个等）。
- 新增不变量测试覆盖：deny 永不放松、allow 收紧条件、fallback 至少 routine、优先级单调、配置 clamp 与持久化一致。
- `simulate_event` 与生产链路对同一组输入给出相同终态（watcher 禁用时除外）。
- `FALLBACK_SIGNALS` 只有一份定义；`watcher_llm_error` / `watcher_agent_llm_error` 不再并存。
- `ConfigStore.set_policy`、`Policy._normalize`、前端类型三者共用同一 schema，无“UI 可选但后端静默改掉”的值。
- `arbitrate` 为无副作用纯函数；配置解析不随每次仲裁重复执行。
- `eval/runtime_corpus.py` 与既有 `FakePolicy` 桩在兼容层存续期间保持可用；兼容层已标注 deprecated 并有删除计划。
- 未改动 Pointer 协议字段、审计表结构与 review_items 表结构。

## 9. 关键引用

- 仲裁本体：`backend/supervision/policy.py`（`DEFAULT_POLICY` :31-46、`FALLBACK_SIGNALS` :19-29、`_normalize` :70-91、`arbitrate` :101-201）
- 仲裁调用与落地：`backend/supervision/pipeline.py` :1503-1505（guard 注入）、:1543-1619（落地）、试运行 :1628-1934
- Watcher 判定边界：`backend/watcher/decision.py`（枚举 :20-21）、`backend/watcher/watcher.py` :557-560（失败信号生成）、`backend/watcher/drift.py`（`fold_drift`，:11 引用私有常量）
- 策略配置：`backend/setting/service.py` :134-144（DEFAULT_CONFIG）、:541-559（set_policy）；`backend/server.py` :270、:1282（configure）
- 复核队列：`backend/supervision/review_store.py`（`SLA_SECONDS` :41-45）
- 评测兼容点：`backend/eval/runtime_corpus.py` :82
- 前端配置键：`frontend/src/pages/settings/WatcherSettings.tsx` :243 起 4 个优先级下拉、`frontend/src/pages/GroupSettings.tsx`、`frontend/src/lib/types.ts` :467-472
- 设计约束：`DESIGN.md` §5（最终仲裁）、§4.1（supervision 职责）；`docs/watcher-agent-design.md` §4（二态仲裁语义）、§2.4（两层 Decision 已知偏差）
- 已知审计项（原 `docs/audit-2026-08*.md` 两轮全量代码审核，内容已并入本文）：M-2 策略键三套模型断链、L2 未知 review_priority 不 deny 不送审、L3 复核优先级可配 none、L6 deny 先投递后审计、L7 仲裁段无顶层异常兜底
