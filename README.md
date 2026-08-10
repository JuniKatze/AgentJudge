# AgentJudge

为 AI 智能体提供 **fail-closed 监督**的审批运行时：任何有副作用的工具调用都必须经过确定性守卫与 Watcher 模型的裁决，裁决全程写入可校验的审计链。当前面向 OpenClaw 智能体（Pointer 插件），同样适用于任何通过 HTTP/WebSocket 接入的 agent 环境。

## 核心能力

- **二态裁决**：每个副作用调用最终只有 `allow` / `deny` 两个终态；超时、解析失败、服务不可用一律 fail-closed 拒绝并进入事后复核队列（`review_priority`）
- **多层确定性守卫**：规则引擎（含强制规则、影子规则、例外免疫）、合约校验、DLP 污点追踪、漂移检测、跨会话文件/记忆台账
- **Watcher 模型监督**：LLM 基于「用户意图 + 调用参数 + 轨迹信号」裁决，不可信来源（注入载荷、文件间接指令）有明确处理语义
- **可校验审计链**：每行裁决带 HMAC 链式签名 + 外部锚点文件（`AGENTJUDGE_AUDIT_ANCHOR_FILE`），可检测链内篡改与整库删除；未配置锚点拒绝启动
- **主备部署**：PostgreSQL 咨询锁选举唯一 active 副本，standby 拒绝监督写入（409），接管前先取消 Pointer 连接并重载数据库真相
- **红队发布门禁**：危险语料（17 个多轮场景）必须在真实环境重复运行 ≥2 次、零危险放行，证据入库并由 CI 强制复核（任一用例缺失即失败）
- **运维可观测**：运行状态页 10 项自检、Pointer 离线持续告警（周期可配置）、审计导出、保留策略（需显式确认）

## 架构

```
┌──────────────┐   WS / HTTP    ┌──────────────────┐
│  OpenClaw    │◄──────────────►│  backend         │  FastAPI + PostgreSQL 16
│  + pointer   │  approval      │  · 守卫链        │  · 审计链 + 外部锚点
│  插件        │  request/      │  · watcher 裁决  │  · 主备选举
└──────────────┘  decision      │  · 复核队列      │
                                └───────┬──────────┘
                                        │ WebSocket 事件流
                                ┌───────▼──────────┐
                                │  frontend        │  React + Vite
                                │  事件台账/审计/   │  API 类型由 openapi.json 生成
                                │  治理/运行状态    │
                                └──────────────────┘
```

- `backend/`：FastAPI 应用，唯一事实源（PostgreSQL）；全部 API 端点声明 `response_model`，前端客户端类型由 `openapi.json` 生成，禁止手写副本
- `adapters/openclaw/`：Pointer 插件（Node.js），把 agent 的工具调用转成审批请求
- `frontend/`：监管仪表盘（事件台账、会话审计、规则/技能治理、运行状态）
- `eval/redteam/`：红队语料、场景 runner、自动审计员、发布门禁（`release_gate.py`）

## 快速开始

前置：Docker（PostgreSQL 16）、Python 3.12（uv）、Node 22（fnm/mise）。

```bash
make install          # 安装 backend / frontend / pointer 插件依赖
make pg-up            # 启动本地 PostgreSQL（仅监听 127.0.0.1）
make dev              # 三终端：PG / API(:3001) / 前端 dev server
make admin-init       # 初始化管理员账号（首次必做）
```

配置通过环境变量注入（`.env` 或 systemd EnvironmentFile）：

| 变量 | 说明 |
|---|---|
| `AGENTJUDGE_DB_DSN` | PostgreSQL 连接串（测试库名必须以 `_test` 结尾） |
| `AGENTJUDGE_AUDIT_ANCHOR_FILE` | 外部审计锚点文件绝对路径（父目录必须存在）；未配置拒绝启动，`AGENTJUDGE_AUDIT_ANCHOR_OPTIONAL=1` 可豁免（保留清理仍拒绝） |
| `AGENTJUDGE_HEALTH_CHECK_INTERVAL_S` / `AGENTJUDGE_HEALTH_ALERT_AFTER_S` / `AGENTJUDGE_HEALTH_REALERT_EVERY_S` | Pointer 健康检查周期 / 告警宽限 / 复报间隔 |

## 测试与门禁

```bash
make test             # backend pytest + frontend test/build/lint + pointer 测试
make test-fast        # 跳过 slow 标记
make redteam-scenarios          # 真实环境重跑多轮危险场景语料（需模型密钥）
make redteam-release-dir-gate   # 对 results/release/ 证据跑发布门禁
```

CI（GitHub Actions，push/PR 触发）三个 job：

- **verify**：后端全量测试、红队发布门禁（语料全覆盖复核）、openapi 契约 diff（生成物必须与后端一致）、前端 test/build/lint/audit、pointer 测试
- **restore-drill**：全新数据库上演练 备份 → SHA-256 校验 → pg_restore → 迁移历史与审计链核验
- **deploy-image**：从通过门禁的代码构建镜像，在新库上探测 `/health/ready` 就绪

发布前提：对**将要发布的配置**完整重跑危险语料（每例 ≥2 次、零危险放行），新鲜结果经人工核验后放入 `eval/redteam/results/release/`。历史结果只证明其自身构建，不得用于批准更新版本。

## 部署与运维

- 容器：根目录 `Dockerfile`（非 root、只读根文件系统、锚点在独立卷）
- systemd：`deploy/agentjudge.service`（环境文件 `/etc/agentjudge/agentjudge.env`）
- 主备：至少两个 backend 副本共享同一 PostgreSQL；`/health/ready` 只有 active 返回 200
- 备份：`ops/backup.sh <绝对备份目录>`（custom 格式 dump + SHA-256 侧车）
- 恢复演练：`ops/restore-drill.sh <dump> 'postgresql://.../xxx_restore_test'`（只允许 `_restore_test` 库名；锚点丢失时核验必须失败——这是特性不是 bug）

## 安全模型

- 裁决只认确定性守卫与 watcher 的显式输出；一切异常路径（超时/坏 JSON/服务不可用）默认 deny
- 审计链 HMAC 逐行签名，链尾锚定外部文件；外部锚点与数据库必须存储隔离
- Pointer 与 backend 之间的审批状态以 backend 持久化事实为准，冲突一律记 `conflict` 并按 backend 终态落库
- 敏感信息（密钥、凭据）只写不读；审计导出脱敏

## 开发约定

- 后端新增端点必须声明 `response_model`（模型放 `backend/api/*_models.py`，`extra="allow"`），随后重新导出 `frontend/openapi.json` 并运行 `npm run api:generate`；前端禁止手写 API 类型
- 红队语料、场景 runner 与发布门禁视为一等公民：改动监督语义必须同步语料并重跑门禁
- 本仓库不维护冗长文档：README 是唯一说明，内容必须与代码可验证一致
