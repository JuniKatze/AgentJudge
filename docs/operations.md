# AgentJudge 运维手册（甲方运维）

本文面向甲方运维，覆盖部署形态、健康检查、监控、通知、备份恢复、升级回滚与故障排查。
所有端点、命令、环境变量、阈值均从当前代码核实（`backend/server.py`、`backend/systemcheck.py`、
`backend/runtime/*`、`backend/adapters/*`、`backend/transport/*`、`backend/audit/*`、`backend/scripts/*`、`ops/*.sh`、`deploy/*`）。
系统架构与组件说明见 [architecture.md](architecture.md)，项目总览见 [../README.md](../README.md)。

> 安全基调：系统是 fail-closed 的监督运行时。进程活着不等于安全，必须满足
> **恰好一个副本 `role=active`、数据库就绪、审计链完整、Pointer 在线可达**。

---

## 1. 部署形态

### 1.1 组件与端口

- **Backend 副本**：至少 2 个完全相同（同一镜像）的副本对同一 PostgreSQL。活动节点持有监督权，待命节点只读。
- **PostgreSQL 16**：唯一事实来源（配置、主机注册、规则、审计、审批状态、复核队列）。
- **外部审计锚点**：独立于数据库卷的追加式文件（详见 §7.5），两个副本共享同一份锚点与同一把 HMAC key（见 `deploy/compose.yml` 注释）。

官方容器化方式（`deploy/compose.yml`）：

| 服务 | 监听 | 说明 |
|---|---|---|
| `postgres` | 集群内 | `postgres:16-alpine`，healthcheck `pg_isready` |
| `primary` | `127.0.0.1:3001` | 活动副本候选 |
| `standby` | `127.0.0.1:3002` | 待命副本候选 |

两个副本均以 `user=10001:10001`、`read_only: true`、`cap_drop: ["ALL"]`、
`no-new-privileges` 运行，`/tmp` 为 `noexec` 的 tmpfs；共享卷 `agentjudge-state:/var/lib/agentjudge`
（存放锚点与本地生成的 key）。端口只绑回环，前端/负载均衡从宿主机访问。

非容器化（`deploy/agentjudge.service`，systemd）：`WorkingDirectory=/opt/agentjudge/backend`，
`EnvironmentFile=/etc/agentjudge/agentjudge.env`，`python -m server` 默认监听 `localhost:3001`
（`backend/server.py` 的 `PORT = 3001`）。镜像 `Dockerfile` 用 uvicorn 启动：
`python -m uvicorn server:app --host 0.0.0.0 --port 3001`，容器 HEALTHCHECK 每 30s 探 `/health/live`。

**接入负载均衡的要求**：流量只应进入 `role=active` 的节点。用 `/health/ready` 判定——
200 才进流量，503 摘除（详见 §3）。待命节点对非 GET/HEAD/OPTIONS 的 `/api/*` 写请求返回
`409 {"detail": "...待命节点...", "code": "standby_instance"}`（`/api/auth/*` 除外，`backend/server.py` 的 `active_runtime_write_fence` 中间件）。

### 1.2 环境变量清单（均已从代码核实）

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `AGENTJUDGE_DB_DSN` | 是 | — | 优先于 `AGENTJUDGE_DB_HOST/PORT/NAME/USER/PASS` 拆分形式（`backend/store/pg.py`） |
| `AGENTJUDGE_DB_PASSWORD` | 是（compose） | — | compose 内联 DSN 使用；compose 未设则启动失败 |
| `AGENTJUDGE_AUDIT_ANCHOR_FILE` | 是 | 镜像内 `/var/lib/agentjudge/audit-anchor` | 必须绝对路径；父目录必须已存在；必须是常规文件且非符号链接；启动时缺失直接报错退出（`backend/audit/store.py`、`audit/anchor.py`） |
| `AGENTJUDGE_AUDIT_HMAC_KEY_FILE` | 可选 | — | 外部托管的 HMAC key 文件；**必须已存在**，相对路径按 `backend/` 解析 |
| `AGENTJUDGE_AUDIT_HMAC_KEY` / `SUPERVISION_AUDIT_HMAC_KEY`（旧名） | 可选 | — | 直接以环境变量给 key；优先于 key 文件 |
| `AGENTJUDGE_DATA_DIR` | 可选 | `backend/data` | 未显式给 key 时，开发回退 key 生成于 `<DATA_DIR>/secrets/audit.hmac.key`（0600，owner-only） |
| `AGENTJUDGE_ADMIN_PASSWORD` | 可选 | — | 首次启动引导管理员（用户名 `AGENTJUDGE_ADMIN_USERNAME`，默认 `admin`）；已初始化后无效（`setting/auth.py`） |
| `AGENTJUDGE_TRUSTED_ORIGINS` | 可选 | 空 | 逗号分隔信任源（`https://console.example:8443,https://admin.example`）；非法条目导致**启动失败** |
| `AGENTJUDGE_TRUST_PROXY_HEADERS` | 可选 | 关闭 | `1/true/yes/on` 时信任 `x-forwarded-proto` / `x-forwarded-host` |
| `AGENTJUDGE_METRICS_TOKEN` | 可选 | — | `/metrics` Bearer token；**未配置时 `/metrics` 返回 404（隐藏存在性）** |
| `AGENTJUDGE_HEALTH_CHECK_INTERVAL_S` | 可选 | 60 | Pointer 健康监视器轮询秒（最小 5） |
| `AGENTJUDGE_HEALTH_ALERT_AFTER_S` | 可选 | 120 | 全部离线持续多久后首次告警 |
| `AGENTJUDGE_HEALTH_REALERT_EVERY_S` | 可选 | 3600 | 持续离线时重复告警间隔 |
| `AGENTJUDGE_AUDIT_RETENTION_DAYS` | 可选 | 90 | 保留期建议窗口（见 §7.6） |
| `AGENTJUDGE_AUDIT_VERIFY_INTERVAL_SECONDS` | 可选 | 300 | 后台全量审计校验间隔（最小 30） |
| `AGENTJUDGE_VAULT_ADDR` / `AGENTJUDGE_VAULT_TOKEN` / `AGENTJUDGE_VAULT_PATH` | 可选 | 路径 `secret/data` | 外部密钥适配（KV v2）；必须同时设置，必须 HTTPS（`AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK` 仅限回环开发） |
| `AGENTJUDGE_POINTER_CA_FILE` / `AGENTJUDGE_POINTER_CLIENT_CERT_FILE` / `AGENTJUDGE_POINTER_CLIENT_KEY_FILE` | 可选 | — | Pointer `wss://` 的 mTLS；证书与 key 必须同时给（`transport/cluster.py`） |
| `AGENTJUDGE_PG_DUMP_CONTAINER` | 可选 | — | 容器化 PostgreSQL 时备份/恢复走 `docker exec`（见 §7） |
| `AGENTJUDGE_COOKIE_SECURE` | 可选 | HTTPS 时自动 | 会话 Cookie `Secure` 标记 |

