# AgentJudge 部署文档

本文面向企业运维人员：根据公开 GitHub 仓库中的内容，将 AgentJudge 部署到企业自己的
服务器上，并接入 Agent 集群（当前为 OpenClaw）。阅读对象假定熟悉 Linux、Docker 和基本网络概念，
不要求了解 AgentJudge 内部实现。

## 1. 系统组成

AgentJudge 由三部分组成：

| 组件 | 是什么 | 部署位置 |
|---|---|---|
| Backend | 中心后端：连接 Agent、执行实时监督编排、规则/Watcher/Skill 裁决、审计与配置存储 | 企业服务器（一台即可起步） |
| Frontend | 管理端网页（构建产物由 Backend 直接托管） | 与 Backend 同一进程，无需单独部署 |
| PostgreSQL | 配置、规则、审计、审批状态的权威存储 | 企业数据库（可复用现有 PG 16+） |
| Pointer | 安装在每个 Agent 主机内的适配插件（当前适配 OpenClaw），拦截工具调用并上报 | 每个 Agent 主机一份 |

通信关系：

```text
监控人员浏览器 ──HTTPS──▶ Backend(3001) ──HTTP/WS──▶ PostgreSQL
Agent 主机（当前为 OpenClaw）──┘
   └─ Pointer ──WebSocket(/pointer)──▶ Backend
```

安全底线（部署时必须理解）：

- **Fail-closed**：审批超时、断连、Watcher 不可用且无人处理时，默认拒绝执行。
- **确定性优先**：确定性规则（如 `cat /etc/shadow`）命中即拦截，不依赖 LLM。
- **审计可追责**：每次裁决记录"谁、依据哪版策略、对哪个 Agent 的什么行为、作出什么决定"。

## 2. 前置条件

### 2.1 服务器

- Linux（推荐 Ubuntu 22.04+ / Debian 12+，其他发行版请对应调整命令）
- 4 核 / 8GB 内存以上（建议）；磁盘 20GB 以上
- 可访问外网（拉取依赖；内网/离线部署见 §8）
- 出站 HTTPS（443）用于 Watcher LLM 调用；如使用企业内网模型可不开
- 防火墙放行：Backend 端口（默认 3001，建议仅经反向代理暴露 443）

### 2.2 软件

