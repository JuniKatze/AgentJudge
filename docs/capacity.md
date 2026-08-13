# AgentJudge 容量与性能预算

本文汇总 AgentJudge 的资源边界、性能基线与容量规划依据。所有数字均来自
`backend/time_budget.py`(单一事实源)、`backend/transport/hub.py`、
`backend/api/ledger.py`、`backend/audit/store.py`、
`backend/tests/test_ledger_performance.py` 与相关调用点。运行语义见
[architecture.md](architecture.md),数据保留与审计可验证性见 [security.md](security.md)。

## 0. 常量总表

| 常量 | 值 | 来源 |
|---|---|---|
| `WATCHER_CONCURRENCY_MIN/MAX/DEFAULT` | 1 / 20 / 5 | `time_budget.py` |
| Watcher 等待队列上限 | 100 | `watcher/watcher.py` `queue_limit=100` |
| Watcher 模型调用超时 | 10.0s(`WATCHER_PROBE_TIMEOUT_S`) | `time_budget.py` |
| ViewerHub 广播缓冲 | 400 条(有界 deque) | `transport/hub.py` `ViewerHub(history=400)` |
| 广播超时 | 5.0s(`BROADCAST_TIMEOUT_S`) | `time_budget.py` + `hub.py` |
| 决策 ACK | 0.75s × 2 次(`ACK_TIMEOUT_S`/`ACK_ATTEMPTS`) | `time_budget.py` + `transport/cluster.py` |
| 台账窗口 | 1h / 24h / 7d | `api/ledger.py` `WINDOWS` |
| 台账默认页大小 | 200 条/页 | `api/ledger.py` `load_ledger(limit=200)` |
| 台账 API 层页上限 | 500(`_MAX_PAGE_SIZE`) | `api/ledger.py` |
| 台账查询层单源上限 | 5000 行(`max(1, min(limit, 5000))`) | `audit/runtime_queries.py`、`supervision/approval_store.py` |
| 审计保留默认 | 90 天(`AUDIT_RETENTION_DAYS_DEFAULT`) | `time_budget.py` + `api/audit.py` |
| 审计保留可配范围 | 1–3650 天 | `audit/store.py` `retention_status` / `api/audit.py` `_retention_days` |
| 保留单批清除上限 | 1000 会话/批 | `audit/store.py` `purge_before(limit=1000)` |
| 完整性校验间隔 | 默认 300s,下限 30s | `audit/store.py` `max(30.0, float(AGENTJUDGE_AUDIT_VERIFY_INTERVAL_SECONDS or 300))` |
| 登录限流 | 5 次失败/5 分钟/远端 | `time_budget.py` `LOGIN_MAX_FAILURES`/`LOGIN_WINDOW_S` |
| OIDC state 内存上限 | 500 条,TTL 600s | `api/auth.py` |

## 1. Watcher 并发与队列

`watcher/watcher.py::evaluate` 的资源边界由三层组成(**无 wall-clock 总时限**,
慢但健康的 LLM 不被掐断;唯一硬超时是单次模型调用 10s):

1. **有界队列**(`queue_limit=100`,构造默认):`_waiting >= queue_limit` →
   立即 fail-closed 拒绝,reason `watcher_queue_full`,failure `queue_full`。
   队列满时**安全回退阻断**(deny),不会排队堆积。
2. **并发槽**(`asyncio.Semaphore`,默认 5,`set_concurrency` 运行时调整):
   同时最多 N 个 LLM 研判在跑;`WATCHER_LIMITS["concurrency"] =
   {min:1, max:20, default:5}` 是管理面可配范围,超出按 `clamp_int` 钳制。
3. **每会话串行锁**:同一 session_id 的工具调用逐个研判,保证同会话
   PreContext/台账一致性与审计链顺序;锁在调用结束后释放并回收。

配置变更路径(`api/providers.py::delete_provider`、配置更新)会调用
`state.watcher.configure(runtime)` + `set_concurrency(runtime["concurrency"])`,
运行时生效。

**要点**:并发槽决定 LLM 侧吞吐上限,队列上限决定瞬时尖峰容忍度。默认 5 并发
意味着 LLM 平均 10s/次时系统吞吐约 0.5 次研判/s;队列 100 只缓冲等待,不执行。

## 2. 传输预算

`transport/hub.py::ViewerHub`(浏览器 viewer 广播):