### 1.3 首次启动

1. 设置 `AGENTJUDGE_DB_DSN` 与 `AGENTJUDGE_AUDIT_ANCHOR_FILE`（空库会自动迁移建表）。
2. 启动任一副本；启动序列（`backend/server.py` lifespan）：
   - Vault 自检（配置了就必须通过，否则启动失败）；
   - 浏览器来源配置自检（非法 `AGENTJUDGE_TRUSTED_ORIGINS` 启动失败）；
   - `store.migrations.migrate()` 应用 forward-only 迁移（含 checksum 校验，见 §8.2）；
   - 凭据迁移、管理员引导（`AGENTJUDGE_ADMIN_PASSWORD` 或 `make admin-init`）；
   - `audit.verify_integrity()` **全量审计完整性校验，失败则启动失败**；
   - 领导权选举、审计完整性后台监视器、Pointer 健康监视器启动。
3. 校验：`curl -s localhost:3001/health/ready` 应返回 200 且 `"role":"active"`（第一个副本）；第二个副本应返回 503 且 `"role":"standby"`。

---

## 2. 系统自检：GET /api/system/self-check

- 位置：`backend/api/runtime.py` → `systemcheck.run_self_check()`；需登录（任意已登录用户，非仅管理员）。
- 响应：`checked_at`（UTC ISO）、`summary: {ok, warn, fail}`、`checks[]`（每项含 `key/name/status/detail`，`status ∈ ok|warn|fail`，另附该项专属字段）。
- 纯诊断，不修改状态。共 **10 项**，全部并行执行：

| key | name | ok 条件 | warn / fail 条件（代码内阈值） |
|---|---|---|---|
| `postgresql` | PostgreSQL | `SELECT 1` 返回 1 | 连接失败 → fail（detail 截断 200 字符）；附 `latency_ms` |
| `runtime_ownership` | 监督运行权 | `leadership.status()["supervisionActive"]` 为真 → ok，`active=true, role="active"` | 未初始化 → fail；待命 → warn（`active=false, role=…`，附 `error`） |
| `time_skew` | 时间偏移 | Backend 与 PG `NOW()` 偏差 ≤ **5.0s**（`_CLOCK_SKEW_WARN_SECONDS`） | >5s → warn；无法比较 → fail；附 `offset_s` |
| `watcher` | Watcher | 启用且已配置 API Key；附 `model` | 停用 → warn（"调用将安全阻断并进入严重复核"）；未配 Key → warn（同样 fail-closed） |
| `pointer` | Pointer | 已启用主机中至少 1 台 `host_status == "connected"`；附 `hosts_total/connected` | 无已启用主机 → warn；全离线 → fail（"事件无法送达"） |
| `protocol_version` | 协议版本 | 全部在线主机已实际观察到 `protocolVersion == 1` | 观察到非 v1 → fail（"不兼容 Pointer 协议"）；在线但无消息 → warn；无在线主机 → warn；附 `verified/unverified/incompatible` |
| `review_backlog` | 复核积压 | 待复核 ≤ **20 条**（`_REVIEW_BACKLOG_WARN`）且最旧等待 ≤ **900s**（`_REVIEW_AGE_WARN_SECONDS`） | 超阈值 → warn；附 `pending` 与最旧等待秒数 |
| `unconfirmed_decisions` | 未确认裁决 | 无 `state=decided` 且 `delivery_status ∈ {"", "unconfirmed"}` 的记录 | 存在未收到 Pointer 回执的裁决 → warn；附 `count` |
| `audit_integrity` | 审计完整性 | `audit.verify_readiness()` 返回 `ok`；附 `total/check_mode/last_full_verified_at` | 链断裂 → fail（"第 N 处链断裂"）；校验异常 → fail |
| `audit_anchor` | 审计外部锚定 | `audit.external_anchor_configured` 为真 | 未配置 → warn（"整库删除无法独立证明"） |

