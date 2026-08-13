# AgentJudge 部署指南

面向甲方运维,覆盖:生产双副本部署、单机/开发、内网与离线部署、初始化流程、
多环境管理。所有命令与配置项均来自仓库实际文件。

## 0. 架构形态

- **一个 PostgreSQL**(事实源)+ **两个后端副本**(primary/standby 由 PG advisory
  lock 选举,standby 不接收业务写入)→ **宿主 Agent 集群**(各跑 OpenClaw +
  Pointer 插件)。
- 生产推荐:数据库、HMAC key、外部锚点放到独立受管存储;两个副本看到**同一个**
  锚点文件,不能各自挂载副本。

## 1. 前置要求

- Docker(镜像构建与双副本部署)、Python 3.12、uv、Node 22(本地开发);
- 宿主 Agent 侧:OpenClaw 容器 + Pointer 插件(见 §6);
- Watcher 需要一个 LLM 端点(默认 DeepSeek,可换任意 OpenAI/Anthropic 兼容服务,
  见 `docs/sso.md` 模型服务节)。

## 2. 本地开发

```bash
make install          # 后端 uv sync + 前端 npm install + 插件依赖
make pg-up            # 启动本地 PostgreSQL(postgres:16-alpine,loopback trust)
make admin-init       # 交互式创建初始管理员
make dev              # 后端 :3001 + 前端 Vite(代理 /api 与 /ws)
```

测试(强制 `_test` 库):

```bash
make test             # 全量
make test-fast        # 跳过 slow
make redteam-scenarios && make redteam-release-dir-gate   # 红队发布证据(需模型 key)
```

## 3. 生产双副本(Docker)

```bash
export AGENTJUDGE_DB_PASSWORD='...'          # 必填(compose 强校验)
export AGENTJUDGE_IMAGE='registry.example/agentjudge:<immutable-tag>'
docker compose -f deploy/compose.yml up -d
curl -f http://127.0.0.1:3001/health/ready || \
  curl -f http://127.0.0.1:3002/health/ready
```

- primary 暴露 `127.0.0.1:3001`,standby `127.0.0.1:3002`;负载均衡只把
  `/health/ready=200` 的节点视为可接监督流量。
- 容器以 UID/GID 10001、只读根文件系统、`cap_drop: ALL`、
  `no-new-privileges` 运行;`agentjudge-state` 卷承载锚点与开发回退 key。
- 容器内置 healthcheck 用 `/health/live`(standby 保持 healthy);业务就绪判断
  必须用 `/health/ready`。

### 镜像构建

```bash
docker build -t agentjudge:latest .
# 多阶段:node:22 构建前端 → python:3.12-slim + uv 运行(内置 postgresql-client)
```

构建产物即 `frontend/dist` + `backend/`;`make build` 提供一键流程。

## 4. 内网/离线部署

构建与运行两个阶段的网络依赖分开处理:

| 阶段 | 依赖 | 离线方案 |
|---|---|---|
| 镜像构建 | npm registry、PyPI(uv) | 在可联网机器构建后导出:`docker save agentjudge:<tag> -o agentjudge.tar`,内网 `docker load`;或内网镜像仓库(npm/pip 私有源 + 缓存) |
| 镜像运行 | 无(容器自带全部依赖) | 无需网络 |
| Watcher 调用 | LLM API | 配置内网模型网关:模型服务页添加 provider(baseUrl 指向内网网关,openai/anthropic 双格式均支持),Watcher 关联该 provider |
| 插件安装 | `npm install --omit=peer`(ws) | 预打包插件目录或内网 npm 缓存;`make install-pointer` 支持离线 node_modules 就绪的目录 |
| 告警通知 | SMTP/飞书 | 内网 SMTP;飞书 webhook 需出口(或省略,仅靠监控轮询) |
| Vault(可选) | 内网 Vault | 内网地址配置,强制 HTTPS(私有 CA 可加 `AGENTJUDGE_POINTER_CA_FILE` 同类信任) |

