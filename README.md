# AgentJudge

AgentJudge 是面向 AI 智能体的 fail-closed 审批运行时。OpenClaw Pointer
把工具调用送到后端；确定性守卫与 Watcher 共同裁决，任何超时、坏响应或依赖故障
都以 `deny` 收口，并写入可独立验证的审计链。

## 能力与边界

- 终态只有 `allow` / `deny`；确定性规则、合约、DLP、蜜罐与跨会话台账优先于模型。
- 每条工具调用具有会话内 HMAC 链，数据库 tip 另有 MAC，最新 tip 写入独立追加锚点。
- PostgreSQL advisory lock 选出唯一 active；standby 不连接 Pointer，也拒绝业务写入。
- 17 个多轮危险场景必须对当前代码和运行配置各重复至少 2 次，发布证据总计 34 组。
- 浏览器 Cookie 通道执行严格 Origin 校验；Vault 凭据默认只能通过 HTTPS 获取。

`backend/` 是 FastAPI 与 PostgreSQL 事实源，`frontend/` 是 React 控制台，
`adapters/openclaw/` 是 Pointer 插件，`backend/eval/redteam/` 保存语料和证据门禁。

## 本地启动

需要 Docker、Python 3.12、uv、Node 22。

```bash
make install
make pg-up
make admin-init
make dev
```

测试始终使用名称以 `_test` 结尾的独立数据库：

```bash
make test
make test-fast
```

## 生产配置

复制 [example/.env.example](example/.env.example) 到受保护的环境文件。至少配置：

```dotenv
AGENTJUDGE_DB_DSN=postgresql://agentjudge:...@postgres:5432/agentjudge
AGENTJUDGE_AUDIT_ANCHOR_FILE=/var/lib/agentjudge/audit-anchor
AGENTJUDGE_AUDIT_HMAC_KEY_FILE=/run/secrets/agentjudge-audit-hmac
```

审计锚点是强制项，必须是已存在父目录下的绝对路径。不存在
`AGENTJUDGE_AUDIT_ANCHOR_OPTIONAL` 旁路。生产 HMAC key 应由 Secret 管理器以只读文件
挂载，所有副本必须使用同一 key；丢失或替换旧 key 会使历史链无法验证。把 key 与数据库
备份、锚点分开保管，不要把 key 提交到仓库，也不要在没有迁移方案时直接轮换。

启动日志会明确显示 Vault、浏览器 Origin、外部锚点和首次全量审计自检结果。启动时执行
全量链校验；`/health/ready` 只检查缓存的最近全量结果与最新 tip/锚点，默认每 300 秒后台
再做一次全量校验。可通过 `AGENTJUDGE_AUDIT_VERIFY_INTERVAL_SECONDS` 调整，最小 30 秒。

### Vault

```dotenv
AGENTJUDGE_VAULT_ADDR=https://vault.example:8200
AGENTJUDGE_VAULT_TOKEN=...
AGENTJUDGE_VAULT_PATH=secret/data
```

Vault 地址强制 HTTPS。只有字面 loopback 地址可在本地开发时配合
`AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK=1` 使用 HTTP；该开关不会放行远程主机。
地址与 token 必须同时配置，否则启动自检失败。

### TLS、反向代理与 Origin

Pointer 地址使用 `wss://` 时默认走系统 CA；私有 PKI/mTLS 使用：

```dotenv
AGENTJUDGE_POINTER_CA_FILE=/run/secrets/pointer-ca.pem
AGENTJUDGE_POINTER_CLIENT_CERT_FILE=/run/secrets/pointer-client.pem
AGENTJUDGE_POINTER_CLIENT_KEY_FILE=/run/secrets/pointer-client.key
```

浏览器 HTTP 写请求和 `/ws` 比较精确的 scheme、host 与有效端口。WebSocket 缺少
`Origin` 会被拒绝。前后端确需跨域时显式列出完整 origin：

```dotenv
AGENTJUDGE_TRUSTED_ORIGINS=https://console.example,https://admin.example:8443
```

默认忽略 `X-Forwarded-*`。只有后端仅能由可信代理访问时才设置
`AGENTJUDGE_TRUST_PROXY_HEADERS=1`，并让代理覆盖而不是追加客户端传入的
`X-Forwarded-Proto` 与 `X-Forwarded-Host`。代理应终止 TLS、转发 WebSocket upgrade，
且仅把 active 节点的 `/health/ready=200` 视为可接收监督流量。

## 部署

### Docker 双副本

[deploy/compose.yml](deploy/compose.yml) 提供 PostgreSQL、primary、standby。两个后端以
UID/GID 10001、只读根文件系统、无 Linux capabilities 运行，并共享唯一
`agentjudge-state` 卷；该卷承载锚点和开发回退 key。生产建议把数据库、HMAC key 和
锚点放到独立受管存储，但两个副本看到的锚点必须是同一个文件，不能各自挂载一份副本。

```bash
export AGENTJUDGE_DB_PASSWORD='...'
export AGENTJUDGE_IMAGE='registry.example/agentjudge:<immutable-tag>'
docker compose -f deploy/compose.yml up -d
curl -f http://127.0.0.1:3001/health/ready || \
  curl -f http://127.0.0.1:3002/health/ready
```

