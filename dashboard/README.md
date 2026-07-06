# Supervision Dashboard

集中式 OpenClaw 集群安全管控平台的 Dashboard。Python + aiohttp 后端,React + Vite + Tailwind 前端(Spotify 暗色指挥中心主题)。

## 一次性准备

后端环境用 [uv](https://github.com/astral-sh/uv)(`pyproject.toml` 已配清华镜像 + 禁 GitHub Python 下载,避免国内网络卡住):

```bash
cd dashboard
uv sync                 # 创建 .venv 并安装依赖
```

前端依赖:

```bash
cd dashboard/web
npm install             # 建议先 npm config set registry https://registry.npmmirror.com
```

配置(密钥只放这里,已 gitignore):

```bash
cp data/.env.example data/.env
# 编辑 data/.env,至少填入 SUPERVISION_WATCHER_API_KEY
```

## 运行

### 生产 — 单服务(aiohttp 托管 React 构建)

```bash
cd dashboard
npm --prefix web run build      # 构建前端到 web/dist
uv run python server.py         # → http://localhost:3001
```

### 开发 — 前端热更新(两个终端)

```bash
# 终端 1:后端 API + WebSocket
cd dashboard && uv run python server.py

# 终端 2:前端 dev server(Vite :5173,自动代理 /ws + REST 到 :3001)
cd dashboard/web && npm run dev  # → http://localhost:5173
```

## 目录结构

```
dashboard/
├── server.py            # 薄入口:装配组件 + run
├── pyproject.toml       # uv 依赖 + 镜像/Python 策略
├── app/
│   ├── engine/          # 决策流水线:rules / watcher / policy / pipeline / prompts / history
│   ├── rules/           # RulesStore:builtin/active/pending 审核队列
│   ├── audit/           # AuditStore:SQLite 会话+决策日志 + 统计
│   ├── transport/       # cluster(主动连各主机 Gateway)/ hub(viewer 广播)
│   ├── store/           # config(含 policy)/ hosts 持久化
│   └── http_api.py      # REST + WebSocket 路由
├── web/                 # React + Vite + TypeScript + Tailwind
│   ├── src/lib/         #   types / api / useWebSocket / store / dash / format
│   ├── src/components/  #   Header / Sidebar / ToolCallCard / ApiCallCard
│   ├── src/pages/       #   Overview / EventStream / Audit / Rules / Policy / Settings
│   └── dist/            # 构建产物(由 aiohttp 托管,gitignored)
└── data/                # 运行时状态(gitignored):
                         #   config.json / hosts.json / .env
                         #   / audit.db / rules/{active,pending}.json
```

## 测试

```bash
cd dashboard && uv run pytest          # 后端 50 项
npm --prefix web test                  # 前端 13 项(vitest)
```

## 备注

- 所有读写文件显式 UTF-8(Windows `write_text` 默认 GBK 会导致中文乱码,已统一修复)。
- 远程主机监督走 SSH 隧道:`ssh -L <网关端口>:localhost:<网关端口> user@host`,再在面板注册 `localhost:<网关端口>`。详见根目录 `README.md`。
