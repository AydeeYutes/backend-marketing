.PHONY: help up down logs build migrate revision test lint typecheck fmt shell dashboard crawl-shopify crawl-amazon

help:
	@echo "up        - build + start the full stack (api, worker, beat, flower, db, redis, qdrant)"
	@echo "down      - stop the stack"
	@echo "logs      - tail api/worker/beat logs"
	@echo "migrate   - apply alembic migrations"
	@echo "revision  - autogenerate a new migration (m=\"message\")"
	@echo "test      - run pytest"
	@echo "lint      - ruff check"
	@echo "typecheck - mypy --strict"
	@echo "dashboard - run the read-only inspection dashboard (http://localhost:8501)"
	@echo "crawl-shopify - fetch real Shopify catalogs into the DB (domains=\"a.com b.com\")"
	@echo "crawl-amazon  - fetch Amazon best-sellers into the DB (cats=\"electronics ...\"; --demo seeds fixtures)"

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f api worker beat

build:
	docker compose build

migrate:
	docker compose run --rm migrate

revision:
	docker compose run --rm api alembic revision --autogenerate -m "$(m)"

test:
	docker compose run --rm --build tests

lint:
	docker compose run --rm --no-deps tests ruff check src tests

typecheck:
	docker compose run --rm --no-deps tests mypy --strict src

fmt:
	docker compose run --rm --no-deps tests ruff format src tests

shell:
	docker compose run --rm api bash

dashboard:
	docker compose up --build dashboard

crawl-shopify:
	docker compose run --rm api python -m scripts.crawl_shopify $(domains)

crawl-amazon:
	docker compose run --rm api python -m scripts.crawl_amazon $(cats)
