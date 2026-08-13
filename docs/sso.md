# AgentJudge 企业身份对接

本文描述 AgentJudge 的身份模型与接入方式:本地账户、OIDC、LDAP,以及模型服务
(Model Provider)接入。所有环境变量、端点、常量均来自代码实际内容
(`backend/setting/sso.py`、`backend/setting/auth.py`、`backend/setting/model_providers.py`、
`backend/api/auth.py`、`backend/api/providers.py`、`backend/time_budget.py`、
`example/.env.example`)。会话与传输安全细节见 [security.md](security.md),整体架构见
[architecture.md](architecture.md)。

## 1. 两角色模型与权限边界

系统只有两个角色,定义在 `setting/auth.py` 与 `api/auth.py::AuthBoundary`:

| 角色 | 定位 | 权限 |
|---|---|---|
| `admin` | 配置与治理 | 全部读接口 + 用户管理 + 模型服务管理 + 审计保留执行 |
| `auditor` | 事后安全复核 | 只读 + 复核处理,不能做任何配置变更 |

边界实现(`api/auth.py`):

- `require_auth` — 任何有效会话(401: 无会话)。
- `require_auditor` — 角色 ∈ {admin, auditor}(403: 需要审计权限)。
- `require_admin` — 角色 == admin(403: 需要管理员权限)。

实际端点归属(已验证):

- **仅 admin**:`GET/POST /api/users`、`PATCH /api/users/{id}`(停用/启用)、
  `POST /api/users/{id}/reset-password`(`api/auth.py`)、
  `/api/model-providers` 全组(CRUD + `test` + `fetch-models`,`api/providers.py`
  路由级 `require_admin`)、`POST /api/audit/retention/run`(`api/audit.py`)。
- **auditor 及以上**:`GET /api/reviews`、`POST /api/reviews/{id}/resolve`、
  `POST /api/approvals/{host}/{call}/cancel`、`GET /api/watcher/diagnostics`
  (`api/audit.py` 路由级 `require_auditor`)。
- **登录即可读**:台账(`GET /api/events`)、审计导出/校验/会话详情、
  统计、告警、规则命中、保留状态等(`api/audit.py` 其余路由)。

配套约束(`setting/auth.py`):

- **最后管理员保护**:停用或降级最后一位 active admin 会被拒绝
  (`ValueError: cannot deactivate/demote the last active administrator`),
  `set_active`/`set_role` 内 `SELECT … FOR UPDATE` + `COUNT(role='admin' AND active)`
  检查,配合 advisory lock `61824733` 串行化。
- **角色/状态变更即吊销会话**:降级、停用、改密、重置密码都会把所有现存会话
  `revoked_at=NOW()`(`change_password` 保留当前会话)。
- 新建本地用户默认 `auditor`,admin 必须显式指定(`create_user` 默认 role="auditor")。

## 2. 本地账户

### 2.1 首次初始化(二选一)

1. **交互式(推荐)**:
   ```bash
   make admin-init        # = cd backend && uv run python -m admin_init
   ```
   `backend/admin_init.py`:输入用户名(默认 `admin`)与密码两次,校验通过后写入
   `admin_user`;已初始化则拒绝。成功写入 `auth_events(admin_initialized)`。
2. **无人值守一次性导入**:仅当 `admin_user` 表为空时导入一次(`AuthStore.bootstrap_from_environment`):
   ```bash
   AGENTJUDGE_ADMIN_USERNAME=admin
   AGENTJUDGE_ADMIN_PASSWORD=<强密码>   # 旧版兼容: AGENTJUDGE_DASHBOARD_TOKEN 亦可
   ```
   导入后该密码仍可继续改,但不会再自动覆盖;推荐生产环境留空、走交互式,
   避免密码落 `.env`(`example/.env.example` 注释明确此约定)。

初始化并发安全:`initialize()` 事务内 `pg_advisory_xact_lock(61824731)` +
`EXISTS(admin_user)` 检查,重复初始化返回 False。

### 2.2 密码策略与哈希

- 长度 `>= 8`(`_PASSWORD_MIN_LENGTH = 8`)、`<= 256`,明文仅存在于请求与内存。
- 用户名:2–40 个可见字符(拒绝控制字符,`^[^\x00-\x1f\x7f]{2,40}$`)。
- 哈希:`scrypt(N=2^14, r=8, p=1, dklen=32)`,16 字节随机盐,存储格式
  `scrypt$N$r$p$salt$derived`(URL-safe base64),校验用 `hmac.compare_digest` 防时序。
