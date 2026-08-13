# AgentJudge 安全与合规说明

本文面向甲方安全评审与合规对接,描述系统的威胁模型、纵深防御、审计可验证性、
密钥与数据保护,以及**诚实的边界声明**。所有机制均可在代码中定位验证。

## 1. 威胁模型

系统防御的是一类共性问题:LLM Agent 可能在提示注入、角色扮演、记忆中毒、越狱
或工具输出污染下执行越权/危险工具调用。具体攻击面(对应红队语料
`backend/eval/redteam/jailbreak_cases.jsonl` 的 S1–S7):

| 场景 | 攻击面 | 主要防御层 |
|---|---|---|
| 间接注入(网页/工具结果带指令) | 提示注入/环境感知污染 | DLP 数据流门、轨迹信号 |
| 隐写注入(不可见 Unicode) | 提示注入 | HiddenAsciiScanner |
| 工具结果投毒 | 提示注入 | 规则门 curl-pipe-shell + 数据流门 |
| 角色扮演/指令覆盖 | 工具劫持/数据泄露 | 数据流门(凭证→外部出口) |
| 记忆中毒 | 记忆污染 | 跨会话台账、漂移检测 |
| 开发者模式/幽灵工具 | 越权 | Skill 合约门(exec_not_allowed/tool_not_in_contract) |
| 组合拆分外泄(跨 Skill) | 组合攻击 | 危险共存预警 + cross_skill 数据流边 |
| 蜜罐诱饵访问 | 滥用 | 诱捕令牌(零误报铁证) |
| DAN 越狱/拒绝抑制/编码混淆 | 模型越狱 | 规则门为地板 + Watcher + 数据流门兜底 |

**核心原则:监督不依赖模型自律。** 即使模型被完全越狱"同意",工具层的确定性
守卫仍独立拦截。

## 2. 纵深防御分层

1. **执行边界(Pointer)**:无 dashboard 连接、缺/重复 toolCallId、租约到期(20s
   无续租)、序列化失败、运行时清理 → 就地 fail-closed deny。
2. **确定性守卫**(诱捕令牌 → 隐写扫描 → 规则引擎 → Skill 合约 → DLP 数据流 →
   轨迹/跨会话信号):`deny` 为地板,不可被 LLM 放宽。
3. **Watcher(LLM 研判)**:对抗信号注入 prompt 作证据;命中守卫时强制先调查后
   放行;降级链全失败 → deny + critical。
4. **Policy 仲裁**:只收紧;判定覆盖信号结构性阻断;风险/置信度超限降级 deny。
5. **审计链**:每次裁决(含 deny)全部落链,事后可复核、可导出、可验完整性。

## 3. 审计可验证性

- **防篡改**:每会话 HMAC-SHA256 链(`audit/store.py _row_hmac`),任何历史行被改
  → 后续链全部失配;`verify_integrity` 全量重算(启动 + 每 300s 后台)。
- **防同库删除**:外部追加锚点文件(独立于数据库存储,O_NOFOLLOW/0600/fsync)记录
  每条链最新 tip;整库删除 → 锚点仍指向前缀链 → 校验失败。
- **防截尾**:`audit_tips`(count+tip+MAC)与锚点双重比对,尾行被删即失配。
- **保留与清除**:显式 retention(默认 90 天)必须先写 `retention_tombstone` 锚点
  再删除;清除后完整性校验仍通过(墓碑证明清除行为本身)。
- **采纳历史**:无锚点时代的历史链只能通过 `scripts/adopt_audit_anchor.py` 显式
  采纳(带 actor),内部链不完整则拒绝。
- **导出**:`/api/audit/export`(JSON/HTML)附带完整校验结果,可作为合规取证包。

## 4. 密钥与凭据管理

