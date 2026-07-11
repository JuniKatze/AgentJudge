# AgentJudge — OpenClaw 集群实时监督审计系统

AgentJudge 是一个面向 [OpenClaw](https://github.com/mollerse/openclaw) Agent 集群的实时安全监督与审计平台。它在每台 Agent 上安装轻量指针插件，通过中心化后端对每一次工具调用执行 **7 道安全决策门**，并提供一个实时运维仪表盘，帮助安全团队在多 Agent 场景下实现可观测、可拦截、可追溯的运行时治理。

## 架构概览

```
┌──────────────────────────────────────────────────┐
│                  AgentJudge                       │
│                                                   │
│  ┌──────────┐    ┌──────────────────┐             │
│  │ Pointer   │◀──▶│    Backend        │            │
│  │ (Node.js  │ WS │  (Python/FastAPI) │            │
│  │  插件)     │    │                   │            │
│  └──────────┘    │  7-Gate Pipeline   │            │
│                  │  ┌───────────────┐ │            │
│                  │  │ SessionResolver│ │            │
│                  │  │ Honeytoken    │ │            │
│                  │  │ HiddenASCII   │ │            │
│                  │  │ Rules Engine  │ │            │
│                  │  │ ContractGuard │ │            │
│                  │  │ DataFlowGuard │ │            │
│                  │  │ LLM Watcher   │ │            │
│                  │  │ PolicyArbitrate│ │            │
│                  │  └───────────────┘ │            │
│                  └────────┬─────────┘             │
│                           │                       │
│  ┌──────────┐    ┌────────▼─────────┐             │
│  │ Frontend │◀──▶│   PostgreSQL     │            │
│  │ (React/  │ WS │   (配置/审计/    │            │
│  │  Vite)    │    │    Skill/规则)    │            │
│  └──────────┘    └──────────────────┘             │
└──────────────────────────────────────────────────┘
```

系统由三个核心组件构成：

| 组件 | 技术栈 | 职责 |
|------|--------|------|
| **Pointer 插件** | Node.js | 部署在每台 OpenClaw Agent 上，拦截工具调用、上报 LLM 遥测、同步 Skill 文件 |
| **后端** | Python 3.10+ / FastAPI | 中心监督服务，运行 7 道安全决策管线，所有存储以 PostgreSQL 为后端 |
| **前端仪表盘** | React 19 / Vite / Tailwind | 7 个功能页面的实时运维面板，WebSocket 实时推送 |

### 七道安全决策门

| # | 门 | 类型 | 功能 |
|---|-----|------|------|
| 1 | Session Resolver | 会话 | runId → sessionId 映射 |
| 2 | Honeytoken Check | 确定性 | 零误报蜜罐检测 |
| 3 | Hidden ASCII Scan | 确定性 | Unicode 隐写扫描 |
| 4 | Rules Engine | 确定性 | 正则规则匹配 |
| 5 | Contract Guard | 确定性 | Skill 运行时契约校验 |
| 6 | DataFlow Guard | 确定性 | 跨步骤数据外泄追踪 |
| 7 | LLM Watcher | AI 研判 | LLM 辅助安全分析 |

**安全底线**：确定性规则的结果不能被 LLM 覆盖（地板原则）；任何异常默认拒绝（Fail-closed）；审计日志通过 HMAC 链保证不可篡改。

## 快速开始

### 前置条件

- **Docker**（用于运行 PostgreSQL）
- **Python 3.10+**
- **Node.js 18+**

### 1. 启动 PostgreSQL

```bash
docker run -d --name agentjudge-pg \
  -e POSTGRES_USER=agentjudge \
  -e POSTGRES_PASSWORD=agentjudge \
  -e POSTGRES_DB=agentjudge \
  -p 5432:5432 \
  postgres:16-alpine
```

### 2. 配置环境变量

```bash
cp data/.env.example data/.env
# 编辑 data/.env，填入 Watcher LLM API Key 等密钥
```

### 3. 启动后端

```bash
cd backend
uv run python -m agentjudge.server
```

后端默认监听 `http://localhost:18789`，WebSocket 端点位于 `ws://localhost:18789/pointer`。

### 4. 启动前端

```bash
cd frontend
npm install
npm run dev
```

前端开发服务器默认监听 `http://localhost:5173`。

## 项目结构

```
AgentJudge/
├── backend/                  # Python 后端
│   ├── agentjudge/
│   │   ├── audit/            # 审计日志 (PostgreSQL 存储)
│   │   ├── common/           # 公共工具 (Hidden ASCII 扫描等)
│   │   ├── engine/           # 7 道决策管线引擎
│   │   ├── eval/             # 安全评估语料库
│   │   ├── rules/            # 规则管理 (PostgreSQL 存储)
│   │   ├── skill/            # Skill 合约与扫描
│   │   ├── store/            # 配置与 Agent 注册 (PostgreSQL 存储)
│   │   ├── transport/        # WebSocket 传输层
│   │   ├── log.py            # 统一日志
│   │   └── server.py         # FastAPI 入口
│   ├── tests/                # 363 个后端测试用例
│   └── pyproject.toml
├── frontend/              # React 前端仪表盘
│   └── src/pages/            # 7 个功能页面
├── pointer/                  # OpenClaw Agent 指针插件 (Node.js)
├── data/                     # 敏感配置 (.env, HMAC key)
├── docs/                     # 设计文档与架构图
├── Makefile                  # 开发命令入口
└── DESIGN.md                 # 系统设计文档
```

## 后端存储

所有存储均使用 PostgreSQL，通过 `agentjudge.store.pg` 统一管理连接池。

| 模块 | 路径 | 说明 |
|------|------|------|
| 审计日志 | `audit/queries_pg.py` | 审计查询 SQL 模板，参数化查询 |
| 审计写入 | `audit/store.py` | 审计记录写入，HMAC 按 session 分组链 |
| Skill 存储 | `skill/store.py` | Skill 信息与合约持久化 |
| 规则存储 | `rules/store.py` | 自学习规则与候选规则管理 |
| 配置/注册 | `store/store_pg.py` | 全局配置、Agent 分组、Agent 注册 |

## 前端仪表盘

基于 React 19 + Vite + Tailwind CSS + Recharts，通过 WebSocket 与后端实时通信。

| 页面 | 路由 | 功能 |
|------|------|------|
| **Overview** | `/` | 全局监控概览，Watcher 配置 |
| **HostList** | `/hosts` | Agent 主机列表与管理 |
| **HostDetail** | `/hosts/:id` | 单台 Agent 详情与实时状态 |
| **Traffic** | `/traffic` | 实时审批流与工具调用流量 |
| **Skills** | `/skills` | Skill 合约管理与扫描 |
| **Audit** | `/audit` | 审计日志查询与回放 |
| **Govern** | `/hosts/:id/govern` / `/rules` | 策略治理与规则管理 |

## 开发

```bash
# 运行后端测试（363 个用例）
make test

# 启动前端开发服务器
cd frontend && npm run dev

# 类型检查
cd frontend && npx tsc --noEmit

# 安装全部依赖
make install
```

## License

Proprietary — internal use only.
