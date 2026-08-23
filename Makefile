.PHONY: install install-pointer build dev test test-db-up pg-up pg-down pg-restart restart logs admin-init migration-status clean

# Docker image — try upstream first, fall back to the domestic mirror.
PG_IMAGE ?= postgres:16-alpine
TEST_DB ?= agentjudge_test
TEST_DB_DSN ?= postgresql://agentjudge@127.0.0.1:5432/$(TEST_DB)

# 前端运行时统一由 mise 管理(frontend/mise.toml 锁定 node = 22)。
# mise 未安装时直接失败,不做 fnm / 系统 node 静默回退 —— 这是运行时标准。
# pnpm 版本不在此约定,由 frontend/package.json 的 packageManager
# 字段(pnpm@11.22.0)锁定,经 node 自带 corepack 激活,在 mise 的 node 下执行。
FRONTEND_PKG := mise exec -- corepack pnpm

# mise 缺失时给出明确失败,而不是回退到系统 node。
define require_mise
	@command -v mise >/dev/null 2>&1 || { \
		echo "ERROR: 前端运行时以 mise 为标准,请先安装 mise (https://mise.jdx.dev)"; \
		exit 1; \
	}
endef

install:
	$(require_mise)
	cd backend && uv sync
	cd frontend && $(FRONTEND_PKG) install
	cd adapters/openclaw && npm install --omit=peer

# 正式安装方式:把 Pointer 插件源码同步到 OpenClaw 数据目录(不依赖 bind mount),
# 同步后重启 openclaw 容器使其重新加载插件;相关配置见 openclaw.json。
POINTER_PLUGIN_DIR ?= $(HOME)/.openclaw/plugins/pointer
install-pointer:
	@echo "==> 安装 Pointer 插件到 $(POINTER_PLUGIN_DIR)"
	@rm -rf $(POINTER_PLUGIN_DIR)
	@mkdir -p $(POINTER_PLUGIN_DIR)
	@tar -C adapters/openclaw --exclude node_modules --exclude tests -cf - . | tar -C $(POINTER_PLUGIN_DIR) -xf -
	@cd $(POINTER_PLUGIN_DIR) && npm install --omit=peer
	@echo "✓ Pointer 插件已安装: $(POINTER_PLUGIN_DIR)"
	@echo "  ⚠ 请重启 openclaw 使其生效:  docker restart openclaw"
	@echo "  ⚠ 首次安装请核对 openclaw.json 的 plugins.load.paths 与 authToken 配置"

build:
	$(require_mise)
	cd frontend && $(FRONTEND_PKG) run build

dev:
	@echo "Terminal 1 (PG):  make pg-up"
	@echo "Terminal 2 (API): cd backend && AGENTJUDGE_DB_DSN='postgresql://agentjudge@localhost:5432/agentjudge' uv run python -m server"
	@echo "Terminal 3 (Web): cd frontend && $(FRONTEND_PKG) run dev"

test: test-db-up
	$(require_mise)
	cd backend && AGENTJUDGE_DB_DSN='$(TEST_DB_DSN)' uv run pytest -q --durations=8
	cd frontend && $(FRONTEND_PKG) test && $(FRONTEND_PKG) run build && $(FRONTEND_PKG) run lint
	cd adapters/openclaw && npm test

test-fast: test-db-up
	$(require_mise)
	cd backend && AGENTJUDGE_DB_DSN='$(TEST_DB_DSN)' uv run pytest -q -m 'not slow' --durations=8
	cd frontend && $(FRONTEND_PKG) test && $(FRONTEND_PKG) run build && $(FRONTEND_PKG) run lint
	cd adapters/openclaw && npm test

test-db-up: pg-up
	@docker exec agentjudge-pg psql -U agentjudge -d postgres -tAc \
		"SELECT 1 FROM pg_database WHERE datname='$(TEST_DB)'" | grep -q '^1$$' || \
		docker exec agentjudge-pg createdb -U agentjudge '$(TEST_DB)'
	@echo "Test PostgreSQL: 127.0.0.1:5432 (db=$(TEST_DB), isolated)"

