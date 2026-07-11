.PHONY: install build dev test pg-up pg-down clean

install:
	cd backend && uv sync
	cd frontend && npm install
	cd pointer && npm install

build:
	cd frontend && npm run build

dev:
	@echo "Terminal 1 (PG):  docker run --rm --name agentjudge-pg -e POSTGRES_USER=agentjudge -e POSTGRES_DB=agentjudge -e POSTGRES_HOST_AUTH_METHOD=trust -p 5432:5432 postgres:16-alpine"
	@echo "Terminal 2 (API): cd backend && uv run python -m agentjudge.server"
	@echo "Terminal 3 (Web): cd frontend && npm run dev"

test:
	cd backend && AGENTJUDGE_DB_DSN='postgresql://agentjudge@localhost:5432/agentjudge' uv run pytest -q
	cd frontend && npx tsc --noEmit

pg-up:
	docker run -d --name agentjudge-pg \
		-e POSTGRES_USER=agentjudge \
		-e POSTGRES_DB=agentjudge \
		-e POSTGRES_HOST_AUTH_METHOD=trust \
		-p 5432:5432 \
		postgres:16-alpine

pg-down:
	docker stop agentjudge-pg

clean:
	rm -rf frontend/dist
	find backend -name '__pycache__' -exec rm -rf {} + 2>/dev/null; true