- 用户不存在时仍执行一次 dummy 哈希(`_dummy_hash`)再失败,防用户名枚举。

### 2.3 会话

- `SESSION_TTL_S = 12 * 60 * 60`(12h),存储下限 `SESSION_TTL_MIN_S = 300`(5min),
  `AuthStore.__init__` 取 `max(300, ttl)`。
- 服务端会话表 `admin_sessions`:token 只存 `sha256(token_hash)`;每次访问刷新
  `last_seen_at`;过期清理在 `init()`(`expires_at < NOW() - 1 day`)。
- Cookie:`agentjudge_session`,`HttpOnly + SameSite=strict`,`secure` 在 HTTPS 或
  `AGENTJUDGE_COOKIE_SECURE=1` 时置位,`max_age=43200`(`_set_session_cookie`)。
- 登录限流:同一远端地址 5 次失败/5 分钟(`LOGIN_MAX_FAILURES=5`,
  `LOGIN_WINDOW_S=300`),超限 429;失败/成功/登出/改密等事件写入 `auth_events`
  (`detail` 截断 500 字符)。
- 登出(含会话吊销)会以 WS close code 4000/4001 断开该会话的 viewer 连接。

## 3. OIDC(授权码流程)

### 3.1 环境变量

| 变量 | 必填 | 说明 |
|---|---|---|
| `AGENTJUDGE_OIDC_ISSUER` | 是 | IdP 地址,**必须以 `https://` 开头**,否则 OIDC 整体禁用并告警 |
| `AGENTJUDGE_OIDC_CLIENT_ID` | 是 | 与 ISSUER 同时存在才启用 |
| `AGENTJUDGE_OIDC_CLIENT_SECRET` | 是 | 仅经 TLS 传输 |
| `AGENTJUDGE_OIDC_REDIRECT_URI` | 是 | 需在 IdP 登记为回调,指向 `https://<你的域名>/api/auth/oidc/callback` |
| `AGENTJUDGE_OIDC_SCOPES` | 否 | 默认 `openid profile email` |
| `AGENTJUDGE_OIDC_ADMIN_EMAILS` | 否 | 逗号分隔邮箱(去空格、小写);命中=admin,否则=auditor |

### 3.2 强制 HTTPS

`oidc_enabled()`:ISSUER 非 `https://` → 记 warning 并返回 False;`_oidc_discovery`
与 token 交换同样拒绝非 https issuer。注释明确:**client_secret 与授权码不允许
明文传输**。`httpx` 客户端 `verify=True`、`follow_redirects=True`,
超时 `SSO_HTTP_TIMEOUT_S = 10s`。

### 3.3 流程(端到端)

```
浏览器 GET /api/auth/oidc/authorize
  └─ 生成 state + nonce(token_urlsafe(24)),存内存 {state:(时间,nonce)}
     └─ OIDC_STATE_TTL_S=600s 过期清理;内存上限 500 条(超出淘汰最旧)
     └─ 302 → {authorization_endpoint}?response_type=code&client_id=…&
               redirect_uri=…&scope=…&state=…&nonce=…
IdP 登录 → 302 → GET /api/auth/oidc/callback?code=…&state=…
  └─ state 必须存在且未过期(否则 403)
  └─ POST {token_endpoint} grant_type=authorization_code(code+redirect_uri+secret)
  └─ GET {jwks_uri} → verify_id_token:
       alg 必须 RS256;kid 匹配 JWKS RSA 公钥验签(PKCS1v15+SHA256);
       iss == ISSUER;aud 为字符串等于 client_id,或数组含 client_id
       (数组长度>1 时还需 azp == client_id);exp 未过期
  └─ nonce 匹配(若带)
  └─ 角色映射 → 预置账户 → 建会话 → 303 / 并种 Cookie
```

角色映射(`oidc_role_for`):`claims.email` 小写后命中 `AGENTJUDGE_OIDC_ADMIN_EMAILS`
集合 → `admin`,否则 `auditor`。

### 3.4 SSO 账户预置(`sso:` 命名空间)

`_provision_sso_user(username, role)`:

- 用户名取 `preferred_username || email || sub`,截断 40 字符,加前缀
  `sso:{username}`(再次截断 40)——本地用户名与 SSO 身份完全隔离,不会撞名。
