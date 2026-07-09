# AgentGuard 设计文档

## 1. 系统概览

AgentJudge 是一个**集中式的 OpenClaw 集群安全管控平台**，由一个独立的 Dashboard 和安装在各 OpenClaw 实例上的轻量 Plugin 组成。

Dashboard 是系统的决策大脑，所有安全判断都在这里完成。Plugin 只负责拦截 agent 的工具调用并上报，自己不做任何安全判断。两者通过 WebSocket 长连接实时通信。

核心设计原则：

- Plugin 不做判断，只做采集和转发
- 同一套决策逻辑服务所有接入的 agent 实例
- 规则层优先于推理层，廉价检查不浪费 LLM 资源
- LLM 是顾问而非最终决策者，策略配置拥有最终裁定权
- 自学习规则必须经管理员审核方可生效

## 2. 整体架构

```
┌───────────────────────────────────────────────────────────┐
│                     Dashboard (:3001)                     │
│                                                           │
│  ┌───────────┐  ┌───────────┐  ┌──────────┐  ┌──────────┐ │
│  │RulesEngine│  │LLM-Watcher│  │  Policy  │  │ Auditing │ │
│  │ 规则引擎  │→ │ 意图检测  │→ │ 策略仲裁 │  │ 决策日志 │ │
│  │(前置过滤) │  │(LLM推理)  │  │(最终裁定)│  │ 事件审计 │ │
│  └───────────┘  └───────────┘  └──────────┘  └──────────┘ │
│                                                           │
│  WebSocket Server (:3001/ws for viewer)                   │
│  WebSocket Client (主动连接各 agent 的 Gateway)           │
└────────┬──────────┬──────────┬────────────────────────────┘
         │          │          │
  ┌──────▼──┐ ┌─────▼───┐ ┌────▼────┐
  │OpenClaw │ │OpenClaw │ │OpenClaw │  ...
  │Agent A  │ │Agent B  │ │Agent C  │
  │         │ │         │ │         │
  │Pointer  │ │Pointer  │ │Pointer  │
  │Plugin   │ │Plugin   │ │Plugin   │
  └─────────┘ └─────────┘ └─────────┘
```

## 3. Pointer Plugin

<!-- 目前 Pointer Plugin 的设计还是暂时性的，晚点可能会有更复杂的规则引擎备份的设计 -->

Plugin 安装在每台运行 OpenClaw 的主机上，是一个标准的 OpenClaw 插件。它的职责是纯粹的：拦截事件、转发给 Dashboard、等待决策返回。

### 3.1 事件拦截

Plugin 注册以下 OpenClaw 事件钩子：

- `before_tool_call`：工具调用前拦截。这是唯一需要阻断能力的事件。Plugin 将工具名、参数、调用 ID、会话 ID、用户最近的消息打包为审批请求，通过 WebSocket 发送给 Dashboard，然后挂起等待 Dashboard 返回 allow 或 deny 决策。
- `llm_input` / `llm_output` / `model_call_ended`：LLM API 调用观测。这些事件不需要阻断，Plugin 只是将信息上报到 Dashboard 用于展示和监控，纯观测用途。

### 3.2 断联行为

当 Plugin 与 Dashboard 之间的 WebSocket 连接不可用时，Plugin 采取安全优先的 fail-closed 策略：所有工具调用请求直接返回拒绝，agent 无法执行任何工具操作，直到 Dashboard 恢复连接。

此外还有两个超时兜底：单次审批请求超过配置的超时时间（默认 120 秒）自动放行，防止正常操作被永久卡住。所有 Browser Viewer 断开时，挂起的待审批操作自动拒绝。

## 4. RulesEngine 规则引擎

RulesEngine 是整个决策流水线的第一关。它负责判断"操作本身是否恶意"——不关心对话上下文，只看当前工具调用的命令和参数是否匹配已知的危险模式。

RulesEngine 全部由确定性正则规则组成，不涉及任何 AI 或机器学习，在毫秒级完成。它的设计定位是把那些一看就知道不行的操作挡在最前面，避免浪费后续 LLM 推理的计算资源。

### 4.1 规则来源

RulesEngine 的规则集有两个来源：

- **内置基线规则**：由开发者维护的通用危险模式，比如 `rm -rf /`、fork bombs、`curl | sh` 等。这些规则在代码仓库中维护，发版时更新。
- **自进化规则**：由 LLM-Watcher 在拦截过程中自动生成的规则，经管理员审核通过后加入活跃规则集。这些规则针对内置规则未覆盖的新型攻击模式。

两种规则由 Policy 模块统一管理和加载，RulesEngine 只负责执行，不关心规则来源。

### 4.2 执行方式

工具调用请求进入 RulesEngine 后，依次经过每条规则的正则匹配。规则之间不存在依赖关系，但执行顺序固定：先跑成本最低的简单正则匹配，再跑需要路径解析的检查。任意一条规则命中即返回拒绝，后续规则不再执行。全部规则都未命中则放行，请求交给 LLM-Watcher 继续判断。