| 依赖 | 版本 | 用途 |
|---|---|---|
| Docker | 20+ | 本地 PostgreSQL 快速起步（可选，见 §3.2） |
| PostgreSQL | 14 及以上 | 权威存储 |
| Python | 3.10+（推荐 3.12） | Backend |
| [uv](https://docs.astral.sh/uv/) | 最新 | Python 依赖管理 |
| Node.js | 20.19+ | Frontend/Pointer 构建与运行 |
| Agent 运行时（当前为 OpenClaw） | 与 Pointer 兼容的版本 | Agent 运行时 |

## 3. 部署步骤

### 3.1 获取代码

```bash
git clone <公开仓库地址> agentjudge
cd agentjudge
git checkout <发布标签或主分支>
```

生产建议固定到发布标签；紧跟 `main` 可能遇到开发期不兼容变更。

### 3.2 准备 PostgreSQL

**方式 A：本机 Docker（开发/小规模起步）**

```bash
make pg-up
```

该命令创建 `agentjudge-pg` 容器，仅监听 `127.0.0.1:5432`，开发用 trust 认证。
**不要**在跨主机部署中沿用 trust 认证。

**方式 B：企业已有 PostgreSQL**

创建专用账号与数据库：

```sql
CREATE USER agentjudge WITH PASSWORD '<强密码>';
CREATE DATABASE agentjudge OWNER agentjudge;
```

并在第 3.3 步把连接串写进 `.env`。系统启动时会自动建表并执行迁移。

### 3.3 配置环境变量

```bash
cp example/.env.example .env
vi .env
```

必填项：

| 变量 | 说明 |
|---|---|
| `AGENTJUDGE_DB_DSN` | PostgreSQL 连接串，如 `postgresql://agentjudge:密码@pg主机:5432/agentjudge` |

安全相关（生产强烈建议全部配置）：

| 变量 | 说明 |
|---|---|
| `AGENTJUDGE_CREDENTIAL_MASTER_KEY_FILE` | 凭据加密主密钥文件（绝对路径，权限 0600）。缺省时本地自动生成到 `backend/data/secrets/`。生产请使用 Secret 挂载并**提前创建** |
| `AGENTJUDGE_AUDIT_HMAC_KEY_FILE` | 审计链 HMAC 密钥文件（绝对路径，权限 0600）。缺省时本地自动生成 |
| `AGENTJUDGE_AUDIT_ANCHOR_FILE` | PostgreSQL 外部的签名链头 JSONL（绝对路径，父目录预先创建）。生产应放在独立备份、只追加存储；配置后可检测整会话连同库内链头被删除 |
| `AGENTJUDGE_AUDIT_RETENTION_DAYS` | 显式保留清理的默认天数（默认 90）；启动时不会自动删除 |
| `AGENTJUDGE_METRICS_TOKEN` | `/metrics` 专用 Bearer Token；留空则指标端点返回 404 |
| `AGENTJUDGE_POINTER_CA_FILE` | 可选，Backend→Pointer `wss://` 私有 CA 文件 |
| `AGENTJUDGE_POINTER_CLIENT_CERT_FILE` / `AGENTJUDGE_POINTER_CLIENT_KEY_FILE` | 可选 mTLS 客户端证书与私钥，必须同时配置 |
| `AGENTJUDGE_SIGNING_SECRET` | 一次性签名审批链接的独立密钥；启用签名审批通知时必须配置，不复用审计密钥 |
| `AGENTJUDGE_SKILL_SCAN_ROOTS` | 服务端手工 Skill 扫描根目录白名单，多个绝对路径用系统路径分隔符分隔；生产按最小范围配置 |
| `AGENTJUDGE_WATCHER_API_KEY` | 一次性迁移用 Watcher Key；首次启动导入凭据库后即可清空。推荐改为在管理端"系统 → Watcher 服务"配置 |
| `AGENTJUDGE_VAULT_ADDR` / `AGENTJUDGE_VAULT_TOKEN` / `AGENTJUDGE_VAULT_PATH` | 可选：Vault KV v2 只读解析凭据 |

初始管理员引导（二选一）：

- 推荐：跳过 env，部署后执行 `make admin-init` 交互式创建初始管理员。
- 无人值守：`AGENTJUDGE_ADMIN_USERNAME` / `AGENTJUDGE_ADMIN_PASSWORD`（仅当库中尚无管理员时导入一次）。

### 3.4 安装依赖并构建

```bash
make install    # 后端 uv sync + 前端 npm install + Pointer 依赖
make build      # 构建前端到 frontend/dist（Backend 直接托管）
```

### 3.5 初始化管理员账户

```bash
make admin-init
```

按提示输入用户名与密码（至少 8 位）。密码以 scrypt 哈希存储，不写入任何文件。
首次登录后可在“系统 → 管理员账户”创建审批人和审计只读账户；企业 SSO 的 OIDC/LDAP
配置见 `example/.env.example`，不启用时不影响本地账户登录。

### 3.6 启动 Backend

```bash
cd backend
nohup uv run python -m server >> /tmp/agentjudge.log 2>&1 &
```

验证：`curl -s -o /dev/null -w "%{http_code}" http://localhost:3001/api/auth/status` 应返回 `200`。

**建议用 systemd 托管**。仓库已提供带进程加固的
`deploy/agentjudge.service`，安装后按实际路径调整：

```bash
sudo install -d -m 0700 -o agentjudge -g agentjudge /var/lib/agentjudge /etc/agentjudge
sudo install -m 0600 -o root -g root .env /etc/agentjudge/agentjudge.env
sudo install -m 0644 deploy/agentjudge.service /etc/systemd/system/agentjudge.service
sudo systemctl daemon-reload
sudo systemctl enable --now agentjudge
```

也可构建仓库根目录的生产多阶段镜像：

```bash
docker build -t agentjudge:local .
docker run --read-only --tmpfs /tmp --user 10001:10001 \
  --env-file .env -v agentjudge-data:/var/lib/agentjudge \
  -p 127.0.0.1:3001:3001 agentjudge:local
```

镜像不内置 PostgreSQL，也不内置 `.env`/密钥；生产数据库、外部审计锚和 Secret
应分别挂载或由平台提供。

### 3.7 部署 Agent 主机（当前为 OpenClaw）并安装 Pointer

1. 按所选 Agent 运行时（当前为 OpenClaw）的官方文档部署 Agent 主机，确认其
   Gateway（WebSocket 服务）可访问。
2. 把仓库中的 `adapters/openclaw/` 目录安装为该 Agent 的适配插件（插件名
   `openclaw-plugin-pointer`；加载方式按所用 Agent 运行时版本的本地插件安装命令）。
   安装后 Gateway 会暴露 `ws://<agent-host>/pointer` 端点。生产在管理端登记完整的
   `wss://<agent-host>:<port>/pointer` URI；私有 PKI/mTLS 变量见 §3.3。
   为 Pointer 插件配置 `authToken`（或环境变量 `POINTER_AUTH_TOKEN`），值必须与
   管理端登记该主机时使用的 Token 一致——Backend 连接 `/pointer` 会携带
   `Authorization: Bearer <token>`，插件只接受匹配的连接。
3. 可选插件参数（在适配插件配置中设置）：
   - `approvalTimeoutMs`：初始自动研判时限，默认 20000ms（上限 20000）。
   - `skillsDir`：额外 Skill 根目录（最高优先级）。
   - `skillSyncIntervalMs`：Skill 增量发现间隔，默认 10000ms。

### 3.8 在管理端完成首配

浏览器打开 `https://<你的域名>`（开发环境可先 `http://<IP>:3001`）：

1. 登录管理员。
2. **设置 → 系统 → Watcher 服务**：填入 Provider API 地址、格式、模型、API Key，
   点右侧按钮测试连接；可配置备用模型与启用开关。
3. **设置 → 主机**：注册每个 Agent 主机（当前为 OpenClaw；名称、地址、Token、所属主机组），
   状态应变为"已连接"。
4. **设置 → 系统 → 通知与集成**：如需邮件/飞书复核提醒，填写并启用；
   "对外访问地址"填你的 HTTPS 域名（签名审批链接据此生成）。
5. **设置 → 系统自检**：运行一次自检，确认 PostgreSQL / Watcher / Pointer /
   协议版本 / 审计完整性全部正常。

### 3.9 反向代理与 TLS

企业部署必须启用 HTTPS。示例（Nginx）：

```nginx
server {
  listen 443 ssl;
  server_name agentjudge.example.com;
  ssl_certificate     /etc/ssl/agentjudge/fullchain.pem;
  ssl_certificate_key /etc/ssl/agentjudge/privkey.pem;

  location / {
    proxy_pass http://127.0.0.1:3001;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
}
```

Backend 的 HTTP API 与 `/ws` WebSocket 共用同一端口，上述代理对两者均生效。

## 4. 部署后验收清单

- [ ] `make test` 在测试库上全绿（开发机执行）
- [ ] 登录页可访问，管理员可登录
- [ ] 设置 → 系统自检 全绿
- [ ] 主机列表全部"已连接"
- [ ] 在 Agent 主机（当前为 OpenClaw）中发起一次高风险工具调用，管理端显示自动裁决结果；
      需要复核的调用出现在复核队列
- [ ] 会话审计能查到该事件，审计概览完整性校验通过
- [ ] 策略试运行能对指定主机/工具输出分层结果
- [ ] （如启用）邮件/飞书收到复核提醒；签名链接为 v2 兼容入口，可对遗留待审批完成一次免登录审批

## 5. 升级与备份

- 升级步骤：拉取新版本 → 备份数据库与外部锚 → `make migration-status` 检查漂移 → 重新 `make install && make build` →
  重启 Backend。启动时自动应用未执行的数据库迁移（`schema_migrations` 记账）。
- 备份对象：
  - PostgreSQL（`pg_dump` 全库）。
  - `backend/data/secrets/` 下的密钥文件（丢失将无法解密凭据、校验历史审计）。
  - `AGENTJUDGE_AUDIT_ANCHOR_FILE` 指向的签名链头（与数据库分开保存）。
- 密钥丢失不可恢复：凭据加密主密钥与审计 HMAC 密钥请按企业密码管理规范备份。

### 5.1 运行实例边界

当前版本只允许一个 Backend 运行实例。启动时会取得 PostgreSQL advisory lock；第二个
共享同一数据库的实例会立即拒绝启动，避免 WebSocket、DLP 会话状态和审批交付被拆到
不同进程。数据库中的审批状态支持单实例重启恢复，但当前版本不支持在 Backend 前放置
多实例负载均衡。升级时请做单实例停机切换。

### 5.2 审计保留与外部锚

保留删除不是启动副作用，必须由管理员显式执行：先查看
`GET /api/audit/retention?days=90`，再向 `POST /api/audit/retention/run` 提交
`{"days":90,"limit":1000,"confirm":"PURGE"}`。接口按批次删除，并为每个会话先写入
签名保留墓碑；没有配置 `AGENTJUDGE_AUDIT_ANCHOR_FILE` 时返回 503，拒绝删除。

`GET /api/audit/verify` 会同时校验行链、库内链头和外部最新链头/墓碑。普通文件系统上的
外部文件只能防数据库单点删除；要抵抗主机管理员篡改，应把路径挂载到 WORM、对象锁或
受独立权限控制的只追加存储，并单独备份。

### 5.3 指标采集

配置 `AGENTJUDGE_METRICS_TOKEN` 后，Prometheus 使用
`Authorization: Bearer <token>` 抓取 `/metrics`。指标只含调用、裁决、审批状态和连接状态
等低基数聚合，不暴露主机 ID、参数或审批理由；未配置时端点不可见（404）。

## 6. 常见问题

| 现象 | 排查 |
|---|---|
| 主机一直"连接中" | 确认 Backend 到 Agent Gateway 的网络；确认 Pointer 插件已加载、`/pointer` 端点存在 |
| 事件一直"研判中"然后自动拒绝 | Watcher 未配置或超时（自动研判上限 20s）→ 检查 Watcher 服务配置与诊断 |
| 测试连接报 socksio 缺失 | 运行 `uv sync`（已含 `httpx[socks]`）或按错误提示补装 |
| 登录后看不到数据 | 确认时间同步（自检页"时间偏移"）；确认数据库连接串指向正确库 |
| 想换 Logo/名称 | 前端 `frontend/src/assets/brand-logo.jpg` 与布局文案，见再开发文档 |

## 7. 网络与安全速查

- 对外仅暴露 HTTPS 443（Nginx）与 Backend 之间的回环连接。
- 不对公网暴露 PostgreSQL（5432）。
- 不把 `.env`、`backend/data/` 提交进代码仓库。
- Watcher API Key、SMTP 密码、飞书 Webhook 在管理端只显示掩码，数据库仅保存加密密文。
- 生产使用独立数据库账号、独立密钥文件，权限 0600。

## 8. 内网/离线部署提示

企业内网无法访问公网镜像源时：

- 在能联网的构建机执行 `make install && make build`，将 `backend/.venv`、
  `frontend/node_modules`、`frontend/dist`、`adapters/openclaw/node_modules` 一并打包进内网。
- Watcher 使用企业内网模型网关（`baseUrl` 指向内网 OpenAI 兼容/Anthropic 端点）。
- 审计导出与签名审批链接使用内网域名即可。