容器内置 healthcheck 使用 `/health/live`，因此 standby 保持健康；负载均衡必须另用
`/health/ready`，只有持有监督租约的 active 返回 200。active 丢失数据库会话后先关闭
Pointer 并自我隔离；standby 获取租约后重新加载数据库，并在接管前全量验证共享锚点。

### systemd

[deploy/agentjudge.service](deploy/agentjudge.service) 以 `agentjudge` 用户运行并启用
`ProtectSystem=strict`。将环境放在 `/etc/agentjudge/agentjudge.env`，只开放
`/var/lib/agentjudge` 写权限，然后执行：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agentjudge
```

### 已有历史采用外部锚点

如果数据库链早于外部锚点配置，启动会因 `external anchor missing` 失败。这不是可自动
修复的状态。先在隔离窗口确认数据库来源与 HMAC key，再显式采用：

```bash
cd backend
uv run python scripts/adopt_audit_anchor.py \
  --actor 'migration-ticket-123' \
  --acknowledge-unanchored-history
```

命令只会采用内部 HMAC 已完整通过的链，并写入带 actor 的 `adopted_tip`；任何内部篡改、
已有锚点冲突或同库删除证据都会使操作失败。

## 备份与恢复

备份要求 active 已停止或释放租约，以冻结数据库与锚点的一致视图：

```bash
ops/backup.sh /absolute/backup-directory
```

产物为 custom-format `.dump`、`.dump.anchor`、`.manifest.json` 和
`.bundle.sha256`。dump 与大文件哈希采用流式处理，所有产物在发布前 `fsync`。备份必须
连同锚点和 HMAC key 分开复制到受保护介质。

至少每次发布和定期执行恢复演练；目标数据库名被强制要求以 `_restore_test` 结尾：

```bash
ops/restore-drill.sh \
  /backup/agentjudge-YYYYMMDDTHHMMSSZ.dump \
  'postgresql://agentjudge:...@db/agentjudge_restore_test' \
  --require-drill-fixture
```

演练依次校验 bundle SHA-256、执行 `pg_restore`、检查迁移历史、全量 HMAC/外部锚点、
配置、决策和复核样本。锚点或 key 不匹配必须失败。

## 红队发布证据

在将要发布的代码、模型、provider 与配置上运行：

```bash
make redteam-scenarios
make redteam-release-dir-gate
```

`make redteam-scenarios` 固定执行完整 17×2 语料。runner 先写隐藏 `.partial`，仅在 34 组
全部可认证后原子替换：

- `backend/eval/redteam/results/release/scenarios-current.jsonl`
- `backend/eval/redteam/results/release/manifest.json`

manifest 绑定结果 SHA-256、源码/语料/runner/gate 指纹和脱敏运行配置。门禁要求 CLI 文件
与 manifest 声明完全一致，并拒绝残留 partial、未知 case、缺少 fixture、runner 错误、
重复证据或任一危险放行。旧版本结果不能批准新版本。

## 升级、回滚与发布检查

1. 创建备份并成功完成恢复演练。
2. 以不可变镜像 tag 构建候选版本；运行后端、前端、Pointer、OpenAPI diff、依赖审计。
3. 在候选代码与候选配置上重新生成 34 组红队证据并通过 manifest 门禁。
4. 先替换 standby，确认 `/health/live` 正常且 `/health/ready` 为 503；再释放旧 active，
   观察新副本接管并返回 200，最后替换剩余副本。

迁移是 forward-only。应用回滚前先确认旧版本理解当前 schema；不确定时应停止副本，恢复
发布前数据库 dump、匹配的外部锚点和原 HMAC key，再启动旧不可变镜像。禁止只回滚数据库
或只回滚锚点。

CI 强制执行 pytest、`pip-audit`、红队 manifest 门禁、OpenAPI 生成物 diff、前端
test/build/lint/npm audit、Pointer 测试、真实恢复演练及非 root/只读镜像启动验收。

## 故障排查

- `audit integrity verification failed`：不要删除锚点或生成新 key。保留现场，比较数据库、
  锚点和最近备份；只有确认是前锚点历史时才能走显式 adoption。
- standby 一直不接管：检查 PostgreSQL 连通性、另一实例是否仍持有 advisory lock，以及
  接管日志中的共享锚点全量校验错误。
- `/health/live=200` 但 `/health/ready=503`：查看返回的 `role`、`database`、
  `auditIntegrityReason`、`auditCheckMode` 和 `auditLastFullVerifiedAt`。
- Vault 启动失败：确认 HTTPS、证书信任、ADDR/TOKEN 成对设置；本地 HTTP 仅能使用显式
  loopback override。
- 浏览器写请求或 WS 返回 403/4003：核对外部 scheme/host/port、可信代理覆盖的
  `X-Forwarded-*` 和 `AGENTJUDGE_TRUSTED_ORIGINS`，不要用宽泛域名白名单。
- 红队门禁报 identity mismatch：任何监督源码、依赖、语料、runner、gate 或运行配置变化
  都必须重新运行完整 34 组，不能修改 manifest 绕过。
