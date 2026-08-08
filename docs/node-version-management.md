# 前端 Node 版本管理

后端用 `uv` 管理 Python 与依赖，前端也有对应的方案。项目已经写入以下文件，
常见的版本管理器会自动读取并切换到受管 Node（22.x，满足 Vite 8 的
`20.19+ / 22.12+` 要求）：

- `.nvmrc` — nvm / fnm 读取
- `.node-version` — fnm / asdf 读取
- `.tool-versions` — asdf / mise 读取
- `.mise.toml` — mise 读取

## 推荐：fnm（Node 专用、轻量）

```bash
# 安装
curl -fsSL https://fnm.vercel.app/install | bash
# 在 ~/.bashrc 或 ~/.zshrc 中加入：
#   eval "$(fnm env)"
# 然后让当前 shell 生效
source ~/.bashrc

# 按项目文件安装并使用 Node 22
cd ~/WorkSpace/AgentJudge
fnm install
fnm use
```

之后每次进入项目目录，`make restart` / `make build` 都会用 fnm 的 Node 22，
不再出现 Vite 的版本警告。

## 备选：mise（最接近 uv 的统一工具）

mise 可以同时管理 Node、Python 等运行时，适合想把前后端工具链统一到一个
工具的场景：

```bash
curl https://mise.run | sh
eval "$(~/.local/bin/mise activate bash)"   # zsh 用户换成 activate zsh
cd ~/WorkSpace/AgentJudge
mise install
```

`make` 检测到 `mise` 时会通过 `mise exec -- npm ...` 运行前端命令。

## 备选：nvm（最普及）

```bash
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash
source ~/.bashrc
cd ~/WorkSpace/AgentJudge
nvm use
```

## 系统里什么管理器都没装时

Makefile 会自动回退到系统 `npm`。此时若系统 Node 太旧，仍会出现 Vite 警告，
但构建会继续完成；要彻底消除警告，需要安装上面任一管理器并执行一次安装。