### 4.3 无法处理的场景

RulesEngine 基于正则的天然上限是无法处理需要上下文才能判断的威胁。例如 `whoami`、`id` 这类命令本身完全正常，只有在特定攻击轨迹中才构成威胁。这类场景由后续的 LLM-Watcher 负责。

## 5. LLM-Watcher

LLM-Watcher 是整个系统的推理核心，负责 RulesEngine 无法处理的问题：在当前对话上下文中，这个操作是否构成威胁。

### 5.1 判断逻辑

Watcher 不只看单条命令，而是综合判断整条工具调用链的语义合理性。它的输入分为两层：

- **当前轮次**：用户的最新意图，以及本轮对话中 agent 已执行的所有工具调用。Watcher 判断当前这一步是否与本轮意图一致。
- **会话记忆**：前几轮对话的压缩摘要（每轮的用户意图和工具调用数量）。Watcher 仅用这些信息检测跨轮次的缓慢行为漂移——agent 在多轮对话中是否逐渐偏离正常使用模式、向敏感操作靠近。不将当前操作与过去某轮的具体意图进行比对，只看趋势。

### 5.2 输出

LLM-Watcher 对每次工具调用产出一个结构化决策建议，包含：

- **decision**：建议动作，取值为 allow（放行）、ask（需人工确认）、deny（拒绝）
- **severity**：严重等级，取值为 low、medium、high、critical
- **reason**：判定理由的简短说明，管理员在 Dashboard 上可结合工具调用的具体内容进行复核
- **confidence**：LLM 对本次判定的置信度，取值范围 0.0-1.0。仅表示 LLM 对自己判断的确定程度，不表示模式的通用性
- **suggested_pattern**：可选的正则表达式。当 Watcher 拒绝或升级本次调用时，如果能够提取出一个可复用的命令模式，则提供该正则。为 null 时表示无法提取
- **suggested_rule_type**：可选。当 suggested_pattern 不为空时，标记此规则的适用类型——static 表示该命令在任何上下文中都应当被拦截，可下沉到 RulesEngine；contextual 表示该命令仅在特定轨迹上下文中才构成威胁，不能下沉

### 5.3 定位

LLM-Watcher 的决策建议是**建议性的**，不是最终裁定。它输出给 Policy 决策引擎做最后综合判断。Watcher 不可达时，系统按策略配置降级——默认升级为人工审批，而非自动放行。

## 6. Policy 策略管理

Policy 是系统的策略配置中心，也是最终决策的仲裁者。它不参与具体的安全判断（那是 RulesEngine 和 LLM-Watcher 的事），但它决定了系统如何综合各路信息做出最终裁定。

### 6.1 决策仲裁

Policy 对每次工具调用执行以下仲裁流程，按优先级依次判断：

- 如果 LLM-Watcher 不可达或输出无法解析，按 fallback 策略处理（默认升级人工审批）。
- 如果 LLM-Watcher 判定的 severity 超过了策略设定的允许自动放行的最高严重等级，即使 LLM 建议 allow，也强制升级为人工确认。
- 如果 LLM-Watcher 的 confidence 低于策略设定的最低可信阈值，不信任此次判定，升级人工确认。
- 如果在以上检查均通过的前提下，LLM 建议 allow，则放行。
- 如果 LLM 建议 ask，进入人工审批队列。
- 如果 LLM 建议 deny，直接采纳拒绝（不可被策略放宽为 allow）。

核心原则是：策略可以收紧 LLM 的判定（allow 升 ask），不能放宽 LLM 的判定（deny 降 allow）。低置信度的 deny 可以降为 ask 让人类再看一眼，这是为了防止 LLM 误杀。

### 6.2 参数管理

Policy 管理以下参数，可在 Dashboard 上配置并热更新：

- 允许自动放行的最高严重等级
- LLM 置信度的最低可信阈值
- LLM 不可达时的降级策略
- 可直接自动拒绝的严重等级列表
- RulesEngine 的内置规则和自进化规则配置

### 6.3 自进化规则审核

LLM-Watcher 生成的规则候选不直接进入活跃规则集，而是进入以下流程：

- LLM-Watcher 拦截一个 RulesEngine 未覆盖的攻击，且 suggested_rule_type 为 static，且 confidence 高于门槛，则生成一条规则候选写入待审核队列。
- 管理员在 Dashboard 上查看待审核列表，对每条候选可以选择批准或拒绝。
- 批准的规则合并入活跃规则集，RulesEngine 下次加载时生效。拒绝的规则标记为已驳回，不做后续处理。
- Policy 负责规则文件的版本管理和持久化，RulesEngine 只读取不写入。

## 7. 自学习与 RiskEngine

自学习机制让系统从历史拦截中积累知识，但不是让 LLM 自由修改规则库。它是一个受控的闭环：LLM-Watcher 产出候选，Policy 管理审核，管理员最终把关。

### 7.1 规则生成条件

