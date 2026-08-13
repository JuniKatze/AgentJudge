# AgentJudge

AgentJudge 是面向 AI 智能体的 fail-closed 审批运行时。宿主 Agent(当前接入
OpenClaw)的工具调用经 Pointer 插件送到后端;确定性守卫与 LLM Watcher 共同裁决,
任何超时、坏响应或依赖故障都以 `deny` 收口,并写入可独立验证的 HMAC 审计链 +
外部追加锚点。终态只有 `allow` / `deny`。

## 能力与边界

- 终态只有 `allow` / `deny`;确定性规则、Skill 合约、DLP 数据流门、蜜罐令牌与
  跨会话台账优先于模型;策略仲裁只收紧,从不把 `deny` 放宽为 `allow`。
- 每条工具调用写入会话内 HMAC 链,数据库 tip 另有 MAC,最新 tip 同步写入独立
  追加锚点;启动与后台周期性执行全量链校验。
- PostgreSQL advisory lock 选出唯一 active;standby 不连接 Pointer、不接收业务
  写入(HTTP 409 `standby_instance`),接管前重载配置并全量验证共享锚点。
- 17 个多轮危险场景必须对当前代码和运行配置各重复至少 2 次,发布证据总计 34 组,
  由 manifest 绑定源码/语料/runner/gate/配置指纹。
- 浏览器写请求与 WebSocket 执行严格 Origin 校验;Vault 凭据强制 HTTPS。
- 人工只做事后复核(按 `none/routine/urgent/critical` 优先级入队),不参与实时裁决。

## 架构一览

```
宿主 Agent(OpenClaw)
   │  before_tool_call 拦截(无连接/重复 ID → 就地拒绝)
   ▼
Pointer 插件(adapters/openclaw)── WS /pointer(20s 可续租 lease)──▶ backend
   ▼                                                    │
FastAPI(backend/) 裁决链:                                  │
  诱捕令牌 → 隐写扫描 → 规则引擎 → Skill 合约 → DLP 数据流   │
  → 轨迹/跨会话信号 → Watcher(LLM 研判,可调 5 个只读工具)   │
  → Policy 仲裁(只收紧) → 审计落库 → 决策投递(等 ACK) ──────┘
   ▼
审计链:会话内 HMAC + audit_tips(MAC) + 外部追加锚点文件
   ▼
frontend/ React 控制台(事件台账/会话审计/规则治理/Skill 报告/试运行)
```

## 目录结构

| 路径 | 说明 |
|---|---|
| `backend/` | FastAPI + PostgreSQL 事实源(裁决、审计、规则、Skill 治理、认证) |
| `frontend/` | React 19 控制台(openapi-ts 生成契约,禁手写类型副本) |
| `adapters/openclaw/` | Pointer 插件(工具调用拦截 + 事件转发 + Skill 同步) |
| `backend/eval/redteam/` | 红队语料(scenario/jailbreak/watcher-injection/adversarial)与发布门禁 |
| `deploy/` | Docker 双副本 compose、systemd unit |
| `ops/` | 备份与恢复演练脚本 |
| `example/` | 环境变量示例、OpenClaw 宿主配置示例 |
| `docs/` | 交付文档(部署/安全/API/运维/架构/容量/扩展/SSO) |

## 本地启动

需要 Docker、Python 3.12、uv、Node 22。

```bash
make install          # 后端 uv sync + 前端 npm install + 插件依赖
make pg-up            # 启动本地 PostgreSQL 容器
make admin-init       # 交互式创建初始管理员
make dev              # 后端 + 前端开发服务器
```

测试始终使用名称以 `_test` 结尾的独立数据库:

```bash
make test             # 全量(含慢速语料评估)
make test-fast        # 跳过 slow 标记
```

## 文档索引

| 文档 | 内容 | 受众 |
|---|---|---|
| [docs/deployment.md](docs/deployment.md) | 生产/内网/离线部署、初始化、多环境 | 甲方运维 |
| [docs/security.md](docs/security.md) | 审计链机制、密钥管理、威胁模型、合规说明 | 安全评审 |
| [docs/api.md](docs/api.md) | 92 端点分域清单、认证、WebSocket 协议、示例 | 集成工程师 |
| [docs/operations.md](docs/operations.md) | 健康检查、监控指标、告警、备份恢复演练、升级回滚、故障排查 | 运维 |
| [docs/architecture.md](docs/architecture.md) | 裁决链、状态机、模块设计 | 开发/评审 |
| [docs/capacity.md](docs/capacity.md) | 并发/存储/性能边界与扩容路径 | 架构师 |
| [docs/extending.md](docs/extending.md) | 规则/DLP/能力/Skill 体检扩展点、测试与前端开发 | 二次开发 |
| [docs/sso.md](docs/sso.md) | OIDC/LDAP 对接、两角色模型、模型服务接入 | 平台对接 |

## 生产配置

复制 [example/.env.example](example/.env.example) 到受保护的环境文件,至少配置:

```dotenv
AGENTJUDGE_DB_DSN=postgresql://agentjudge:...@postgres:5432/agentjudge
AGENTJUDGE_AUDIT_ANCHOR_FILE=/var/lib/agentjudge/audit-anchor
AGENTJUDGE_AUDIT_HMAC_KEY_FILE=/run/secrets/agentjudge-audit-hmac
```

审计锚点是强制项,必须是已存在父目录下的绝对路径,不存在旁路开关。生产 HMAC key
由 Secret 管理器以只读文件挂载,所有副本必须使用同一 key;丢失或替换旧 key 会使
历史链无法验证。完整部署见 [docs/deployment.md](docs/deployment.md)。

## 发布与维护

- 发布前必须重新生成 34 组红队证据并通过 manifest 门禁:
  `make redteam-scenarios && make redteam-release-dir-gate`
- 迁移 forward-only + checksum 保护;回滚必须备份、锚点、HMAC key 三者一致。
- 备份与恢复演练、升级回滚 SOP 见 [docs/operations.md](docs/operations.md)。

## 故障排查速查

- `audit integrity verification failed`:保留现场,比较数据库、锚点与最近备份;
  只有确认是前锚点历史才能走显式 adoption(`scripts/adopt_audit_anchor.py`)。
- `/health/live=200` 但 `/health/ready=503`:查看返回的 `role`、`database`、
  `auditIntegrityReason`、`auditCheckMode` 与 `auditLastFullVerifiedAt`。
- 浏览器写请求或 WS 返回 403/4003:核对外部 scheme/host/port 与
  `AGENTJUDGE_TRUSTED_ORIGINS`,不要用宽泛域名白名单。
- 红队门禁报 identity mismatch:任何监督源码/语料/runner/gate/运行配置变化都必须
  重新运行完整 34 组,不能修改 manifest 绕过。