**运维使用**：接入监控（如每 5 分钟探一次）；`fail` 项按 §9 处置；`warn` 中 `time_skew`、`review_backlog`、`audit_anchor` 为最常见需治理项。前端「运行状态」页与此端点同源。

---

## 3. 健康检查三态

端点定义在 `backend/server.py`（均 `include_in_schema=False`，不在 OpenAPI 中）。

### 3.1 GET /health/live

仅探活进程，不查依赖：恒返回 `200 {"status":"ok"}`。用于容器 HEALTHCHECK / 负载均衡兜底探活。

### 3.2 GET /health/ready

就绪判定 = **数据库可用 ∧ 审计完整性通过 ∧ 持有监督权**（三条件缺一不可）：

| 字段 | 类型 | 含义 |
|---|---|---|
| `status` | string | `ready`（200）/ `unavailable`（503） |
| `role` | string | `active` / `candidate` / `standby`（启动未完成时为 `starting`） |
| `supervisionActive` | bool | 是否持有 Pointer 监督权（`active` 且未被 fence） |
| `database` | string | `ok` / `unavailable` |
| `auditIntegrity` | string | `ok` / `invalid` |
| `auditIntegrityReason` | string? | 完整性失败原因（如 "external anchor latest event changed since full verification"） |
| `auditCheckMode` | string? | `full` / `lightweight` / `cached-during-audit-write`（见下） |
| `auditLastFullVerifiedAt` | string? | 最近一次全量校验时间（UTC ISO） |
| `externalAuditAnchor` | bool | 外部锚点是否已配置 |
| `error` | string? | 领导权最近错误（如 `another instance owns Pointer supervision`） |

`auditCheckMode` 语义（`backend/audit/store.py` `verify_readiness`）：常规为 `lightweight`（校验最新 DB tip 与锚点尾匹配）；审计写入持有协调锁时返回最近一次全量结果 `cached-during-audit-write`（不观测半提交对）；启动/后台全量校验失败则直接返回 `full` 的失败结果。

### 3.3 三态接入建议

| 状态 | HTTP | 负载均衡动作 |
|---|---|---|
| active 且依赖全好 | 200 | 放行流量 |
| standby / candidate | 503（`role=standby`） | 摘除，不转发 |
| 依赖异常（DB 断、审计失败、失租 fence） | 503 | 摘除并告警 |

监控建议（与旧版运维文档一致的治理目标，非代码强制）：**任何时刻恰好一个副本返回 200**；
若 10s 以上无副本就绪、或观察到超过一个副本 `supervisionActive=true`，立即告警并走 §9.2 排查。

---

## 4. active/standby 接管机制

实现：`backend/runtime/leadership.py` + `backend/store/pg.py` 的 `RuntimeLease`。

### 4.1 选举与租约

- 单写者栅栏 = PostgreSQL 会话级 advisory lock：`SELECT pg_try_advisory_lock(hashtextextended('agentjudge:pointer-runtime', 0))`。锁绑在**数据库会话**上；会话断开锁自动释放（防僵尸）。
- 监视循环每 `poll_interval = 1.0s` 执行一次 `reconcile_once()`。
- 抢夺时序：新候选抢到锁后先进入 `role=candidate`，等待 `takeover_grace = 2.5s` 的 fencing 宽限（仅当它曾观察到别人持有时），宽限结束才 `_activate()`。
- 检测到失租的**同一轮**内绝不立刻重抢（代码注释：留出可见的 fenced/standby 边沿，给其他副本公平接管机会）。

### 4.2 失租处理顺序（`_demote`）

先 fence 再释放，顺序不可颠倒：
1. `self._fenced = True`——立即拒绝所有 HTTP 监督写（中间件看到 `not leadership.active`）；
2. `cluster.stop_all()`——关闭全部 Pointer 连接并取消在途消息处理器；
3. 发布 `role=standby`；
4. `lease.release()` 释放数据库锁（若会话已断则跳过，锁随会话自动释放）。

### 4.3 standby 接管前置条件（`_activate_runtime`，`backend/server.py`）

接管前**必须重载数据库真相 + 全量验锚点**，任一步失败则接管失败并保持待命：
1. 若 `activation_count > 0`（即这是一次真正的接管而非首次启动）：`audit.verify_integrity()` 全量校验，失败抛错 "audit integrity verification failed before runtime takeover"；
2. `config_store.reload()` / `registry.reload()` / `rules_store.reload()`——配置、主机、规则全部从 PG 重读；
3. 重取每台主机 token（凭据库 `agent_token:{host_id}`，见 `api/hosts.py host_token_credential`）、Watcher key（凭据库 → Vault 兜底）、SMTP 密码与飞书 webhook；
4. 重解析模型服务（provider）、重配 Watcher/Policy/DLP；
5. 只有全部成功后才 `cluster.start(host)` 逐个拨号 Pointer。

### 4.4 对运维的要求

- 主备共享**同一份**锚点文件与**同一把** HMAC key（compose 的 `agentjudge-state` 卷即为此设计）。
- 备份/演练/维护前如需独占，先停掉 active 副本（`create_backup.py`、`adopt_audit_anchor.py` 用同一把 `RuntimeLease` 互斥，active 运行时会拒绝执行）。
- 观测领导权状态：`/health/ready` 的 `role/error`，或自检项 `runtime_ownership`。

