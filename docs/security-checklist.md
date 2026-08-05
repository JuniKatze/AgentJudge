# AgentJudge 安全自查清单

用于部署验收、甲方安全评审与定期复查。每项给出"自查点"与"如何验证"；
部分项可对照 [runbook.md](./runbook.md) 与 [deployment.md](./deployment.md)。

## 1. 访问控制

| # | 自查项 | 如何验证 |
|---|---|---|
| 1.1 | 初始管理员为强口令，账户角色符合最小权限 | `make admin-init` 创建初始管理员；在“系统 → 管理员账户”核对管理员/审批人/审计只读角色与启停状态 |
| 1.2 | 密码不以明文落盘/落环境变量 | 密码 scrypt 哈希；推荐交互式初始化而非 `.env` |
| 1.3 | 登录失败有防护 | 连续失败触发 429 限流（`auth_login`），失败事件入审计（`auth_events`） |
| 1.4 | 会话可撤销、退出即失效 | 点右上角"退出"后旧 Cookie 立即 401 |
| 1.5 | 会话 Cookie 安全属性 | HttpOnly、SameSite=Strict；HTTPS 或 `AGENTJUDGE_COOKIE_SECURE=1` 时带 Secure |
| 1.6 | 未认证不可访问任何管理接口 | 除 `/login`、`/approve/*` 与静态资源外均需会话 |

## 2. 传输与网络

| # | 自查项 | 如何验证 |
|---|---|---|
| 2.1 | 管理端仅经 HTTPS 访问 | Nginx TLS 配置；浏览器锁图标 |
| 2.2 | Backend 不直接暴露公网 | 防火墙仅放行反代与回环 |
| 2.3 | PostgreSQL 不回环外暴露 | 自检"PostgreSQL"；`ss -ltnp` 确认 5432 仅 127.0.0.1 或内网 |
| 2.4 | Backend→Agent 通道加密并认证 | 生产登记 `wss://` Pointer URI；Token 认证，企业私有 PKI 可配置 CA 与 mTLS 客户端证书 |
| 2.5 | 时钟同步 | 自检"时间偏移"≤5s（影响超时裁决与审计时序） |

## 3. 密钥与凭据

| # | 自查项 | 如何验证 |
|---|---|---|
| 3.1 | 凭据加密存储 | `system_credentials` 存 Fernet 密文；明文只存在于内存/请求中 |
| 3.2 | 加密主密钥文件权限 0600、异地备份 | `ls -l backend/data/secrets/credentials.master.key`；备份策略见 runbook §5 |
| 3.3 | 审计 HMAC 密钥权限 0600、挂载只读 | `AGENTJUDGE_AUDIT_HMAC_KEY_FILE` 指向 Secret/Vault 挂载 |
| 3.4 | 签名审批密钥独立可控 | 单独配置 `AGENTJUDGE_SIGNING_SECRET`，不得复用审计密钥；链接默认 15 分钟过期 |
| 3.5 | Vault 集成（可选）只读 | `setting/vault.py` 仅 GET，未配置自动回退 |
| 3.6 | 管理端 Key 只显示掩码 | 系统页 `********尾4位` |

## 4. 数据保护与脱敏

| # | 自查项 | 如何验证 |
|---|---|---|
| 4.1 | `.env` 与 `backend/data/` 不入库 | `git check-ignore .env backend/data` 命中即正确 |
| 4.2 | 代码历史无密钥残留 | `git log -p | grep -iE 'sk-|AKIA|ghp_'`（历史泄露需重写，见部署文档 §7） |
| 4.3 | 四通道脱敏启用 | `masking.enabled/broadcast/logs/export=true`（系统页配置） |
| 4.4 | 审计库保留原始事实，展示/导出脱敏 | 导出 JSON 中不应出现 Key 形态；审计库为权威源 |
| 4.5 | 日志不打印密钥 | 抽查 `logs`；Watcher 诊断字段默认掩码 |

## 5. 可靠性/可用性（安全底线）

