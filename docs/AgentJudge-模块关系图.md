# AgentJudge 模块关系图

```mermaid
graph TD
    %% ── Agent 侧 ──
    AGENT["OpenClaw Agent"]
    POINTER["Pointer 插件<br/>(Node.js)"]
    AGENT -->|工具调用拦截| POINTER

    %% ── 传输层 ──
    CLUSTER["Transport/Cluster<br/>Agent WebSocket 管理"]
    HUB["Transport/Hub<br/>Viewer WebSocket 广播"]

    POINTER -->|"WS /pointer<br/>approval_request<br/>llm_input/output<br/>skill_sync"| CLUSTER
    CLUSTER -->|"approval_decision<br/>allow/deny"| POINTER

    %% ── 中央管线 ──
    PIPELINE["Pipeline<br/>中央编排器<br/>handle_message()"]
    CLUSTER -->|消息路由| PIPELINE

    %% ── 7 道门 ──
    subgraph GATES["7 道决策门（按执行顺序）"]
        HONEY["Honeytokens<br/>诱捕令牌"]
        HIDDEN["HiddenAscii<br/>Unicode 隐写扫描"]
        RULES_ENGINE["Rules Engine<br/>确定性正则规则"]
        CONTRACT_GUARD["ContractGuard<br/>运行时契约守卫"]
        DLP["DataFlow Guard<br/>跨步骤数据外泄"]
        WATCHER["Watcher<br/>LLM 研判"]
        POLICY["Policy<br/>策略仲裁"]
    end

    PIPELINE --> HONEY --> HIDDEN --> RULES_ENGINE --> CONTRACT_GUARD --> DLP --> WATCHER --> POLICY
    POLICY -->|allow / deny / ask| PIPELINE

    %% ── 辅助模块 ──
    SESSION_RESOLVER["SessionResolver<br/>runId → sessionId"]
    HISTORY["SessionHistory<br/>会话调用历史"]
    DRIFT["Drift<br/>轨迹漂移检测"]
    COEXIST["Coexist<br/>危险 Skill 组合检测"]

    PIPELINE --> SESSION_RESOLVER
    PIPELINE --> HISTORY
    PIPELINE --> COEXIST
    WATCHER -->|读取 recent_calls<br/>flagged_calls| HISTORY
    WATCHER --> DRIFT

    %% ── Skill 模块 ──
    subgraph SKILL["Skill 静态分析"]
        SKILL_SCAN["Scanner<br/>IOC 扫描"]
        SKILL_CAP["Capability<br/>AST 能力提取"]
        SKILL_DECL["Declaration<br/>文档声称提取"]
        SKILL_DICV["DICV<br/>言行一致性验证"]
        SKILL_RISK["Risk<br/>风险定级"]
        SKILL_CONTRACT["Contract<br/>契约合成"]
    end

    POINTER -->|"WS skill_sync<br/>推送 SKILL.md + 脚本"| PIPELINE
    PIPELINE -->|触发静态分析| SKILL

    %% ── 存储模块 ──
    subgraph STORES["持久化存储"]
        SKILL_DB["SkillStore<br/>skills.db"]
        AUDIT_DB["AuditStore<br/>audit.db<br/>(HMAC 防篡改)"]
        RULES_STORE["RulesStore<br/>三层规则管理"]
        HOST_REGISTRY["HostRegistry<br/>hosts.json"]
        CONFIG_STORE["ConfigStore<br/>config.json + .env"]
    end

    SKILL -->|契约读写| SKILL_DB
    CONTRACT_GUARD -->|读取契约| SKILL_DB
    DLP -->|读取契约 attribute_edge| SKILL_DB
    PIPELINE -->|写工具调用<br/>写数据流边<br/>写模型事件| AUDIT_DB
    PIPELINE -->|读规则| RULES_STORE
    RULES_ENGINE -->|读规则| RULES_STORE
    WATCHER -->|"suggested_pattern<br/>→ 候选入队"| RULES_STORE
    POLICY -->|读策略阈值| CONFIG_STORE
    CLUSTER -->|读写主机| HOST_REGISTRY

    %% ── 闭环反馈 ──
    REBACK["Reback<br/>闭环反哺引擎"]
    REVISION_STORE["RevisionStore<br/>驳回记忆"]

    AUDIT_DB -->|"读 dataflow_edges"| REBACK
    SKILL_DB -->|读历史契约| REBACK
    REBACK -->|修订候选| SKILL_DB
    REBACK --> REVISION_STORE

    %% ── 评估 (离线) ──
    EVAL["Eval<br/>离线语料评测<br/>14 个标注用例"]

    %% ── 对外接口 ──
    SERVER["Server<br/>FastAPI"]
    VIEWER["Viewer<br/>(浏览器 Dashboard)"]

    SERVER -->|注册路由| PIPELINE
    SERVER -->|REST API| AUDIT_DB
    SERVER -->|REST API| SKILL_DB
    SERVER -->|REST API| RULES_STORE
    SERVER -->|REST API| HOST_REGISTRY
    SERVER -->|REST API| CONFIG_STORE
    HUB -->|WS 广播| VIEWER
    VIEWER -->|"WS approval_decision"| HUB
    VIEWER -->|REST 查询/操作| SERVER
```