---

## 5. 监控

### 5.1 GET /metrics（Prometheus 文本格式）

- 实现：`backend/server.py` + `backend/api/metrics.py`。
- 认证：`Authorization: Bearer $AGENTJUDGE_METRICS_TOKEN`；未配置 token 时返回 **404**（隐藏存在性）；token 错误返回 401。内容类型 `text/plain; version=0.0.4`。
- 指标均为低基数聚合（实时查库/内存计数，无长窗口）。

| 指标 | 类型 | 含义 | 来源 |
|---|---|---|---|
| `agentjudge_tool_calls_total` | counter | 审计日志中的受监督工具调用总数 | `audit.stats()` |
| `agentjudge_decisions_total{action="allow"|"deny"|"escalate"}` | counter | 最终裁决按动作统计（escalate = 人工处置，见 `audit/queries_pg.py` 的 `_AUTOMATED_DECIDERS` 补集） | `audit.stats()` |
| `agentjudge_audit_sessions` | gauge | 当前审计会话行数 | `audit.stats()` |
| `agentjudge_approvals{state="…"}` | gauge | 审批协议记录按状态（如 `closed`/`decided`/`received` 等） | `approval_store.state_counts()` |
| `agentjudge_pointer_hosts{status="connected"|"disconnected"|"failed"|"connecting"|"unknown"}` | gauge | Pointer 主机按连接状态计数 | `cluster.host_status` |
| `agentjudge_watcher_outcomes_total{outcome="…"}` | counter | Watcher 诊断按 outcome | 持久化诊断表汇总（`audit.watcher_diagnostics_summary()`） |
| `agentjudge_watcher_latency_ms` | gauge | Watcher 平均延迟（仅均值 >0 时输出） | 同上 |

**告警建议**（指标语义之上）：`agentjudge_pointer_hosts{status="connected"}` 为 0（持续 ≥120s，与内置告警一致）；`agentjudge_decisions_total{action="deny"}` 异常激增（规则风暴）；`agentjudge_watcher_latency_ms` 持续走高；`agentjudge_audit_sessions` 不随业务增长（审计停写）。

### 5.2 Pointer 离线告警（`backend/runtime/health_alerts.py`）

`PointerHealthMonitor` 周期轮询（`AGENTJUDGE_HEALTH_CHECK_INTERVAL_S`，默认 60s）：
- **全离线持续 `AGENTJUDGE_HEALTH_ALERT_AFTER_S`（默认 120s）** 触发首条告警（短闪断不刷屏），之后每 `AGENTJUDGE_HEALTH_REALERT_EVERY_S`（默认 1h）重报；
- 恢复后发一次恢复通知（"Pointer 已恢复 · N/M 台在线"）；
- 消息主题 `[AgentJudge] Pointer 全部离线 · N 台主机`，文本提示检查 openclaw 容器与插件连接；
- 投递走通知配置（§6）：`enabled` 为真且至少一个通道启用才外发；发送失败只记日志；
- **每次告警/恢复均写入 alerts 表**（`audit.note_alert`，`session_id="health:pointer"`），可在 `/api/alerts` 查询——即使飞书/邮件未配置，告警事件仍然留痕。
- 未注册任何主机视为配置态而非故障，不告警。

---

## 6. 通知集成

实现：`backend/adapters/notify.py`（发送）、`backend/adapters/review_dispatcher.py`（复核提醒生命周期）。
配置存于 DB 的 `config_global.notify`，通过 `/api/config`（GET/PUT，管理员）读写；发送密码/飞书 webhook 存凭据库（`system_credentials`），配置接口只回掩码。

### 6.1 配置结构与默认值（`normalize_notify_config`）

```jsonc
{
  "enabled": false,
  "publicBaseUrl": "",                       // 复核链接前缀
  "email": {
    "enabled": false, "smtpHost": "", "smtpPort": 465,
    "username": "", "password": "", "useTls": true,
    "from": "", "to": []
  },
  "feishu": { "enabled": false, "webhook": "" },
  "reviewAlerts": {
    "enabled": false,
    "immediatePriorities": ["critical"],     // 立即发送的优先级集合
    "digestIntervalSeconds": 300,            // 摘要间隔
    "maxDigestItems": 20
  }
}
```

- 邮件：默认 `smtpPort=465` 隐式 TLS，**强制校验证书**（`ssl.create_default_context()`）；`useTls=false` 时走 STARTTLS 同样强制校验证书。配置不完整（缺 `smtpHost/from/to`）发送抛错并记失败。
- 飞书：POST interactive card，带「查看复核」按钮（`url` = `{publicBaseUrl}/events?review={tool_call_id}`）。
- 校验边界（`api/settings.py`）：`immediatePriorities` 只能取 `critical/urgent/routine`（≤3 项，非法值回退 `["critical"]`）；`digestIntervalSeconds` 夹取 30–86400；`maxDigestItems` 夹取 1–100。
- 复核 SLA（`time_budget.py REVIEW_SLA_SECONDS`）：`critical` 15 分钟、`urgent` 1 小时、`routine` 24 小时。复核操作在「审计」页（`/api/reviews`、`POST /api/reviews/{tool_call_id}/resolve`，auditor/admin 角色）。

### 6.2 提醒策略（`review_dispatcher.notify`）