| # | 自查项 | 如何验证 |
|---|---|---|
| 5.1 | Fail-closed 生效 | 未配置 Watcher 时安全回退拒绝（critical 复核）；超时/断连自动拒绝 |
| 5.2 | 超时预算合理 | 自动研判 20s / Watcher 10s / 人工 60s（可按企业要求调） |
| 5.3 | 无人值守宽限与合格审批人判断生效 | `ops.noViewerGraceSeconds`（默认 20s）；只登录审计只读账户不能阻止拒绝，分组事件只接受该组审批人或管理员 |
| 5.4 | 审批持久化与对账 | 重启 Backend 后待审批可恢复、未确认裁决幂等重放（自检"未确认裁决"） |
| 5.5 | 阻断规则不可被 LLM 放宽 | 地板原则：确定性 deny 先于 Watcher 生效 |
| 5.6 | Pointer 通道认证 | `/pointer` WebSocket 校验 `Authorization: Bearer`（插件 authToken/POINTER_AUTH_TOKEN）；非法连接拒绝并销毁 |
| 5.7 | 强制规则例外免疫 | mandatory 规则不能创建例外；`effective_rules` 不因例外剔除强制规则 |
| 5.8 | 签名审批令牌一次性 | `signed_decision_uses` 台账原子消费，同一令牌重复提交返回 409；前端读取后清除 URL token |

## 6. 审计与合规

| # | 自查项 | 如何验证 |
|---|---|---|
| 6.1 | 审计链完整性校验通过 | "审计概览"或 `GET /api/audit/verify` |
| 6.2 | 关键动作入审计 | 登录/登出、配置保存、规则审批、人工裁决均有记录 |
| 6.3 | 可导出证据包 | `GET /api/audit/export`（JSON/HTML） |
| 6.4 | 留存与归档策略 | 配置外部锚后，通过显式、分批、带签名墓碑的保留接口清理；数据库与锚分别备份 |
| 6.5 | 时间戳可信 | NTP 同步 + 自检"时间偏移" |
| 6.6 | 删除检测有外部锚点 | `AGENTJUDGE_AUDIT_ANCHOR_FILE` 位于独立只追加存储；删除整会话后 `/api/audit/verify` 必须失败，合法保留墓碑除外 |

## 7. 供应链与依赖

| # | 自查项 | 如何验证 |
|---|---|---|
| 7.1 | 依赖锁定 | `backend/uv.lock`、`frontend/package-lock.json`、`adapters/openclaw/package-lock.json` 入库 |
| 7.2 | 定期更新依赖并跑全量测试 | `make test` 全绿后发布 |
| 7.3 | 内网部署镜像源受控 | 离线包在可信构建机产出（deployment §8） |

## 8. 交付前最终检查

- [ ] 部署文档验收清单全部通过
- [ ] 系统自检 8 项无"异常"
- [ ] 审计完整性通过
- [ ] 至少一次"签名审批链接"实测（允许/拒绝各一次）
- [ ] 至少一次"误报反馈"与"规则例外"实测
- [ ] 审计导出文件抽查无敏感明文
- [ ] 备份与恢复演练记录在案

## 9. 已知边界（如实告知甲方）

- 前端固定为静态 SPA，仅使用 React Router 的 `BrowserRouter` 声明式客户端路由，不启用
  React Server Components、SSR、Framework Mode、Action 或 Server Action。2026-08-03
  `npm audit` 对最新 7.18.2 报告的 RSC Action CSRF（GHSA-qwww-vcr4-c8h2）因此不可达；
  上游发布修复版本后仍应立即升级并移除此例外。PostCSS 已固定到 8.5.25 及以上。
- 当前为**固定三角色**模型（管理员 / 审批人 / 审计只读），已支持 OIDC 授权码与
  LDAP 绑定 SSO、按主机组分配审批人、高危事件双人复核、队列优先级/SLA 升级和
  会话级免审；仍未提供自定义角色、按业务系统/CMDB 分派与更细粒度授权策略
  （见 development.md §11）。
- Watcher 依赖外部 LLM 网关；离线/内网部署需企业自建 OpenAI 兼容或 Anthropic 端点。
- 当前版本只支持单个 Backend 运行实例；PostgreSQL 运行租约会拒绝第二实例。审批状态支持
  单实例重启恢复，但横向扩容尚未支持，不能用负载均衡或会话亲和绕过此边界。