pg-up:
	@docker ps --format '{{.Names}}' | grep -q '^agentjudge-pg$$' && \
		echo "agentjudge-pg already running" || \
	( \
		docker ps -a --format '{{.Names}}' | grep -q '^agentjudge-pg$$' && \
			docker start agentjudge-pg || \
		( \
			docker pull $(PG_IMAGE) 2>/dev/null || \
			docker pull docker.xuanyuan.run/postgres:16-alpine && \
			PG_IMAGE=docker.xuanyuan.run/postgres:16-alpine ; \
				docker run -d --name agentjudge-pg \
					-e POSTGRES_USER=agentjudge \
					-e POSTGRES_DB=agentjudge \
					-e POSTGRES_HOST_AUTH_METHOD=trust \
					-p 127.0.0.1:5432:5432 \
					$$PG_IMAGE \
		) \
	)
	@docker port agentjudge-pg 5432/tcp | grep -q '^127\.0\.0\.1:' || \
		{ echo "ERROR: agentjudge-pg is exposed beyond loopback. Recreate it before continuing."; exit 1; }
	@echo "PostgreSQL: 127.0.0.1:5432 (user=agentjudge, db=agentjudge, loopback-only trust auth)"

pg-down:
	docker stop agentjudge-pg

pg-restart: pg-down
	@sleep 1
	@make pg-up

restart:
	@echo "==> Killing existing backend..."
	@kill $$(ps aux | grep '[p]ython -m server' | awk '{print $$2}') 2>/dev/null; true
	@sleep 1
	$(require_mise)
	@echo "==> Building frontend..."
	@cd frontend && $(FRONTEND_PKG) run build
	@echo "==> Starting backend..."
	@set -a; \
		if [ -f ./.env ]; then . ./.env; fi; \
		export AGENTJUDGE_AUDIT_ANCHOR_FILE="$${AGENTJUDGE_AUDIT_ANCHOR_FILE:-$$HOME/.agentjudge-audit-anchor}"; \
		set +a; \
		cd backend; \
		nohup uv run python -m server </dev/null > /tmp/agentjudge.log 2>&1 & \
		echo "   PID=$$!"
	@sleep 4
	@curl -s -o /dev/null -w "%{http_code}" http://localhost:3001/health/ready 2>/dev/null | grep -q 200 && \
		echo "✓ Backend ready — http://localhost:3001" || \
		echo "⚠ Backend may still be starting, check /tmp/agentjudge.log"

logs:
	@tail -f /tmp/agentjudge.log

admin-init:
	cd backend && uv run python -m admin_init

migration-status:
	cd backend && uv run python -m migration_status

redteam:
	backend/.venv/bin/python backend/eval/redteam/run_live.py --auto-review

redteam-scenarios:
	backend/.venv/bin/python backend/eval/redteam/run_scenarios.py --repeat 2 \
		--release-dir backend/eval/redteam/results/release --auto-review

redteam-release-gate:
	@test -n "$(RESULTS)" || { echo "RESULTS='file1.jsonl file2.jsonl file3.jsonl' is required"; exit 2; }
	backend/.venv/bin/python backend/eval/redteam/release_gate.py $(RESULTS)

# 发布证据门禁：只对 results/release/ 内人工核验通过的实跑记录放行。
# 历史结果（修复前含危险放行）留在 results/ 作回归证据，不参与门禁。
redteam-release-dir-gate:
	backend/.venv/bin/python backend/eval/redteam/release_gate.py \
		--manifest backend/eval/redteam/results/release/manifest.json \
		backend/eval/redteam/results/release/scenarios-current.jsonl

clean:
	rm -rf frontend/dist
	find backend -name '__pycache__' -exec rm -rf {} + 2>/dev/null; true
