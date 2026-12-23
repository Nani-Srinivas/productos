.PHONY: env up up-mcp down logs seed bench dev-api dev-web typecheck

env:  ## write .env with fresh secrets (refuses to overwrite)
	@test ! -f .env || (echo ".env already exists" && exit 1)
	@cp .env.example .env
	@python3 scripts/make_env.py
	@echo "Wrote .env"

up:  ## build and start everything
	docker compose up --build -d
up-mcp:
	docker compose --profile mcp up --build -d
down:
	docker compose down
logs:
	docker compose logs -f api worker
bench:  ## run the 100-scenario benchmark inside the api container
	docker compose run --rm api python -m app.evals.runner 100

dev-api:  ## local API with auto-reload (needs a Postgres, see backend/.env.example)
	cd backend && uvicorn app.main:app --reload --port 8000
dev-web:
	cd frontend && npm run dev
typecheck:
	cd frontend && npx tsc --noEmit