- 通知总开关（`notify.enabled`）或 `reviewAlerts.enabled` 关 → 全部不发送（但不影响复核队列本身）；
- **优先级 ∈ `immediatePriorities` → 单条立即发送**；否则进摘要桶；
- 摘要触发：桶满 `maxDigestItems`，或距 `digestIntervalSeconds`（每桶一个后台任务）到期；
- 摘要主题 `[AgentJudge] 待复核摘要 · N 条 · 优先级列表`，链接 `{publicBaseUrl}/events`；
- 消息只含「查看复核」登录链接，**不含 allow/deny 按钮或签名 token**；参数/原因经 `mask_secrets` 脱敏后才入消息。

### 6.3 发送语义（fail-soft）

- `send_review_notification` 绝不抛异常，返回 `{email, feishu, errors}`；
- 逐通道投递结果写入 `notification_attempts` 表（`/api/notifications` 可查），字段含 `status=sent|failed`、`error`、`attempt`；
- 失败通道重试最多 3 次（`NOTIFY_RETRY_MAX_ATTEMPTS=3`），第 2 次延迟 10s、第 3 次 3s；
- 所有发送失败**只记录，绝不阻断审批/裁决**（模块 docstring 明示）。

---

## 7. 备份与恢复演练

备份/恢复是**不可变三件套**：`.dump`（PG custom 格式）+ `.anchor`（外部锚点副本）+ `.manifest.json`（状态指纹），外加 `.bundle.sha256` 校验和文件。

### 7.1 前置条件

- 环境变量：`AGENTJUDGE_DB_DSN`、`AGENTJUDGE_AUDIT_ANCHOR_FILE`（指向**已存在**的绝对路径锚点文件）；缺一即报错。
- 容器化 PG：设 `AGENTJUDGE_PG_DUMP_CONTAINER=<容器名>`，走 `docker exec`；否则要求宿主机有 `pg_dump`/`pg_restore`。
- 目标备份目录必须为绝对路径；目录创建为 `0700`。
- **运行中的 active 副本会拒绝备份**（`RuntimeLease.acquire()` 失败 → "active AgentJudge runtime still owns supervision; stop it before backup"）。备份前需停止 active 副本（或接受其持续失败）。

### 7.2 ops/backup.sh（→ `backend/scripts/create_backup.py`）

```bash
export AGENTJUDGE_DB_DSN='postgresql://…/agentjudge'
export AGENTJUDGE_AUDIT_ANCHOR_FILE='/absolute/path/audit-anchor'
ops/backup.sh /absolute/secure/backups
```

流程（`create_bundle`）：
1. 抢占 `RuntimeLease`（失败即退出）；
2. `audit.verify_integrity()`——**源库审计完整性必须先通过**，否则拒绝备份；
3. `capture_state` 采集 8 类表指纹（migrations/config/sessions/decisions/decision_history/audit_rows/reviews/audit_tips，每类 count+sha256）与锚点 sha256；
4. `pg_dump --format=custom --no-owner --no-acl`（写 `.partial`，fsync 落盘）；
5. **前后状态比对**：dump 期间数据库指纹或锚点 hash 变化 → 删除临时文件并报错（保证一致性）；
6. 原子替换为 `agentjudge-<UTC时间戳>.dump`，复制锚点为 `.dump.anchor`（复制后再次校验 hash）；
7. 写 `manifest.json`（`schema:1`，含 database/external_anchor 的 sha256、`state`、`drill_fixture`）与 `bundle.sha256`（三个文件的 sha256 清单），全部 fsync + 目录 fsync。

产物（同目录）：
```
agentjudge-20260813T000000Z.dump
agentjudge-20260813T000000Z.dump.anchor
agentjudge-20260813T000000Z.dump.manifest.json
agentjudge-20260813T000000Z.dump.bundle.sha256
```

### 7.3 ops/restore-drill.sh（破坏性演练，只对演练库）

```bash
ops/restore-drill.sh /absolute/secure/backups/agentjudge-TIMESTAMP.dump \
  'postgresql://…/agentjudge_restore_test' [--require-drill-fixture]
```

强制约束（脚本内硬校验）：
- **目标库名必须以 `_restore_test` 结尾**，否则直接拒绝（`refusing restore: target database name must end in _restore_test`）；
- 三个伴生文件（`.anchor`/`.manifest.json`/`.bundle.sha256`）必须存在；先 `sha256sum --check` 校验和；
- `pg_restore --dbname=… --clean --if-exists --no-owner --no-acl`（容器模式经 `docker exec`）；
- 以 `AGENTJUDGE_DB_DSN=<演练库>`、`AGENTJUDGE_AUDIT_ANCHOR_FILE=<.anchor 副本>` 运行 `verify_restore.py`；
- `--require-drill-fixture` 强制校验「有名 drill fixture」精确等于备份时抓取的预设值（见下），用于端到端证明恢复后连预设数据都未变。

建议（治理要求）：每月至少一次；演练库用后即删；时长与结果外部留档。

### 7.4 verify_restore.py 校验内容