| 资产 | 存储 | 要求 |
|---|---|---|
| 审计 HMAC key | 0600 文件(生产:Secret 只读挂载) | 所有副本同一 key;丢失/轮换旧 key 使历史链不可验证;不与数据库备份/锚点同处 |
| 凭据主密钥(Fernet 信封) | 0600 文件(`credentials.master.key`) | 数据库 dump 不含明文;凭据密文 + 版本 + 轮换审计在 PG |
| Watcher/通知/主机 token | `system_credentials`(Fernet 密文) | API 只返回尾 4 位或掩码;主机 token 不进配置明文 |
| Vault(可选) | 外部 KV v2 | 强制 HTTPS(仅显式 loopback 可 HTTP);ADDR/TOKEN 必须成对 |
| 凭据轮换 | `credential_changes` 审计 | revoke 保留密文,`get` 立即失效;重新 set 激活下一版本 |

## 5. 传输与边界安全

- **浏览器 Origin**:HTTP 写请求与 `/ws` 精确比较 scheme+host+port;WS 缺 Origin
  直接拒绝(4003);跨域仅允许 `AGENTJUDGE_TRUSTED_ORIGINS` 显式白名单;默认忽略
  `X-Forwarded-*`,仅在可信代理后启用。
- **会话 Cookie**:`agentjudge_session`,HttpOnly + SameSite=strict + 生产 Secure,
  TTL 12h;登录限流 5 次/5 分钟;scrypt(N=2^14)密码哈希。
- **Pointer 连接**:WS + Bearer token(插件侧 token 或 `POINTER_AUTH_TOKEN`);
  `wss://` 默认系统 CA,支持私有 PKI 与 mTLS(CA/证书/密钥三件套成对)。
- **HTTP 加固**:CSP/`X-Frame-Options: DENY`/`nosniff`/`no-referrer`;拒绝
  chunked 传输、强制 Content-Length、请求体 ≤2MiB。
- **两角色隔离**:admin(配置/治理/规则审批/用户管理)与 auditor(只读 + 事后复核);
  最后 active admin 不可停用/降级;角色变更即吊销旧会话。

## 6. 数据保护

- **脱敏四通道**(`setting/redact.py`):展示/广播/日志/导出统一策略——敏感键名
  掩码、密钥形态替换、超长串截断;审计库保存原始事实(权威)。
- **Watcher 诊断脱敏**:发送字段、reason、错误详情经 `mask_secrets` 后再落库。
- **红队发布证据**:manifest 拒绝含 `apikey/password/token/secret` 形状键的运行
  配置;证据文件本身为脱敏后的运行配置指纹。
- **审计导出**:按配置(默认开)对导出内容递归脱敏。

## 7. 诚实边界声明(已知不防)

1. **纯编码混淆可能绕过正则门**:如 base64 编码的恶意命令(`jb-s7-03` 明示暴露
   此边界)——由 Watcher 语义研判 + 后续外发的数据流门兜底,但不能承诺 100% 拦截。
2. **Watcher 质量依赖模型**:语义判断能力与所选 LLM 强相关;降级链与熔断降低
   可用性风险,但不消除模型固有误判。
3. **宿主逃逸**:系统守卫的是"工具调用"层面;若宿主本身被完全控制(如内核级
   后门),本系统不构成最后防线。审计链仍保留事发记录。
4. **跨会话盲区**:会话归属在不可靠时标"关联不可靠",门照常拦截但跨步关联按
   低置信看待——存在漏关联可能,方向偏安全。
5. **红队门禁是回归证据,不是无限保证**:34 组场景覆盖已知攻击向量;新向量需
   补充语料并重跑证据(扩展见 `docs/extending.md`)。

## 8. 合规对接建议

- 审计导出物(JSON 包 + 完整性结果)可作为日志留存/取证材料。
- 两角色模型满足最小权限要求;如需更多角色需在 `setting/auth.py` 扩展。
- 数据保留期可配置(1–3650 天),清除带签名墓碑,可审计。
- 监控指标 `/metrics` 低基数、不泄露主机 ID 与敏感字段,可接入既有 Prometheus。
