# AgentJudge 部署指南

面向甲方运维，覆盖：部署架构、前置要求、本地开发、生产双副本（Docker）、
内网/离线部署、环境变量与多环境、宿主 Agent 接入（OpenClaw + Pointer）、
初始化与验收、备份与恢复、裸机 systemd 部署、故障速查。

所有命令与配置项均来自仓库实际文件，可与代码逐条核对。

## 1. 部署架构形态

- **一个 PostgreSQL**（事实源：裁决、审计链、规则、Skill 治理、凭据密文）
  + **两个后端副本**（primary/standby）。两个副本由 PostgreSQL advisory lock
  选举出唯一 active；standby 不连接 Pointer、不接收业务写入（HTTP 409
  `standby_instance`），接管前会重载配置并全量验证共享锚点。
- **宿主 Agent 集群**：每台宿主运行 OpenClaw + Pointer 插件。Backend 主动拨号
  连接宿主网关的 `/pointer` WebSocket 端点（`ws`/`wss`，Bearer token 认证）。
- 浏览器端 React 控制台由后端直接托管（`/` 与 `/assets/*`），生产上无需单独
  部署前端。

```
宿主 Agent(OpenClaw + Pointer)  ──WS /pointer──▶  backend primary(:3001)
                                                     │  PostgreSQL advisory lock
宿主 Agent(OpenClaw + Pointer)  ──WS /pointer──▶  backend standby(:3002)
                                                     │
                                            ┌────────┴────────┐
                                            │  PostgreSQL 16  │
                                            └─────────────────┘
```

## 2. 前置要求

| 用途 | 要求 |
|---|---|
| 镜像构建 / 双副本部署 | Docker（含 Compose v2） |
| 本地开发 | Python 3.12、uv、Node 22（以 `.node-version` 为准，fnm/mise 均可） |
| 宿主 Agent 侧 | OpenClaw 容器 + Pointer 插件（见 §7） |
| Watcher 模型 | 一个 LLM 端点（默认 DeepSeek；支持任意 OpenAI/Anthropic 兼容服务） |
| 审计链 | 外部追加锚点文件（强制项，见 §6） |

## 3. 本地开发

```bash
make install          # 后端 uv sync + 前端 npm install + 插件依赖
make pg-up            # 启动本地 PostgreSQL(postgres:16-alpine,loopback-only trust)
make admin-init       # 交互式创建初始管理员
make dev              # 后端 :3001 + 前端 Vite(代理 /api 与 /ws)
```

本地 PG 容器必须只暴露在 loopback（`127.0.0.1:5432`）；若端口映射超出了
loopback，`make pg-up` 会报错并要求重建，这是刻意为之的安全约束。

测试强制使用名称以 `_test` 结尾的独立数据库：

```bash
make test             # 全量(含慢速语料评估)
make test-fast        # 跳过 slow 标记
make redteam-scenarios && make redteam-release-dir-gate   # 红队发布证据(需模型 key)
```

常用管理入口：

```bash
make restart          # 重建前端 + 重启后端(读取根目录 .env),日志在 /tmp/agentjudge.log
make logs             # tail /tmp/agentjudge.log
make migration-status # 迁移漂移/待应用检查(部署门禁用,有 drift 返回非 0)
```

## 4. 生产双副本部署（Docker Compose）

仓库自带 `deploy/compose.yml`：`primary`（暴露 `127.0.0.1:3001`）与 `standby`
（暴露 `127.0.0.1:3002`）两个副本 + `postgres` 服务。

```bash
export AGENTJUDGE_DB_PASSWORD='...'                 # 必填,compose 强校验
export AGENTJUDGE_IMAGE='registry.example/agentjudge:<immutable-tag>'
docker compose -f deploy/compose.yml up -d
```

### 4.1 就绪判断

