# AgentJudge 运维手册

本文面向系统上线后的运维值班。部署步骤见 [deployment.md](./deployment.md)；
这里讲"日常怎么巡检、故障怎么处置、密钥怎么轮换、数据怎么备份恢复"。

## 1. 系统全景速查

| 项 | 位置/命令 |
|---|---|
| 管理端 | `https://<你的域名>`（Backend 3001） |
| 后端日志 | `make logs`（`/tmp/agentjudge.log`）；systemd 部署看 `journalctl -u agentjudge` |
| PostgreSQL | 企业库或 `agentjudge-pg` 容器（仅 127.0.0.1） |
| 自检 | 管理端"设置 → 系统自检"；`POST /api/system/self-check` |
| Watcher 诊断 | 管理端"系统 → Watcher 诊断"；`GET /api/watcher/diagnostics` |
| 运行数据 | `backend/data/secrets/`（密钥，权限 0600） |

## 2. 日常巡检

### 每日（值班 5 分钟）

1. 打开**系统自检**页运行一次：任何"异常"先看详情。
   - PostgreSQL 异常 → 检查库连接与磁盘。
   - 时间偏移 >5s → 校准 NTP（时间漂移会影响超时裁决与审计时序）。
   - Watcher "未配置/停用" → 全部待审批会转人工，确认是否符合预期。
   - Pointer "0/N 台已连接" → 见 §3.2。
2. 打开**实时事务审批**：待审批数是否堆积（>20 或持续增长）。
3. 打开**审计概览**：审计链完整性是否为"通过"。

### 每周

1. 抽查 **Watcher 诊断**：`degradation` 是否频繁出现 `timeout/llm_error/parse_failure`，
   有则考虑换主模型或调备用模型。
2. 抽查 **Skill 报告**：是否有新出现的高危/严重版本。
3. 检查磁盘（PG WAL、`frontend/dist`、日志）与数据库备份是否成功。
4. 复核告警通道（邮件/飞书）是否还能收到测试通知。

## 3. 故障处置

### 3.1 审批大量转人工 / 一直"研判中"

1. 看 Watcher 诊断：若大量 `timeout` → 模型太慢，调小 `timeout`、换模型、
   或配置备用模型（系统 → Watcher 服务）。
2. 若大量 `llm_error` → 检查 API Key 是否被吊销（凭据页）、Provider 是否欠费/限流。
3. 若 `disabled` → Watcher 被停用或未配置，属预期行为。

### 3.2 主机全部"断开"

1. 网络：Backend → Agent Gateway 的 WebSocket 是否可达。
2. 插件：Agent 上 OpenClaw 是否运行、Pointer 插件是否加载、`/pointer` 端点是否返回。
3. 协议：自检"协议版本"；版本不匹配时升级 Agent 侧 Pointer。
4. 手动重连：管理端"主机"页可 `disconnect` 后 `connect`。

### 3.3 审计完整性"异常"

**立即处理**：

1. 定位：`GET /api/audit/verify` 返回 `brokenAt`（会话内第几行开始不一致）。
2. 排查是否有人直接改库、是否发生过密钥文件变更/恢复旧备份。
3. 取证：先导出当前审计包（`/api/audit/export`）留档，再恢复。
4. 若因**审计 HMAC 密钥被轮换**导致旧记录校验失败，需要把旧密钥恢复回来
   重新校验（见 §4.3 的轮换说明）。

### 3.4 待审批堆积（无人处理）

1. 确认该主机组分配的审批员在线；系统按角色和主机组逐事件判断，审计只读用户在线不算
   具备审批能力。无人时宽限期后会 Fail-closed 自动拒绝（这是设计）。
2. 若值班人员不在电脑前，检查邮件/飞书通知是否配置、签名审批链接能否送达手机。
3. 长期无人值守可调整"系统 → 失效保护与数据流 → 无人值守宽限"。

### 3.5 数据库故障 / 磁盘满

1. 先恢复连接；Backend 对审批路径有 Fail-closed 保护，但审计写入失败会被记录为
   "审计存储不可用"。
2. 磁盘满时优先清理 `backend/data` 之外的非业务文件与旧日志；**不要**在未备份时
   动 `backend/data/secrets/`。
