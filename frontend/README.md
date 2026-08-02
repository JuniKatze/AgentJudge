# AgentJudge 管理端

React 19 + TypeScript + Vite 8 + Tailwind CSS 4 管理端。页面通过 Backend HTTP API 获取
权威状态，通过 `/ws` 接收低延迟变更通知；生产构建由 Backend 直接托管。

## 本地开发

先在仓库根目录启动 PostgreSQL 和 Backend：

```bash
make pg-up
cd backend
uv run python -m server
```

再启动前端开发服务器：

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 `http://localhost:5173`。Vite 会把 API 与 WebSocket 代理到
`http://localhost:3001`。

## 常用命令

```bash
npm run build   # TypeScript 构建检查 + 生产构建
npm run lint    # Oxlint
npm run preview # 预览生产构建
```

Node.js 需要 20.19+。完整架构、路由和改造约束见
[开发文档](../docs/development.md) 与 [DESIGN.md](../DESIGN.md)。