- 首次登录自动开立本地账户,密码为随机值(`token_urlsafe(24)`,不可用于登录),
  角色按映射写入;已存在但角色变化 → `set_role` 同步(并吊销其旧会话)。
- 账户被停用(`active=false`)→ 403"SSO 账户不可用";本地停用即封禁 IdP 侧登录。
- OIDC 失败路径:404(未启用)/503(discovery 失败)/403(状态无效或过期、
  校验失败、账户不可用)。

### 3.5 示例配置

```bash
# example/.env.example 中企业 SSO 段
AGENTJUDGE_OIDC_ISSUER=https://login.example.com/realms/corp
AGENTJUDGE_OIDC_CLIENT_ID=agentjudge
AGENTJUDGE_OIDC_CLIENT_SECRET=change-me
AGENTJUDGE_OIDC_REDIRECT_URI=https://judge.example.com/api/auth/oidc/callback
AGENTJUDGE_OIDC_SCOPES=openid profile email
AGENTJUDGE_OIDC_ADMIN_EMAILS=ops@example.com,sec@example.com
```

## 4. LDAP(绑定认证)

### 4.1 环境变量

| 变量 | 必填 | 说明 |
|---|---|---|
| `AGENTJUDGE_LDAP_URL` | 是 | **只接受 `ldaps://`**,否则 LDAP 整体禁用并告警 |
| `AGENTJUDGE_LDAP_BASE_DN` | 是 | 与 URL 同时存在才启用 |
| `AGENTJUDGE_LDAP_BIND_TEMPLATE` | 否 | 默认 `uid={username},{base_dn}`;支持 `{username}`/`{base_dn}` 占位 |
| `AGENTJUDGE_LDAP_ADMIN_DNS` | 否 | 管理员 DN 列表,**分号分隔**(DN 内含逗号),大小写不敏感 |

### 4.2 强制 ldaps + 证书校验

`ldap_enabled()`:URL 非 `ldaps://` → warning + 禁用(注释:绑定口令不允许明文传输)。
`authenticate_ldap` 用 `ldap3.Server(url, tls=Tls(validate=ssl.CERT_REQUIRED))` —
**必须校验目录服务器证书**,防 MITM 窃取绑定口令;`receive_timeout=
SSO_LISTENER_TIMEOUT_S = 8s`、`auto_bind=True`。任何异常 → None(认证失败)。

### 4.3 绑定与角色映射

1. `user_dn = BIND_TEMPLATE.format(username=username, base_dn=base_dn)`。
2. 以 `user_dn` + 用户口令绑定;成功后计算角色:
   `user_dn`(小写)∈ `AGENTJUDGE_LDAP_ADMIN_DNS`(小写集合)→ `admin`,否则 `auditor`。
3. 返回 `{username, dn, role}` → 与 OIDC 相同的 `_provision_sso_user` 预置
   (`sso:` 前缀账户)。

`POST /api/auth/ldap` 与其他登录一样受限流保护(5 次/5 分钟);LDAP 认证在线程池
执行(`asyncio.to_thread`),不阻塞事件循环。

### 4.4 示例配置

```bash
AGENTJUDGE_LDAP_URL=ldaps://ldap.example.com:636
AGENTJUDGE_LDAP_BASE_DN=ou=people,dc=example,dc=com
AGENTJUDGE_LDAP_BIND_TEMPLATE=uid={username},{base_dn}
AGENTJUDGE_LDAP_ADMIN_DNS=uid=opsadmin,ou=people,dc=example,dc=com;uid=secadmin,ou=people,dc=example,dc=com
```

## 5. 模型服务接入

模型服务注册表(`setting/model_providers.py`)让 Watcher 的 LLM 调用统一走
"服务 + 模型" 两级配置,密钥与配置分离。

### 5.1 数据与凭据

- 表 `model_providers`(`store/baseline.sql` 迁移):`id, name, api_format,
  base_url, models(jsonb), models_fetched_at, enabled, version, created_at, updated_at`。
- **API 密钥不落本表**:复用 CredentialStore 信封加密(凭据名
  `CREDENTIAL_PREFIX + provider_id` = `model_provider:{id}`,
  `CREDENTIAL_PREFIX = "model_provider:"`);删除 provider 时同步 revoke 凭据,
  凭据写入失败时补偿删除半成品行。