- 容器内置 `HEALTHCHECK` 用 `/health/live`（进程存活；standby 也保持 healthy）。
- **业务就绪判断必须用 `/health/ready`**：它同时检查数据库连通、审计链就绪、
  运行时是否持有监督权。active 副本返回 `200`，standby 返回 `503`。
- 负载均衡/服务发现只应把 `/health/ready=200` 的节点视为可接监督流量。

```bash
curl -fsS http://127.0.0.1:3001/health/ready   # primary(active)→ 200
curl -fsS http://127.0.0.1:3002/health/ready   # standby → 503(status: unavailable)
```

### 4.2 安全基线

容器以非 root（UID/GID 10001）、只读根文件系统（`read_only: true`）、
`cap_drop: ["ALL"]`、`no-new-privileges: true` 运行；`/tmp` 为 noexec tmpfs；
`agentjudge-state` 卷承载锚点与开发回退密钥。这些由 `deploy/compose.yml`
固定，不要为了省事放宽（CI 会校验这些约束）。

两个副本必须共享同一个 `agentjudge-state` 卷，使它们看到**同一个**追加锚点
文件和**同一份**开发回退 HMAC key。切勿为两个副本各自挂载不同的卷。

### 4.3 镜像构建

```bash
docker build -t agentjudge:latest .
```

多阶段构建：`node:22` 构建前端（`frontend/dist`）→ `python:3.12-slim` + uv
运行（内置 `postgresql-client`，供备份脚本使用）。构建产物即 `frontend/dist`
+ `backend/`。`make build` 提供一键前端构建（不含 Docker 打包）。

## 5. 内网 / 离线部署

构建与运行两个阶段的网络依赖分开处理：

| 阶段 | 依赖 | 离线方案 |
|---|---|---|
| 镜像构建 | npm registry、PyPI（uv） | 在可联网机器构建后 `docker save agentjudge:<tag> -o agentjudge.tar`，内网 `docker load`；或配置内网 npm/pip 私有源 + 缓存 |
| 镜像运行 | 无（容器自带全部依赖） | 无需网络 |
| Watcher 调用 | LLM API | 配置内网模型网关：模型服务页添加 provider（baseUrl 指向内网网关，openai/anthropic 双格式均支持），Watcher 关联该 provider |
| 插件安装 | `npm install --omit=peer`（仅 ws） | 预打包插件目录或内网 npm 缓存；`make install-pointer` 支持离线 node_modules 就绪的目录 |
| 告警通知 | SMTP / 飞书 | 内网 SMTP；飞书 webhook 需出口（或省略，仅靠监控轮询） |
| Vault（可选） | 内网 Vault | 内网地址配置，强制 HTTPS |

## 6. 环境变量与多环境

复制 [example/.env.example](../example/.env.example) 到根目录 `.env`（已被
gitignore），按环境（测试/预发/生产）各维护一份受保护的环境文件。核心三件套：

```dotenv
AGENTJUDGE_DB_DSN=postgresql://agentjudge:<password>@postgres:5432/agentjudge
AGENTJUDGE_AUDIT_ANCHOR_FILE=/var/lib/agentjudge/audit-anchor
AGENTJUDGE_AUDIT_HMAC_KEY_FILE=/run/secrets/agentjudge-audit-hmac
```

要点：

- **审计锚点是强制项**：必须是已存在父目录下的绝对路径，不存在旁路开关。
  生产建议放在独立受管存储（另卷 / WORM / 对象存储），与 PG 分离，并与备份
  分开复制。
- **HMAC key**：所有副本必须用同一个 key；用 Secret 管理器以只读文件挂载
  （`AGENTJUDGE_AUDIT_HMAC_KEY_FILE`），文件须已存在且 mode 0600。丢失或替换
  旧 key 会使历史审计链无法验证；轮换必须预先设计迁移方案，无方案时禁止轮换。
  本地开发可留空，由 AgentJudge 生成 `backend/data/secrets/audit.hmac.key`。
