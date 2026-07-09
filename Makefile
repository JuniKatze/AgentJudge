.PHONY: install build dev test typecheck clean

install:
	cd backend && uv sync
	cd frontend && npm install
	cd pointer && npm install

build:
	cd frontend && npm run build

dev:
	@echo "Terminal 1: cd backend && uv run python -m agentjudge.server"
	@echo "Terminal 2: cd frontend && npm run dev"

test:
	cd backend && uv run pytest -q
	cd frontend && npx vitest run

typecheck:
	cd frontend && npx tsc --noEmit

clean:
	rm -rf frontend/dist
	find backend -name '__pycache__' -exec rm -rf {} + 2>/dev/null; true