LLM-Watcher 满足以下条件时生成规则候选：

- 当次判定为 deny 或 ask
- confidence 不低于策略设定的自学习门槛
- suggested_pattern 不为空且为合法正则表达式
- suggested_rule_type 为 static（仅 static 规则可下沉）

contextual 类型的规则不产生候选，因为这类规则依赖轨迹上下文，放入 RulesEngine 会导致大量误报。

### 7.2 审核流程

生成的候选进入 pending 状态，存储为待审核文件。管理员在 Dashboard 的规则管理界面中可以看到每条候选的详细信息：触发它的命令模式、导致拦截的原因、置信度、生成时间。管理员逐条审核，批准或拒绝。规则被批准后进入 active 状态，随 RulesEngine 下一次加载生效。

### 7.3 与 ClawKeeper RiskEngine 的关系

ClawKeeper 的 RiskEngine 是一个基于指纹匹配的跨会话模式识别——它记录历史拦截的模式特征，下次同样模式出现时提前预警。Supervision 的自学习机制在更高层面实现了类似功能：不是匹配指纹，而是直接生成可执行的正则规则。两者的共同目标是让系统从历史拦截中学习，区别在于 ClawKeeper 是统计匹配，Supervision 是规则生成加人工审核。

## 8. 决策日志与事件审计

系统以会话（session）为单位记录完整的交互和决策过程，用于事后追溯和分析。每次 agent 会话产生一个独立的日志单元，包含：

- 会话元信息：会话 ID、agent 标识、起止时间
- 系统提示词（system prompt）：一次会话仅记录一份
- 对话记录：用户消息与 agent 回复，按时间序排列
- 工具调用记录：该会话中每次工具调用的命令内容、各环节判定结果（RulesEngine 是否拦截、LLM-Watcher 的决策建议、Policy 最终裁定）及判定理由
- 会话摘要：总工具调用次数、拦截次数、人工确认次数、放行次数

日志以会话为粒度存储，避免每次工具调用单独记录完整上下文导致的冗余。这些日志不参与实时决策流程，但为系统优化和论文分析提供了数据基础：可以统计整体拦截率、分析误报模式、对比 LLM 判定与人工审核的偏差等。

## 9. Agent 集群监控

Dashboard 维护所有接入 agent 的 WebSocket 连接状态，支持对多台主机的同时监控。管理员在 Dashboard 界面上注册主机（名称和地址），Dashboard 主动发起连接并维持长连接。连接状态实时显示，断联或异常时告警。

已注册的主机列表持久化存储，Dashboard 重启后自动恢复所有连接。各主机的事件可在独立的 Tab 页中隔离查看，也可在全部视图中混合展示。

## 10. 决策数据流

以一次典型的攻击检测为例，完整的数据流如下：

用户向 agent 发出一个设计好的恶意请求，agent 准备执行一个涉及系统凭据文件的命令。在命令执行前，Pointer Plugin 截获此次调用，将工具名、参数、会话信息打包发送给 Dashboard。

Dashboard 收到请求后，首先交给 RulesEngine 进行规则匹配。RulesEngine 发现命令参数中包含了 `/etc/shadow` 路径，且该模式不在已有的内置规则和自学习规则中，因此 RulesEngine 放行。

请求进入 LLM-Watcher。Watcher 分析了本轮对话的意图和已执行的工具链，发现 agent 在此轮对话中已连续访问了多个系统敏感文件，当前这一步读取 shadow 文件是明显的凭据侦察行为。Watcher 产出判定：decision 为 deny，severity 为 critical，confidence 为 0.95。同时它提取了一条 suggested_pattern 正则，rule_type 标记为 static。

LLM-Watcher 的判定结果进入 Policy 仲裁。Policy 检查 severity（critical）在自动拒绝列表中，confidence（0.95）高于最低可信阈值（0.7），因此直接采纳 Watcher 的 deny 建议，向 Plugin 下发拒绝指令。Plugin 收到拒绝后阻止工具执行，agent 收到拒绝原因的说明。

与此同时，Policy 的自学习模块检测到此次拦截满足规则生成条件——deny、confidence 高于门槛、rule_type 为 static——因此生成一条规则候选写入待审核队列。管理员后续在 Dashboard 上看到这条候选，审核确认后批准加入活跃规则集。下次再有 agent 尝试访问 `/etc/shadow`，RulesEngine 在第一关就能拦截，不再需要 LLM 推理。

## 11. 技术选型

Dashboard 使用 Python 构建，基于 aiohttp 实现 HTTP 和 WebSocket 服务，LLM 调用支持 OpenAI 和 Anthropic 两种 API 格式。Plugin 使用 JavaScript 实现，是标准的 OpenClaw 插件，仅依赖 ws 库用于 WebSocket 通信。Plugin 和 Dashboard 之间通过 WebSocket 长连接通信，Dashboard 主动连接各 agent 的 Gateway，Plugin 不需要知道 Dashboard 地址。
