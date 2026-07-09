# AgentJudge 新前端方案书

## 1. 目标

在不动现有后端、不删旧前端的前提下，新建一个**集群管理控制台**（`frontend-v2/`），聚焦主机注册、连接状态、实时流量和集群级指标。旧前端保留为 Skill 体检 / 审计追溯 / 规则治理的专用面板，两个前端并存。

## 2. 与后端的关系

完全复用现有后端接口，开发期间不新增后端路由。

```
浏览器                       Vite Dev Server (:5174)    AgentJudge 后端 (:8000)
fetch('/api/stats')  ──▶   proxy ─────────────────────▶  GET /api/stats
new WebSocket('/ws') ──▶   proxy ─────────────────────▶  WS  /ws
```

生产构建后由后端 serve 静态文件（与旧前端相同方式）。

## 3. 技术栈

| 层 | 选项 | 原因 |
|---|---|---|
| 框架 | React 19 + TypeScript | 沿用旧前端、类型安全 |
| 路由 | react-router-dom v7 | 与旧前端一致 |
| 样式 | Tailwind CSS 3 | 快速开发，无额外设计系统依赖 |
| 图表 | recharts | 旧前端已引入，主体检/流量页会用 |
| 请求 | 原生 fetch + WebSocket | 无额外依赖，接口量不大 |
| 构建 | Vite 8 | 与旧前端一致 |

## 4. UI 风格

运营仪表盘风格：浅灰底 + 白卡片 + `#1677ff` 主色，参考 Ant Design 调色板。

```
#1677ff  主色（按钮、链接、选中态）
#f0f2f5  页面背景
#ffffff  卡片/表格背景
#52c41a  在线/成功
#faad14  警告
#ff4d4f  危险/拒绝
#d9d9d9  离线/禁用
```

不做暗色主题（v1），不引入组件库（纯 Tailwind 手写组件）。

## 5. 页面结构

```
/                集群总览
/hosts           主机列表
/hosts/:id       主机详情
/traffic         实时流量
```

### 5.1 `/` 集群总览

- 顶部 4 个 KPI 卡片：主机总数、在线数、今日工具调用数、今日拦截数
- 下方主机网格（卡片展示：名称、地址、连接状态指示灯、今日调用/拦截数字、最后活跃时间）
- 点击卡片 → 跳转 `/hosts/:id`

### 5.2 `/hosts` 主机列表

- 搜索框（按名称/地址过滤）
- 状态筛选（全部/在线/离线）
- 表格：名称、地址、状态指示灯、今日调用数、拦截率、最后活跃时间、操作按钮
- 操作：连接、断开、重命名、删除
- 顶部「注册主机」按钮 → 弹出注册模态框（名称、地址、token）

### 5.3 `/hosts/:id` 主机详情

- 顶栏：主机名称 + 状态 + 返回按钮
- 指标区域（调用数、拒绝数、拦截率、LLM 成功率）
- 连接日志（最近 20 条连接/断开事件，时间倒序）
- 配置区域（只读展示当前配置，基本操作：重命名、修改地址/token、启停）

### 5.4 `/traffic` 实时流量

- 纯只读观察页，不参与审批
- 左侧：实时工具调用流（滚动列表，显示主机名、工具名、参数摘要、裁决结果、时间）
- 右侧：LLM 调用流（模型名、token 用量、延迟）
- 顶部状态栏：已连接仪表盘数、每秒事件数

## 6. WebSocket 消息使用

复用现有 `WsMessage` 联合类型（`frontend-old/src/lib/types.ts`），新前端只订阅以下消息类型：

| 消息类型 | 用途 |
|---------|------|
| `host_status` | 更新主机连接状态（绿色/灰色指示灯） |
| `approval_request` | 实时流量页：记录工具调用等待审批 |
| `approval_resolved` | 实时流量页：记录最终裁决结果 |
| `llm_input` + `llm_output` | 实时流量页：记录 LLM 调用详情 |
| `model_call_ended` | 更新 LLM 调用成功率、延迟统计 |
| `snapshot` | 新连接时回放近期事件 |

不处理 `approval_decision`（不发送审批决策），不处理 `skill_violation`、`dataflow_edge`（暂不接入 Skill 相关能力）。

## 7. REST API 使用

| 端点 | 方法 | 用途 |
|------|------|------|
| `/hosts` | GET | 获取主机列表 |
| `/hosts` | POST | 注册新主机 |
| `/hosts/:id` | PUT | 更新主机信息 |
| `/hosts/:id` | DELETE | 删除主机 |
| `/hosts/:id/connect` | POST | 连接主机 |
| `/hosts/:id/disconnect` | POST | 断开主机 |
| `/api/stats` | GET | 获取集群统计 |

暂不使用：`/config`、`/api/policy`、`/api/audit/*`、`/api/rules/*`、`/api/skills/*`（这些是旧前端的功能域）。

## 8. 文件结构

```
frontend-v2/
├── index.html
├── package.json
├── tsconfig.json
├── vite.config.ts
├── tailwind.config.ts
├── postcss.config.js
├── src/
│   ├── main.tsx                  # 入口
│   ├── App.tsx                   # 路由 + 布局外壳
│   ├── index.css                 # Tailwind 基础 + 全局样式
│   ├── lib/
│   │   ├── types.ts              # 复用的消息/主机类型定义
│   │   ├── api.ts                # REST 请求封装
│   │   └── ws.ts                 # WebSocket hook
│   ├── components/
│   │   ├── Layout.tsx            # 侧边栏 + 顶栏布局
│   │   ├── StatusDot.tsx         # 连接状态指示灯
│   │   ├── KpiCard.tsx           # KPI 数据卡片
│   │   ├── HostCard.tsx          # 主机网格卡片
│   │   ├── HostTable.tsx         # 主机列表表格
│   │   ├── RegisterModal.tsx     # 注册主机模态框
│   │   ├── SearchBar.tsx         # 搜索/筛选
│   │   └── TrafficStream.tsx     # 实时流量流组件
│   └── pages/
│       ├── Overview.tsx          # 集群总览 /
│       ├── HostList.tsx          # 主机列表 /hosts
│       ├── HostDetail.tsx        # 主机详情 /hosts/:id
│       └── Traffic.tsx           # 实时流量 /traffic
```

## 9. 实施步骤

| 步骤 | 内容 | 预计工作量 |
|------|------|-----------|
| 1 | 初始化 Vite + React + Tailwind 脚手架 | 10 min |
| 2 | 配 Vite proxy 指向 `localhost:8000`，验证 `/api/stats` 能通 | 5 min |
| 3 | 写 `Layout` + 路由 + 侧边栏导航 | 20 min |
| 4 | 写 `api.ts`（主机 CRUD + stats）+ `ws.ts`（WebSocket hook） | 30 min |
| 5 | 集群总览页（KPI 卡片 + 主机网格） | 30 min |
| 6 | 主机列表页（表格 + 搜索 + 注册模态框） | 40 min |
| 7 | 主机详情页（指标 + 连接日志 + 配置） | 40 min |
| 8 | 实时流量页（双列流） | 30 min |

总计约 3-4 小时，全部为前端代码，后端不动。
