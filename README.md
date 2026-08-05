# AgentJudge

AgentJudge 是面向企业全时助手型 Agent 集群（当前接入 OpenClaw）的实时监督、
规则治理、Skill 体检与审计系统。Pointer 在 Agent 侧拦截工具调用；中心后端以确定性规则、
Skill 合约、数据流分析和 LLM Watcher 作出裁决；管理端提供实时审批、规则治理、
审计回放与分组配置。

详细架构、状态机和边界约束见 [DESIGN.md](./DESIGN.md)。

## 架构

```text
Agent 主机（当前为 OpenClaw）
  └─ Pointer
       ⇅ WebSocket /pointer
Backend
  ├─ transport       连接和消息收发
  ├─ supervision     实时监督编排中心
  ├─ engine          确定性规则求值与规则治理
  ├─ watcher         Watcher Agent 调查研判
  ├─ skill           静态扫描与运行时合约
  ├─ audit           防篡改审计
  ├─ setting         全局、主机组与主机设置
  └─ store           PostgreSQL 基础设施
       ⇅ HTTP API + WebSocket /ws
Frontend
  ├─ 报告
  ├─ 监管
  ├─ 审计
  └─ 设置
```

`supervision` 只负责编排，不实现规则、LLM、扫描算法或网络连接。常规运行参数只在
全局和主机组两级维护；每台主机必须且只能属于一个组。规则集中存储，可按全局或
主机组生效，并遵循 `candidate → shadow → active → retired` 生命周期。

安全底线：

- 确定性结论不能被 Watcher 放宽。
- Pointer 断连、审批超时、关键异常和无法记录的放行请求均 Fail-closed。
- Watcher 只能建议候选规则，不能直接激活规则。
- 审计记录关联主机组、配置版本、规则版本和操作者。
- Watcher 是带只读调查工具的 Agent，输出二态 `allow/deny`；不确定性编码为
  `review_priority`，由事后审计队列按 SLA 消费（不再有实时人工审批）。
- 自动研判有截止时间，超时/失败一律 Fail-closed `deny + critical`；终态裁决可幂等重放。
- 授权结果与 Pointer 应用状态分开记录，未确认交付不会伪装成已执行或已拒绝。

Watcher Agent 的改造设计与策略语义见
[docs/watcher-agent-design.md](./docs/watcher-agent-design.md)。

## 快速开始

前置条件：