## 模块说明

| 模块 | 文件 | 职责 |
|------|------|------|
| **Pointer** | `pointer/*.js` | Agent 侧插件，拦截工具调用，上报遥测，同步 Skill |
| **Transport** | `transport/cluster.py`, `transport/hub.py` | Agent/Viewer WebSocket 通道管理 |
| **Pipeline** | `engine/pipeline.py` | 中央编排器，调度 7 道门，处理 5 种入向消息 |
| **Honeytokens** | `engine/honeytokens.py` | 零误报蜜罐检测（第 1 道门） |
| **HiddenAscii** | `common/hidden_ascii.py` | Unicode 隐写扫描（第 1.5 道门） |
| **Rules Engine** | `engine/rules.py` | 确定性正则规则匹配（第 2 道门） |
| **ContractGuard** | `engine/contract_guard.py` | 运行时契约权限+义务检查（第 2.3 道门） |
| **DataFlow Guard** | `engine/dlp.py` | 跨步骤数据外泄检测（第 2.5 道门） |
| **Watcher** | `engine/watcher.py`, `engine/prompts.py` | LLM 研判（第 3 道门） |
| **Policy** | `engine/policy.py` | 策略仲裁，只收紧不放松（第 4 道门） |
| **SessionResolver** | `engine/session_resolver.py` | runId → sessionId 四级解析 |
| **History** | `engine/history.py` | 每会话工具调用历史 + flagged call 衰减 |
| **Drift** | `engine/drift.py` | 轨迹漂移检测（敏感访问爬升+言行不一） |
| **Coexist** | `engine/coexist.py` | 危险 Skill 组合检测 |
| **Skill** | `skill/*` | 静态分析：IOC 扫描 → AST 能力提取 → 声称提取 → DICV 验证 → 风险定级 → 契约合成 |
| **Reback** | `skill/reback.py` | 闭环反哺：运行时数据流边 → 契约修订候选 → 人工审批 |
| **RulesStore** | `rules/store.py` | 三层规则治理（内置/已生效/待审核）+ 自学习候选入队 |
| **AuditStore** | `audit/store.py` | HMAC 防篡改审计日志（6 表） |
| **SkillStore** | `skill/store.py` | Skill 契约持久化 |
| **HostRegistry** | `store/hosts.py` | Agent 主机注册表 |
| **ConfigStore** | `store/config.py` | 全局配置 + per-host 覆盖 |
| **Server** | `server.py` | FastAPI 路由 + 组件装配 |
| **Eval** | `eval/runtime_corpus.py` | 离线语料评测（14 个标注用例） |