## 5. 环境变量与多环境

复制 [example/.env.example](../example/.env.example),按环境(测试/预发/生产)各维护
一份受保护环境文件。核心三件套:

```dotenv
AGENTJUDGE_DB_DSN=postgresql://agentjudge:...@postgres:5432/agentjudge
AGENTJUDGE_AUDIT_ANCHOR_FILE=/var/lib/agentjudge/audit-anchor
AGENTJUDGE_AUDIT_HMAC_KEY_FILE=/run/secrets/agentjudge-audit-hmac
```

要点:

- 锚点必须是已存在父目录下的绝对路径;生产建议放独立存储(另卷/WORM),与 PG
  分开,与备份分开复制。
- HMAC key:所有副本同一 key;用 Secret 管理器只读挂载;轮换必须先设计迁移
  (无迁移方案时禁止轮换)。
- Vault(可选):`AGENTJUDGE_VAULT_ADDR/TOKEN/PATH`,强制 HTTPS;本地仅 loopback
  可 `AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK=1`。
- 跨域(如需前端与后端分离):`AGENTJUDGE_TRUSTED_ORIGINS` 显式列出;仅在可信
  反向代理后设 `AGENTJUDGE_TRUST_PROXY_HEADERS=1`,代理必须覆盖而非追加
  `X-Forwarded-Proto/Host`、终止 TLS、转发 WS upgrade。
- 完整变量说明见 `.env.example` 内联注释(每个变量都有用途/约束)。

## 6. 宿主 Agent 接入(OpenClaw + Pointer)

正式安装(推荐):

```bash
make install-pointer    # 同步插件到 ~/.openclaw/plugins/pointer 并装依赖
# 重启 openclaw 容器后,在 openclaw.json 配置 plugins.entries.pointer
```

配置示例见 [example/openclaw.example.json](../example/openclaw.example.json):

- `plugins.entries.pointer.config.authToken` = AgentJudge 后台注册主机时的 token
  (Bearer 认证,必须一致);
- `plugins.load.paths` 指向 `~/.openclaw/plugins/pointer`(正式)或仓库
  `adapters/openclaw`(开发);
- 注册主机:AgentJudge 控制台 → 接入 → 主机,填写名称、`ws://host:port/pointer`
  地址与 token(地址支持 `ws(s)://` 或裸 `host:port`)。

## 7. 初始化与验收

1. 迁移自动执行(forward-only + checksum;改已应用迁移 → 启动失败)。
2. 首启无管理员时执行 `make admin-init` 或设 `AGENTJUDGE_ADMIN_PASSWORD`(仅首次
   导入一次)。
3. 启动日志会显示:Vault 自检、浏览器 Origin、外部锚点、首次全量审计链校验结果。
4. 验收清单:
   - `/health/live=200`(双副本);active 的 `/health/ready=200`,standby 503;
   - 系统 → 运行状态 自检 10 项全绿;
   - 控制台注册一台宿主并确认"已连接";
   - 跑一次工具调用,事件台账出现 approval_request → resolved;
   - 备份 + 恢复演练通过(见 `docs/operations.md` §6)。

## 8. systemd(裸机部署)

[deploy/agentjudge.service](../deploy/agentjudge.service) 以 `agentjudge` 用户运行,
`ProtectSystem=strict`;环境放 `/etc/agentjudge/agentjudge.env`,只开放
`/var/lib/agentjudge` 写权限:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agentjudge
```

## 9. 故障速查

- 启动失败 `external anchor missing`:数据库链早于锚点配置,不是可自动修复状态;
  确认来源后走 `scripts/adopt_audit_anchor.py`(见 `docs/operations.md` §8)。
- standby 一直 503:检查 PG 连通、另一实例是否仍持 advisory lock、接管日志中的
  锚点全量校验错误。
- 更多场景见 `docs/operations.md` 故障排查节。