- Docker
- Python 3.10+ 与 [uv](https://docs.astral.sh/uv/)
- Node.js 20.19+（Vite 8）

```bash
# 1. 启动本地 PostgreSQL
make pg-up

# 2. 配置部署引导参数和数据库连接
cp example/.env.example .env

# 3. 安装依赖
make install

# 4. 首次部署时创建初始管理员（交互式，不把密码写入 .env）
make admin-init

# 5. 构建前端
make build

# 6. 启动后端（同时托管 frontend/dist）
cd backend
uv run python -m server
```

服务默认监听 `http://localhost:3001`。前端 Viewer 使用 `/ws`，后端主动连接已注册
主机的 `ws://<gateway>/pointer`；生产可登记 `wss://` URI，并按需配置私有 CA/mTLS。

前端热更新开发：

```bash
# 终端一：后端和 API（3001）
cd backend
uv run python -m server

# 终端二：Vite 开发页面（5173）
cd frontend
npm run dev
```

Vite 默认监听 `http://localhost:5173`，并把 API 与 WebSocket 代理到 3001 端口。开发时只需
打开 5173；3001 继续承担 API，并可能显示上一次构建的前端。非前端开发场景无需启动
Vite，只运行后端并打开 3001 即可。

## 项目结构

```text
AgentJudge/
├── backend/
│   ├── supervision/       # 编排、统一裁决、会话和待审批
│   ├── engine/            # 确定性规则与中央规则库
│   ├── watcher/           # Watcher Agent 调查研判
│   ├── skill/             # SkillScan、SkillDeployment 与合约
│   ├── audit/             # 追加式审计和完整性查询
│   ├── setting/           # 全局/主机组配置和主机注册
│   ├── transport/         # Pointer 与 Viewer 传输
│   ├── store/             # PostgreSQL 连接池
│   ├── data/              # 本地运行数据（自动生成，不入库）
│   ├── server.py          # FastAPI 组合入口
│   └── tests/
├── frontend/              # React 管理端
├── adapters/openclaw/     # OpenClaw 适配插件（Pointer）
├── example/.env.example
├── DESIGN.md
└── Makefile
```

旧的 `engine.pipeline`、`rules.store`、`store.store_pg` 等迁移入口已经删除；代码和
测试都直接使用上图中的目标模块。

## 管理端路由

| 领域 | 路由 | 用途 |
|---|---|---|
| 报告 | `/reports/skills` | 按内容哈希查看 Skill 扫描与部署影响 |
| 监管 | `/supervision/approvals` | 固定待审批区与实时事件流 |
| 监管 | `/supervision/rules` | 候选、影子、生效、拒绝和退役 |
| 监管 | `/supervision/trial` | 对单个合成事件执行无副作用的完整策略试运行 |
| 审计 | `/audit/sessions` | 会话列表、裁决链与完整性 |
| 设置 | `/settings/hosts` | 主机注册、启停和归组 |
| 设置 | `/settings/groups` | 主机组及组级运行参数 |
| 设置 | `/settings/system/*` | Watcher、通知集成和账户管理三个子页面 |
| 设置 | `/settings/selfcheck` | PostgreSQL、Watcher、Pointer、积压与审计自检 |
| 登录 | `/login` | 本地账户或企业 SSO 登录；未认证访问会自动跳转至此 |

系统设置中的模型框在展开时才向 Watcher Provider 获取模型列表；获取失败时仍可手工输入
模型 ID。API Key 由系统页保存或直接替换；停用 Watcher 使用同一区域的启用开关。

旧的 `/traffic`、`/skills`、`/audit`、`/rules` 和 `/hosts` 会跳转到新路由。

## 验证

```bash
# 完整验证；会自动创建并只使用 agentjudge_test
make test

# 分别运行
cd backend && AGENTJUDGE_DB_DSN='postgresql://agentjudge@127.0.0.1:5432/agentjudge_test' uv run pytest -q
cd frontend && npm run build
cd adapters/openclaw && npm test

# Pointer JavaScript 语法检查
node --check adapters/openclaw/approval.js
node --check adapters/openclaw/dashboard-conn.js
node --check adapters/openclaw/observers.js
```

## 配置约定

- 仓库根目录 `.env` 只承载部署引导参数和连接串，不入库。
- `make pg-up` 创建的开发数据库只发布到 `127.0.0.1:5432`；本地 trust 认证不能用于跨主机部署。
- 测试套件会清空业务表，因此强制要求数据库名以 `_test` 结尾；不要绕过此保护。
- 非敏感全局配置和主机组配置存储在 PostgreSQL，并带版本号和变更记录。
- 管理端始终要求登录。首次部署使用 `make admin-init` 交互式创建初始管理员；管理员随后
  可创建审批人和审计只读账户。密码使用 scrypt 哈希，浏览器只保存 HttpOnly、
  SameSite=Strict 的可撤销会话 Cookie；也可按部署文档接入 OIDC 或 LDAP。
- 兼容旧部署时，`AGENTJUDGE_DASHBOARD_TOKEN` 只会在尚无管理员的首次启动中迁移为
  初始密码，之后不再参与认证；登录后应在“系统 → 管理员账户”修改密码。
- 企业部署仍应在反向代理层启用 TLS。普通网络断开保留配置的无人值守宽限；系统按每条
  事件的角色和主机组分派计算在线审批能力，审计只读连接不计入。审批人主动退出、停用或
  凭据重置后，若某事件已无合格审批人，会立即 Fail-closed 处理该事件。
- 生产环境通过 `AGENTJUDGE_AUDIT_HMAC_KEY_FILE` 指向只读 Secret/Vault 挂载；
  本地开发密钥自动保存在 `backend/data/secrets/audit.hmac.key`，权限为 `0600`。
- 生产环境通过 `AGENTJUDGE_AUDIT_ANCHOR_FILE` 把签名链头写到 PostgreSQL 之外的
  只追加/独立备份存储；未配置时系统禁止执行审计保留删除。
- `GET /metrics` 仅在配置独立的 `AGENTJUDGE_METRICS_TOKEN` 后启用，并使用 Bearer 认证。
- 一次性签名审批使用独立的 `AGENTJUDGE_SIGNING_SECRET`，不复用审计 HMAC 密钥。
- 当前版本只允许一个 Backend 实例持有数据库运行租约；审批状态可在该实例重启后恢复，
  但尚不支持 Backend 横向扩容。
- `backend/data/` 是运行目录，不属于源码；改变进程工作目录不会再改变密钥位置。

## License

Proprietary — internal use only.