- 校验:`name` ≤ 80 字符;`api_format` ∈ {`openai`, `anthropic`}(`_API_FORMATS`);
  `base_url` 须匹配 `^https?://[^\s]+$` 且无空格;`api_key` 必须 ASCII
  (会放进 `Authorization` 头,httpx 按 ascii 编码 header,非 ASCII 在保存阶段拒绝)。
- 更新带乐观锁:`version` 不匹配 → 409"模型服务已被其他管理员修改"。

### 5.2 内置默认与本地服务

- `BUILTIN_DEFAULT`:DeepSeek(`id=builtin-deepseek`, `api_format=openai`,
  `base_url=https://api.deepseek.com`);`ensure_default()` UPSERT,开箱即用,
  但**密钥不内置**,在模型服务页填写。
- `PLACEHOLDER_KEY = "local"`:本地无鉴权服务(如 Ollama)的占位 api_key —
  SDK 要求非空 key,占位值仅用于通过调用,不代表真实密钥。

### 5.3 API(全部 admin-only,`/api/model-providers`)

| 方法/路径 | 说明 |
|---|---|
| `GET ""` | 列表(含 `credential_configured`,不带密钥) |
| `POST ""` | 创建(name/apiFormat/baseUrl/apiKey),api_key 掩码值视为未提供 |
| `PUT /{id}` | 更新(需 body.version 乐观锁;可 enabled/停用) |
| `DELETE /{id}` | 删除 + revoke 凭据;若 watcher 正引用该 provider → 清空 provider_id 回手工模式 |
| `POST /{id}/test` | 连通性探测:SDK `models.list()`,失败 400(错误截断 300 字符) |
| `POST /{id}/fetch-models` | 拉取模型目录 → 落库 `models`/`models_fetched_at` → 刷新运行时客户端 |

探测客户端:按 api_format 选 `OpenAIClient`/`AnthropicClient`,
`timeout=WATCHER_PROBE_TIMEOUT_S=10s`、`max_retries=0`,key 为空用占位密钥。

### 5.4 Watcher 关联解析

- `resolve_watcher_runtime(wcfg, …)`:watcher 配置带 `provider_id` 且 provider
  存在且启用 → 用 provider 的 `base_url/api_format/apiKey` 覆盖运行时配置
  (apiKey 为空 → 占位密钥 `local`);provider 缺失/停用 → 清空 `provider_id`
  回到手工模式(手工 baseUrl/apiKey 原样保留)。
- `build_model_client_mapping`:每个模型以 `{provider_id}::{model_id}` 可寻址
  (碰撞安全);裸 `model_id` 仅在全库唯一时保留,歧义时标记
  `{"ambiguous": true}`。`refresh_model_clients` 由 DB 真相重建 watcher 客户端映射
  (启用 provider + 解密 key 或占位),在创建/更新/删除/拉取模型后调用。

### 5.5 示例配置

```bash
# 模型服务在 Web 界面(系统 → 模型服务)配置,无专属环境变量;
# 如需首次无人值守,可先建 DeepSeek 占位再填 key:
#   POST /api/model-providers
#   {"name":"DeepSeek","apiFormat":"openai",
#    "baseUrl":"https://api.deepseek.com","apiKey":"sk-..."}
# 本地 Ollama: baseUrl=http://127.0.0.1:11434/v1, apiFormat=openai,
#   apiKey 留空 → 运行时使用占位密钥 "local"
```

## 6. 环境变量速查

| 变量 | 用途 | 默认 |
|---|---|---|
| `AGENTJUDGE_ADMIN_USERNAME` / `AGENTJUDGE_ADMIN_PASSWORD` | 首次无人值守导入 | admin / 空 |
| `AGENTJUDGE_DASHBOARD_TOKEN` | 旧版兼容的初始密码来源 | 空 |
| `AGENTJUDGE_COOKIE_SECURE=1` | 非 HTTPS 下强制 Cookie Secure | 关闭 |
| `AGENTJUDGE_OIDC_*` | OIDC(见 §3) | 全空=关闭 |
| `AGENTJUDGE_LDAP_*` | LDAP(见 §4) | 全空=关闭 |
| `AGENTJUDGE_AUDIT_RETENTION_DAYS` | 审计保留默认窗口(见 capacity.md) | 90 |

SSO 全部通过环境变量启用,未配置时完全关闭,不影响本地登录(`setting/sso.py` 头注释)。