- **凭据主密钥**（可选）：`AGENTJUDGE_CREDENTIAL_MASTER_KEY_FILE` 指向信封加密
  主密钥文件（mode 0600）。留空时本地开发生成 `backend/data/secrets/credentials.master.key`。
- **Vault（可选）**：`AGENTJUDGE_VAULT_ADDR/TOKEN/PATH`，用于从外部 Secret
  解析 Watcher 凭据；强制 HTTPS，仅本机 loopback 可设
  `AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK=1`。Vault 配置异常会导致启动自检失败。
- **浏览器 Origin**：默认只允许精确同源（scheme+host+port）。跨域前端需用
  `AGENTJUDGE_TRUSTED_ORIGINS` 按逗号显式列出；只有部署在可信反向代理后才设
  `AGENTJUDGE_TRUST_PROXY_HEADERS=1`，且代理必须覆盖而非追加
  `X-Forwarded-Proto/Host`、终止 TLS、转发 WS upgrade。
- **metrics**：`AGENTJUDGE_METRICS_TOKEN` 为 `GET /metrics` 设置专用 Bearer
  token；留空则端点禁用（404）。不要复用管理员密码、会话 token 或审计 key。
- **初始管理员**：推荐交互式 `make admin-init`。无人值守首启可用
  `AGENTJUDGE_ADMIN_USERNAME` + `AGENTJUDGE_ADMIN_PASSWORD`（仅当数据库尚无
  管理员时导入一次）。
- 完整变量说明见 `.env.example` 内联注释（每个变量都有用途/约束）。

## 7. 宿主 Agent 接入（OpenClaw + Pointer）

正式安装（推荐）：

```bash
make install-pointer    # 同步插件到 ~/.openclaw/plugins/pointer 并安装依赖
# 重启 openclaw 容器使其重新加载插件;首次安装请核对 openclaw.json 配置
```

配置示例见 [example/openclaw.example.json](../example/openclaw.example.json)：

- `plugins.entries.pointer.config.authToken`：与 AgentJudge 后台注册主机时所用
  token 完全一致（Bearer 认证）。也支持 `POINTER_AUTH_TOKEN` 环境变量。
- `plugins.load.paths`：指向 `~/.openclaw/plugins/pointer`（正式安装）或仓库
  `adapters/openclaw`（开发）。
- 注册主机：AgentJudge 控制台 → 接入 → 主机，填写名称、`ws://<host>:<port>/pointer`
  地址与 token。地址支持显式 `ws://` / `wss://` 或裸 `host:port`（缺省补
  `ws://` 与路径 `/pointer`）；必须带端口，不能内嵌用户名密码，不能带 query/
  fragment。
- 若 Pointer 走 `wss://`：可配置 `AGENTJUDGE_POINTER_CA_FILE` 信任私有 CA，
  `AGENTJUDGE_POINTER_CLIENT_CERT_FILE` + `AGENTJUDGE_POINTER_CLIENT_KEY_FILE`
  启用 mTLS（两者必须同时配置）。
- Backend 是主动拨号方（`backend → host:/pointer`），连接断开后不会自动重试，
  需在控制台手动重连或等健康告警。

## 8. 初始化与验收

1. **迁移自动执行**：启动时 `migrate()` 应用 forward-only、checksum 保护的迁移；
   改动已应用的迁移会导致启动失败而非静默漂移。
2. **管理员**：首启无管理员时执行 `make admin-init`，或设
   `AGENTJUDGE_ADMIN_PASSWORD`（仅首次导入一次）。未初始化管理员时启动日志会
   给出提示。
3. **启动日志**会依次显示：Vault 自检、浏览器 Origin 自检、外部锚点状态、
   首次全量审计链校验结果、ready 汇总（hosts 数量 / watcher 状态 / DLP / 运行时角色）。