3. 恢复后运行系统自检确认全绿。

## 4. 密钥管理

### 4.1 凭据（Watcher Key 等）

- 轮换：管理端重新保存 API Key 即写入新版本（`system_credentials.version+1`），
  旧密文保留但不再返回。
- 吊销：`DELETE /api/credentials/{name}` 或系统页吊销；吊销后 Watcher 立即失效。
- 主密钥（`credentials.master.key`）：**丢失即无法解密凭据**，必须异地备份。

### 4.2 签名密钥（一次性审批链接）

- 来源：`AGENTJUDGE_SIGNING_SECRET` 或审计 HMAC 密钥文件。
- 轮换：改环境变量后重启；已发出的链接立即失效（安全可接受）。

### 4.3 审计 HMAC 密钥（重要，谨慎）

- 用途：审计链防篡改签名。**轮换会影响历史校验**：当前实现用"当前密钥"重算整条链，
  轮换后旧记录会显示校验失败。
- 建议：
  - 生产用 `AGENTJUDGE_AUDIT_HMAC_KEY_FILE` 指向只读 Secret 挂载，**不轮换**；
  - 确需轮换时，先在维护窗口导出审计包，再一次性切换并立即自检确认新记录正常，
    旧记录以导出包为准。

## 5. 备份与恢复

### 5.1 备份清单

| 对象 | 方式 | 频率 |
|---|---|---|
| PostgreSQL | `pg_dump` 全库 | 每日 + 变更前 |
| 密钥目录 | 加密归档 `backend/data/secrets/` | 每日（或部署时一次性归档） |
| 审计导出 | 定期 `GET /api/audit/export?format=json` 归档 | 每周/按制度 |

示例（PG 容器）：

```bash
docker exec agentjudge-pg pg_dump -U agentjudge -d agentjudge -Fc \
  > /backup/agentjudge-$(date +%F).dump
```

### 5.2 恢复

```bash
docker exec -i agentjudge-pg pg_restore -U agentjudge -d agentjudge --clean \
  < /backup/agentjudge-YYYY-MM-DD.dump
```

恢复后：重启 Backend → 运行系统自检 → 抽查审计概览。若恢复到的是旧密钥时代，
审计完整性可能异常（见 §4.3）。

### 5.3 恢复演练

每季度至少演练一次：在隔离环境全量恢复 → 登录 → 自检 → 发起一条测试事件，
确认审批与审计链路完整。

## 6. 扩容与多实例

- 起步单实例足够。多实例时：
  - 共享同一 PostgreSQL 与密钥；审批持久化/对账已支持跨实例恢复。
  - **进程内缓冲按实例隔离**：Watcher 诊断、DLP 会话台账、实时 Viewer 连接
    不跨实例共享；需要横向扩容时建议按主机组分片，或用会话亲和。
- 前端构建产物由任一 Backend 实例托管即可，前面加负载均衡。

## 7. 升级流程

```bash
# 1. 备份（§5.1）
# 2. 拉取新版本
git fetch && git checkout <新标签>
# 3. 安装构建
make install && make build
# 4. 重启（迁移自动执行）
sudo systemctl restart agentjudge
# 5. 验收
运行系统自检 + 发起测试事件
```

升级前阅读 `git log` 与 DESIGN §14，关注数据库迁移与配置项变化。

## 8. 建议接入的告警

以下指标可接入企业监控（Prometheus/邮件告警），供参考：

| 指标 | 阈值建议 | 说明 |
|---|---|---|
| 待审批数 | >20 持续 5 分钟 | 审批积压 |
| 未确认裁决数 | >0 | 发出去没回执，可能断连 |
| 在线主机比例 | <100% | Pointer 断连 |
| 审计完整性 | ok=false | 最高优先级 |
| Watcher 降级率 | 单日 >10% | 模型/Key 问题 |
| 时钟偏移 | >5s | 时间同步异常 |
| 磁盘/DB 连接 | 按企业标准 | 基础设施 |

## 9. 值班速记

- 看不懂就点"系统自检"——它把常见病灶列全了。
- "异常"不等于"故障"：Watcher 停用、主机离线是有意配置时，确认预期即可。
- 拿不准就**先导出审计包**再动手，任何恢复操作都不该让证据先丢。