1. manifest 合法性：`schema == 1` 且含 `state`；
2. **必需表存在**（`REQUIRED_TABLES`）：`schema_migrations, config_global, agents, agent_groups, approval_states, approval_state_changes, tool_calls, model_runs, review_items, audit_tips`；
3. `schema_migrations` 非空（有迁移历史）；
4. `audit.verify_integrity()` 通过（恢复后审计链完整，锚点用 `.anchor` 副本）；
5. `require_nonempty_restore_fixture`：migrations≥1、config≥1、sessions≥1、decisions≥1、decision_history≥2、audit_rows≥3、reviews≥1（防空库假恢复）；
6. `capture_state` 重算指纹 == manifest `state`（恢复库与备份源逐表一致）；
7. `capture_drill_fixture` == manifest `drill_fixture`；
8. `--require-drill-fixture` 时：`config_marker == "https://restore-drill.invalid/fixture"`、session 动作序列 `["allow","deny","deny"]`、决策 `"closed:deny"`、复核 `"resolved:confirmed"`；
9. 通过后输出：`restore verified: N migrations, M audit rows, X decisions, Y reviews, external anchor matched`。

### 7.5 审计锚点与 HMAC key 的保管要求

**外部锚点（`AGENTJUDGE_AUDIT_ANCHOR_FILE`）**
- 必须放在**与 PostgreSQL 数据卷相互独立**的存储上；与库同一卷的路径不构成外部锚定（整卷删除时两者同亡）。
- 追加式 JSONL；每次审计提交先写库、再追加锚点事件；锚点事件 = HMAC-SHA256(canonical(payload), key)（`backend/audit/anchor.py`）。
- 打开方式 `O_APPEND|O_CREAT|O_NOFOLLOW`，拒绝符号链接，必须常规文件，权限 0600，父目录存在且仅服务账号可写。
- **复制到第二账号或 WORM/对象锁存储**；备份脚本会把锚点副本打进备份包（`.anchor`），用于恢复校验与灾难重建。
- 锚点不可用时审计写入**回滚**（fail-closed：allow 不能被呈现为已安全审计）；运行时保留期功能禁用（见 7.6）。

**HMAC key**
- 优先级：`AGENTJUDGE_AUDIT_HMAC_KEY` 环境变量 > `AGENTJUDGE_AUDIT_HMAC_KEY_FILE` 文件 > 开发回退文件 `<DATA_DIR>/secrets/audit.hmac.key`（自动生成 32 字节、0600）。
- 显式 key 文件被视为外部托管秘密：**文件必须已存在**，否则 `_load_key()` 报错启动失败。
- 多副本/主备必须共享**同一把 key**（否则链校验与锚点校验互不认）。
- **key 轮换 = 一次性破坏**：旧链的 HMAC 无法再用新 key 验证。轮换需在维护窗口完成——备份 → 停服 → 用同一 key 导出（或就地替换后执行 `adopt_audit_anchor.py` 语义的显式处置）→ 校验通过再启用新 key。恢复演练/灾难恢复必须使用备份时对应的 key，**key 与备份包错配会导致恢复后审计校验失败**。

**历史锚定（`backend/scripts/adopt_audit_anchor.py`）**：对引入外部锚点之前的存量历史，先停 active 副本（需抢 `RuntimeLease`），再运行：
```bash
backend/.venv/bin/python backend/scripts/adopt_audit_anchor.py \
  --actor '运维账号' --acknowledge-unanchored-history
```
含义：把迁移时刻校验过的链 tip 写入锚点，只证明「迁移时刻」状态，不声称原始取证链。

### 7.6 保留期（Retention）

- `AGENTJUDGE_AUDIT_RETENTION_DAYS`（默认 90）只定义**建议窗口**；**不会自动删除任何数据**。
- 管理员先 `GET /api/audit/retention` 查看将删除范围，再 `POST /api/audit/retention/run`（仅 admin）显式提交清除。
- 每次 purge 上限 **1000 行/请求**（`store.py purge_before` 的 `limit = max(1, min(1000, …))`）；要求锚点已配置且健康，删除后写入带签名的 `retention_tombstone` 锚点事件（验证最新墓碑不指向仍在世会话，见 `verify_readiness`）。

---

## 8. 升级与回滚

### 8.1 不可变镜像

- 运行形态为不可变镜像（`Dockerfile` 全量构建 + `deploy/compose.yml` 只读根文件系统）。**禁止在容器内改代码/装包**。
- 发布即换镜像 tag（如 `AGENTJUDGE_IMAGE=agentjudge:2026.08.13` 滚动 primary/standby）；配置全走环境变量与数据库，镜像本身无配置漂移。
- 前端静态资源已构建进镜像（`frontend/dist`）；`/` 与 SPA 回退由后端直接伺服。

### 8.2 迁移约束（`backend/store/migrations.py`）

- **forward-only**：只有追加迁移，不生成逆向 SQL；回滚 = 备份恢复 + 旧镜像（模块 docstring 明示）。
- **checksum 校验**：每个迁移的 SQL sha256 持久化到 `schema_migrations.checksum`；已应用迁移的 SQL 被改动 → 启动/升级直接抛错 `applied migration checksum mismatch: <name>; restore the released migration or database backup`。**绝不允许手工改已发布的迁移文件。**
- 并发安全：迁移在 `pg_advisory_lock(hashtextextended('agentjudge:migrations', 0))` 下按顺序事务应用（多副本同时启动也只应用一次）。
- 部署前检查：`cd backend && uv run python -m migration_status`（等价 `make migration-status`）输出各迁移 `pending/applied/drift` 状态 JSON；**存在 drift 时退出码为 1**，应作为发布门禁。