- 事件缓冲 `deque(maxlen=400)`:新 viewer 加入时 `snapshot()` 回放最近 400 条
  事件(`protocolVersion: 1` 包裹);`approval_progress`/`approval_resolved`
  按 `hostId+toolCallId` 去重后入队,缓冲有界、无泄漏。
- 广播超时 `BROADCAST_TIMEOUT_S = 5.0s`:`asyncio.wait_for(gather(…))` 整轮超时
  → 丢弃全部 viewer 并记 warning;单个 viewer send 抛异常 → 只丢弃该连接。
  慢 viewer 不会拖垮后续广播。

决策投递(`transport/cluster.py`):`deliver_decision` 用 decisionId 绑定 ACK
future,每次等待 `ACK_TIMEOUT_S = 0.75s`,共 `ACK_ATTEMPTS = 2` 次,超时返回
`acknowledged=false, reason=ack_timeout`(上游按 fail-closed 处理,见
architecture.md §2)。最坏投递延迟预算 ≈ 2 × 0.75s + 重连余量;主机断连立即返回
`host_disconnected`。

## 3. 台账分页(keyset)性能

`api/ledger.py::load_ledger` 是仪表盘读模型,三个事实源
(approval_states / tool_calls / model_runs)按 `_SOURCE_RANK`
(approval=4 > tool=3 > api=2)在内存按 `(timestamp, rank, id)` 降序合并去重。

- 窗口 `1h/24h/7d`;默认 200 条/页,API 层钳制上限 500(`_MAX_PAGE_SIZE`);
  底层三个查询各自 `limit+1` 且单源上限 5000 行 —— **200 页大小 + 5000
  查询上限**共同防止单页放大。
- 键集(keyset)游标:base64(JSON `{ts,rank,id,since,until,range}`),`<=2048`
  字符;翻页用 `(ts,rank,id) < cursor` 条件走索引,无 OFFSET 深翻页。
- 游标过期策略:窗口不匹配、`since > now`、`until-since > 窗口+5min`、
  `now-until > 4h`(翻页宽限期)任一成立 → 400"cursor is expired"(前端提示
  重新加载),防陈旧书签返回漂移数据。
- 事务:`repeatable_read + readonly`,三次查询 + `COUNT(*)` 可用量估计在
  同一快照内,天然适合只读副本。

**性能证据**(`tests/test_ledger_performance.py`,pytest.mark.slow):
预置 12,000 行 `tool_calls` + 8,000 行 `model_runs`(共 20,000 可用事件),
`load_ledger("7d", limit=200)` 首页断言 `available==20000`、`count==200`、
`truncated==True`、`next_cursor` 存在、**耗时 < 3.0s**;第二页与首页键集
完全不相交(游标稳定)。测试同时 `EXPLAIN` 断言走 `idx_tool_calls_ledger`
(`tool_calls(ts_at DESC, id DESC) WHERE ts_at IS NOT NULL`,迁移
`2026-08-09-indexed-ledger-timestamps`,`model_runs` 同型索引 + `approval_states`
`ledger_id` 唯一/索引)。**前提**:ts_at 时间戳索引必须在位,否则退化为顺序扫。

## 4. 审计保留与完整性

- 保留默认 90 天(`AUDIT_RETENTION_DAYS_DEFAULT`),配置窗口
  `AGENTJUDGE_AUDIT_RETENTION_DAYS`;**可配 1–3650 天**
  (`retention_status`/`_retention_days` 均 `max(1, min(3650, n))`);启动时**不
  自动删除**(`.env.example` 注释明确)。
- `GET /api/audit/retention` 只报告不删除;`POST /api/audit/retention/run`
  (仅 admin)执行清除,`body.limit ≤ 1000` 会话/批,cutoff 取
  `COALESCE(ended_at, started_at)`,**必须先写签名 `retention_tombstone` 锚点再删**
  (安全语义见 security.md §3)。
- 完整性校验:`verify_integrity` 全量重算 HMAC 链 + 双锚点比对;后台监控默认
  每 300s 一次,`AGENTJUDGE_AUDIT_VERIFY_INTERVAL_SECONDS` 可调,**下限 30s**
  (`max(30.0, configured)`);`verify_readiness` 为 O(1) 轻量校验(最新 tip vs
  锚点),供探活/启动用。校验结果缓存(`cached_integrity`),`_integrity_lock`
  串行化,全量校验期间不并发。

## 5. 存储增长估算

每次被监督的工具调用(无论 allow/deny)产生(`audit/store.py::record`):