4. **验收清单**：
   - `/health/live=200`（双副本进程存活）；
   - active 副本 `/health/ready=200`，standby 返回 503；
   - 控制台 → 系统 → 运行状态：自检 10 项全绿
     （PostgreSQL / 监督运行权 / 时间偏移 / Watcher / Pointer / 协议版本 /
     复核积压 / 未确认裁决 / 审计完整性 / 审计锚点）；
   - 控制台注册一台宿主并确认状态为「已连接」；
   - 跑一次工具调用，事件台账出现 `approval_request` → `resolved`；
   - 备份 + 恢复演练通过（见 §9 备份与恢复）。

## 9. 备份与恢复

### 9.1 备份

```bash
ops/backup.sh /abs/path/to/backup_dir   # 参数必须为绝对目录路径
```

- 备份由 `backend/scripts/create_backup.py` 执行，产物包含 `.dump`、`.anchor`
  （审计锚点副本）、`.manifest.json`（清单）与 `.bundle.sha256`（校验和）。
- 备份目录需与数据库、锚点分开存放，至少保留双份异地副本。
- 备份恢复三要素必须一致：备份包、审计锚点副本、HMAC key。三者不一致时，
  审计链校验无法通过，属预期行为而非故障。

### 9.2 恢复演练

```bash
ops/restore-drill.sh BACKUP.dump 'postgresql://.../NAME_restore_test' \
    [--require-drill-fixture]
```

- 目标库名必须以 `_restore_test` 结尾，脚本会拒绝其他目标，防止误恢复生产。
- 流程：校验和验证 → `pg_restore`（`--clean --if-exists --no-owner --no-acl`）
  → 恢复后核验迁移历史与审计链完整性（`verify_restore.py`）。
- CI 已把恢复演练作为每次 push 的必过检查；生产升级/回滚前建议在隔离库跑一遍
  `ops/restore-drill.sh` 预演。

## 10. systemd（裸机部署）

[deploy/agentjudge.service](../deploy/agentjudge.service) 以 `agentjudge` 用户
运行，采用 `ProtectSystem=strict`、`NoNewPrivileges=true` 等硬化措施，只开放
`/var/lib/agentjudge` 写权限。环境变量放 `/etc/agentjudge/agentjudge.env`
（`EnvironmentFile`，且强制 `AGENTJUDGE_DATA_DIR=/var/lib/agentjudge`）：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agentjudge
```

裸机部署仍需一个 PostgreSQL 实例（见 `deploy/compose.yml` 中的 postgres 服务
作为参考）。单机直接跑 `backend/.venv/bin/python -m server`（默认 `:3001`）。

## 11. 故障速查

- 启动失败 `external anchor missing`：数据库审计链早于锚点配置，不是可自动修复
  状态；确认来源后走 `scripts/adopt_audit_anchor.py`（见 §12 更多故障排查）。
- standby 一直 503：检查 PG 连通、另一实例是否仍持有 advisory lock、接管日志中
  的锚点全量校验错误。
- `/health/live=200` 但 `/health/ready=503`：进程活着但不满足就绪条件，属正常
  standby/启动态；监控告警以 `/health/ready` 为准。
- 浏览器写请求或 WS 返回 403/4003：核对外部 scheme/host/port 与
  `AGENTJUDGE_TRUSTED_ORIGINS`，不要用宽泛域名白名单。

## 12. 更多故障排查

- `audit integrity verification failed`：保留现场，比较数据库、锚点与最近备份；
  只有确认是前锚点历史才能走显式 adoption
  （`backend/scripts/adopt_audit_anchor.py`）。
- Watcher 未配置：系统以 fail-closed 运行（一律 deny），启动日志会显示
  `watcher: not configured`；在控制台 → 系统 → Watcher 服务配置模型与凭据。
- Pointer 连接失败：`cluster` 日志显示 `failed to connect`，连接不会自动重试，
  在接入 → 主机的「已连接/未连接」状态手动重连，或检查 token 与地址是否一致。
- `/api/system/self-check` 自检项标红：按对应 detail（如时间偏移 >5s、复核
  积压 >20、未确认裁决）定位，具体见控制台运行状态页。