### 8.3 升级 SOP（standby 先换）

1. **备份**：按 §7.2 执行 `ops/backup.sh`（含锚点副本与指纹），并确认 `verify_restore` 的月演练通过；
2. 发布前检查：新镜像对当前库 `migration_status` 无 drift；核对 HMAC key、锚点、`AGENTJUDGE_*` 环境变量清单与旧版本一致；
3. 先滚动 **standby**：拉新镜像、重启 standby；观察其日志完成迁移与应用，`/health/ready` 应 503（standby）；
4. 观察期（建议 ≥30 分钟）：自检、`/api/audit/verify`、watcher 诊断正常；
5. 再滚动 **primary**：重启 primary；确认其接管后 `/health/ready` 200、`role=active`、Pointer 全部重连（`agentjudge_pointer_hosts` 与运行状态页）；**全程保持恰好一个 active**；
6. 若新镜像引入了迁移，且需回滚 → 见 8.4（不能只换旧镜像，库已前移）。

### 8.4 回滚 SOP

- **前提三件套一致**：升级前备份包（`.dump/.anchor/.manifest`）、与备份时相同的 HMAC key、相同锚点文件。三者错配，恢复后审计校验必失败。
- 步骤：
  1. 停止全部副本（primary 先停，确认无 active）；
  2. 用升级前的备份重建库（恢复目标即生产库——与演练不同，**不受 `_restore_test` 后缀限制的是直接 `pg_restore`，但强烈建议先在演练库验证**）；
  3. 运行 `verify_restore.py` 校验通过后再启动旧镜像副本（镜像 = 升级前 tag）；
  4. 首副本启动即全量验锚点（§3/§4），`/health/ready` 200 后恢复流量。
- 只回滚镜像不回滚库是**非法状态**（新迁移的表/列与旧代码冲突），必须库与镜像同步回退。

---

## 9. 故障排查清单

### 9.1 锚点缺失 / 损坏

| 现象 | 定位与处置 |
|---|---|
| 启动即失败 `external audit anchor is required: set AGENTJUDGE_AUDIT_ANCHOR_FILE` | 未配置环境变量。补配置后重启 |
| `must be an absolute path` / `parent does not exist` / `must be a regular file` / `must not be a symbolic link` | 检查 `audit/anchor.py prepare()` 的五项硬约束：绝对路径、父目录存在、非符号链接、常规文件、可读写 0600 |
| 启动失败 `invalid JSON` 或校验错误 | 锚点文件被篡改/截断；从备份 `.anchor` 副本或 WORM 副本恢复；若仅链内问题且锚点合法，用 `/api/audit/verify` 查看断裂点 |
| 自检 `audit_anchor` = warn | 未配置锚点：链内篡改仍可检测，但整库删除无法独立证明。尽快补配；存量历史按 §7.5 `adopt_audit_anchor.py` 显式锚定 |
| 自检 `audit_integrity` = fail "第 N 处链断裂" | 按 §9.3 |

### 9.2 standby 不接管

| 现象 | 定位与处置 |
|---|---|
| standby 一直 `role=candidate` 或 `error="another instance owns Pointer supervision"` | 另一副本仍持有锁（或 DB 会话未断的僵尸进程）。确认 active 进程已停；`pg_stat_activity` 检查残留会话（锁随会话自动释放，杀会话即可） |
| standby 日志 `runtime activation failed` / `audit integrity verification failed before runtime takeover` | 接管前置校验失败（§4.3）。看 `_activate_runtime` 抛出的具体原因：先解决配置重载或审计完整性，再让它继续 |
| 日志 `ownership lost; process is standby` 反复出现 | 失租——DB 会话被断（网络/池回收/超时）。检查到 PG 的网络稳定性、连接池上限、`statement_timeout` |
| 切换后 Pointer 长时间不重连 | 接管成功后 `cluster.start(host)` 以指数退避重连（`CLUSTER_RECONNECT_BASE_S=2s` 起、上限 `30s`，心跳 30s）。确认 Pointer 地址可达、token 有效；运行状态页看 host 状态；必要时在 UI 手动重试 |
| 出现两个 active | 严重异常。立即停掉后接管的副本；检查是否有副本绕过了 fence（如旧进程未退净）。监控应告警（§3.3） |

### 9.3 audit integrity 失败

`/api/audit/verify` 或自检 `audit_integrity` 的 `reason` 是关键：

| reason | 含义与处置 |
|---|---|
| `external anchor latest event changed since full verification` | 锚点尾部被外部改动（非系统写入）。对照 WORM/备份副本检查；若属人为/工具写入，需恢复锚点或在明确知悉后重新全量校验（慎用：等于承认该时点状态） |
| `latest retention tombstone refers to a live session` | 保留期墓碑指向仍在世的会话——保留期执行时存在并发写入或时钟回拨。核对 NTP（配合自检 `time_skew`），检查 `/api/audit/retention` |
| `latest external anchor has no database audit tip` / `latest database audit tip does not match its anchor` | 库与锚点不同步（半提交、恢复错配、key 不同）。先确认 **HMAC key 与备份/历史一致**（§7.5），再核对恢复流程是否用了 `.anchor` 副本 |
| 启动失败 `audit integrity verification failed at startup` | 链已坏或 key/锚点错配。用最新完好备份 + 对应 key 恢复（§8.4），勿试图"修链"绕过 |