| 写入 | 量级 | 说明 |
|---|---|---|
| `tool_calls` 行 | **≈1–2 KB/行** | 含 `args`(工具参数 JSON)、`watcher_reasoning`、`watcher_reason`、`final_reason`、`rule_versions`、`agent_trace`(JSONB,随 Agent 循环轮次增长) |
| `audit_tips` 行 | 摊薄可忽略 | 每会话 1 行(`count`+`tip`+MAC),随调用只更新 |
| 外部锚点文件行 | ≈0.2 KB/行 | 纯链尾证明:`{"v":1,"type":"tip","ts":…,"session_id":…,"count":…,"tip":<64hex>}` |
| `model_runs` 行 | ≈0.3–0.5 KB/次 LLM 调用 | 每个研判至少 1 次,降级/多轮更多(provider/model/phase/intent) |

估算思路(把常量当事实、均值当假设):

```
每天 ≈ 调用数 × (1.5 KB 审计行 + 0.2 KB 锚点 + 0.4 KB 模型行) ≈ 2.1 KB/调用
90 天窗口存量 ≈ 日均调用数 × 2.1 KB × 90
```

例:1 万次调用/天 → ~21 MB/天 → 90 天存量 ≈ **1.9 GB**(不含索引膨胀与
`approval_state_changes`/`dataflow_edges`/`watcher_diagnostics` 等辅助表)。
审计导出(JSON/HTML)大小与 `agent_trace` 深度强相关。需要精确数字时:
`tool_calls` 的 `pg_column_size` 均值 + `model_runs` 行数即可构成校准公式。

## 6. PostgreSQL 建议

写路径事实(`audit/store.py`、`supervision/approval_store.py`):

- 审计 `record()` 在一个事务内串行化:**全局锚点锁**
  `pg_advisory_xact_lock(hashtextextended('agentjudge:audit-anchor', 0))` +
  **每会话锁** `hashtextextended(session_id, 0)`,随后外部锚点 fsync 追加 —
  锚点写入失败整个事务回滚。**所有写入者按锚点顺序提交是设计约束**
  (防跨副本分叉),因此:
  - **写必须单主**:不要部署双主/多主写;锚点锁会把并发写压成串行,
    吞吐上限 ≈ 1 / 单事务耗时(含 fsync)。
  - 跨进程共享锚点卷时,`_shared_anchor_guard` 用会话级
    `pg_advisory_lock` 协调校验/变更(注释明示:不依赖本地文件锁语义)。
- 读路径:台账/统计/复核/导出是只读(`repeatable_read readonly`),可放
  **异步流复制副本**;审计写、`approval_states.reserve`
  (`pg_advisory_xact_lock` 原子保留 toolCallId)必须在主库。
- 建议:副本延迟用 WAL 落点监控;锚点文件所在卷与 PG 数据卷分离且各自备份
  (security.md §4);`idx_tool_calls_ledger` 等 keyset 索引是台账性能前提
  (§3),迁移 `2026-08-09-*` 后自动存在。
- 连接池:写路径频繁取连接(每 record 一个事务),按 `WATCHER_CONCURRENCY × 2 +
  读并发` 规划池大小;advisory lock 是事务级,不占连接。

## 7. 扩容路径

| 方向 | 手段 | 依据与边界 |
|---|---|---|
| **横向(读)** | 增加异步只读副本,台账/统计/复核/导出流量全部走副本 | 读路径 `repeatable_read readonly`;写仍单主(§6) |
| **横向(实例)** | 多后端实例共享 PG + 锚点卷,reader 负载均衡 | 跨进程锚点协调已有 `pg_advisory_lock` 机制;各实例 ViewerHub 缓冲独立(400/实例) |
| **纵向(并发)** | 提升 `WATCHER_CONCURRENCY`(1–20) | 队列满/`watcher_queue_full` 频发时先升并发;受 LLM 限流与 PG 写吞吐制约 |
| **纵向(存储)** | 容量随保留天数线性增长 | 90 天 ≈ 2.1 KB/调用(§5);缩短保留需显式 retention 运行 |
| **不缩放项** | 锚点串行写、每会话 HMAC 顺序 | 设计约束,不能靠加机器突破 |

其它有界内存结构(容量参考,均已验证):登录失败记录(内存,按远端)、OIDC
state(500)、`engine/capabilities.py` PriorDenial 容量 5000、Watcher 历史
`max_sessions=1000`、`supervision/pipeline.py` `_versions` 上限 10000(超限淘汰
最旧一半)、`_session_allows` 上限 5000。这些边界防止常驻内存随负载无界增长。
