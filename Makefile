.PHONY: backend-sync backend-test backend-lint backend-dev types types-check check check-e2e frontend-install frontend-dev frontend-lint frontend-test frontend-e2e

backend-sync:
	cd backend && uv sync

backend-test:
	cd backend && uv run pytest

backend-lint:
	cd backend && uv run ruff check app tests && uv run mypy app

backend-dev:
	cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

types:
	cd backend && uv run python -m app.generators.schemas

types-check:
	cd backend && uv run python -m app.generators.schemas --check

frontend-install:
	cd frontend && npm install

frontend-dev:
	cd frontend && npm run dev

frontend-lint:
	cd frontend && npm run lint

frontend-test:
	cd frontend && npm run test

frontend-e2e:
	cd frontend && npx playwright test

# 本地与 CI 跑同一套：静态 + 单元的快速门（不含 E2E，Q4 §5.2）。
check:
	sh check.sh

# E2E 分层：片末与 CI 执行。
check-e2e:
	sh check-e2e.sh