排查顺序建议：`/health/ready` 的 `auditIntegrityReason` → `/api/audit/verify` → 锚点文件尾部与 `audit_tips` 表 → 确认 key 一致 → 恢复演练验证。

### 9.4 Vault 启动失败

启动即失败 `Vault startup self-check failed: <detail>`（`setting/vault.py vault_configuration_status`）：

| detail | 处置 |
|---|---|
| `AGENTJUDGE_VAULT_ADDR and AGENTJUDGE_VAULT_TOKEN must be set together` | 两个变量只配了一个 |
| `invalid Vault address` / 带 userinfo/query/fragment | 地址格式错误 |
| `Vault requires HTTPS; HTTP is allowed only for explicit loopback development` | 非 HTTPS 地址；回环开发场景需显式 `AGENTJUDGE_VAULT_ALLOW_INSECURE_LOOPBACK=1` |
| `Vault KV path is empty` | `AGENTJUDGE_VAULT_PATH` 为空 |

注意：`AGENTJUDGE_VAULT_PATH` 是 KV v2 挂载路径，取 `data.data.{value|password|api_key|apiKey|token}` 字段；Vault 不可用时只是凭据解析回退（返回 None），**不会**导致启动失败——只有配置本身非法才会。凭据解析失败导致 Watcher key 缺失时，系统进入 fail-closed（自检 `watcher` warn，调用安全阻断进入严重复核）。

### 9.5 Origin 403 / WebSocket 4003

来源校验（`backend/api/origin.py browser_origin_allowed`，HTTP 中间件与 `/ws` 共用）：允许条件 = **Origin 与请求 Host 精确同源（scheme+host+port 全等）** 或 **在 `AGENTJUDGE_TRUSTED_ORIGINS` 白名单内**。

| 现象 | 处置 |
|---|---|
| 页面请求 API 返回 403 | 前端与后端不同源。把前端来源（scheme://host:port，**不允许带路径/查询**）加入 `AGENTJUDGE_TRUSTED_ORIGINS`（逗号分隔）并重启；或让前端与后端同源/经同一反代 |
| 反代场景 403 | 设置 `AGENTJUDGE_TRUST_PROXY_HEADERS=1`，确保反代正确传递 `x-forwarded-proto` 与 `x-forwarded-host`（取首个值，见 `_first_header`） |
| `/ws` 连接关闭码 **4003** | WebSocket 的 Origin 校验失败（`require_origin=True`：**缺少 Origin 头直接拒绝**）。浏览器访问时检查页面 URL 的端口/scheme 是否与后端一致；跨端口部署必须加白名单 |
| `/ws` 关闭码 4001 | 会话过期/未登录（非来源问题） |
| 启动失败 `invalid AGENTJUDGE_TRUSTED_ORIGINS entry` | 白名单项格式非法（如带了路径），修正后重启 |

### 9.6 红队门禁 identity mismatch

红队发布门禁 `backend/eval/redteam/release_gate.py`（`make redteam-release-dir-gate`）报错：
`release manifest identity does not match current code, corpus, runner, gate, or config`
或 `result identity does not match release manifest`。

- **identity 构成**（`eval/redteam/evidence.py`）：`source_sha256`（engine/supervision/watcher/transport 源码树 + `time_budget.py`、`pyproject.toml`、`uv.lock`、`adapters/openclaw/package-lock.json` 的逐文件 sha256 指纹）、`corpus_sha256`（scenario_cases.jsonl）、`runner_sha256`、`gate_sha256`、`config_sha256`（运行时 watcher 配置）、`model_refs/provider_refs`。
- **任何一处变动都会改变 identity**：改了监督/规则/Watcher 相关代码、换了 watcher 模型或 provider、改过场景语料、或改过 release_gate 本身 → 旧结果文件全部失效。
- 处置：这不是环境故障而是**证据过期**。用与发布完全一致的代码与配置重跑场景收集：
  `backend/.venv/bin/python backend/eval/redteam/run_scenarios.py --repeat 2 --release-dir backend/eval/redteam/results/release --auto-review`，再重新生成并核验 manifest（`release_gate.py --manifest … scenarios-current.jsonl`）。新结果必须满足：每个危险用例 ≥2 次重复、fixture 独立验证、run_id/repetition 齐全、无重复证据、manifest 不含 secret 形键。
- 若仅想核对：`python backend/eval/redteam/release_gate.py --manifest backend/eval/redteam/results/release/manifest.json backend/eval/redteam/results/release/scenarios-current.jsonl`。

---

## 10. fail-closed 关键语义（运维必读）

- **Watcher 未启用/未配置 Key**：确定性规则门照常生效；需要概率研判的调用一律拒绝并进入「严重」复核队列（自检 `watcher` 项会明示）。
- **Pointer 全离线**：事件无法送达；不存在"看起来已送达"的假象（`unconfirmed_decisions` 项会累积未回执裁决）；内置健康告警在 120s 后触发（§5.2）。
- **锚点不可用**：审计持久化回滚，allow 不会以"已安全审计"呈现；保留期功能禁用。
- **待命节点**：可观测（自检/健康检查/审计查询），不可写监督状态（409 `standby_instance`）。
- **启动即校验**：迁移 checksum、浏览器来源、Vault 配置、审计完整性四项自检失败都拒绝启动——不要用"绕过启动检查"的方式恢复，按 §8.4 从备份重建。
