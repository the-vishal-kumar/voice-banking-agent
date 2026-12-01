.DEFAULT_GOAL := help
SHELL := /bin/bash
export GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null || echo dev)
COMPOSE := docker compose

.PHONY: help env up down seed ps logs test lint fmt fault-slow fault-clear prune

help: ## list commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

env: ## create .env from .env.example if missing
	@test -f .env || cp .env.example .env

up: env ## build and start everything, then seed the bank if it's empty
	$(COMPOSE) up -d --build --wait
	@$(COMPOSE) exec -T db psql -U voice_banking_agent -d voice_banking_agent -tAc "SELECT to_regclass('customers')" | grep -q customers \
		|| $(MAKE) seed
	@echo "core bank  http://localhost:8100/docs"
	@echo "grafana    http://localhost:3300  (admin / GRAFANA_ADMIN_PASSWORD)"
	@echo "phoenix    http://localhost:6006"
	@echo "uptime     http://localhost:3311"

down: ## stop (keeps data)
	$(COMPOSE) down

seed: env ## rebuild Gyaan Bank's data from SEED / SEED_AS_OF (wipes the bank tables)
	$(COMPOSE) run --rm seed

ps: ## container status
	$(COMPOSE) ps

logs: ## follow logs (make logs s=corebank)
	$(COMPOSE) logs -f --tail 100 $(s)

test: env ## lint, then unit and API tests against a throwaway database
	uv run ruff check . && uv run ruff format --check .
	$(COMPOSE) up -d --wait db
	$(COMPOSE) exec -T db psql -U voice_banking_agent -d voice_banking_agent -qc "DROP DATABASE IF EXISTS voice_banking_agent_test" -c "CREATE DATABASE voice_banking_agent_test"
	$(COMPOSE) run --rm --build --no-deps test

lint: ## ruff check and format check
	uv run ruff check . && uv run ruff format --check .

fmt: ## format
	uv run ruff format . && uv run ruff check --fix .

fault-slow: ## drill: make core-bank transactions 1.5 s slow (make fault-slow t=cards ms=3000)
	curl -s -X PUT localhost:8100/admin/faults -H "Authorization: Bearer $$(grep ^ADMIN_TOKEN .env | cut -d= -f2)" \
		-H 'content-type: application/json' -d '{"target":"$(or $(t),transactions)","latency_ms":$(or $(ms),1500)}'; echo

fault-clear: ## clear every injected fault
	curl -s -X DELETE localhost:8100/admin/faults -H "Authorization: Bearer $$(grep ^ADMIN_TOKEN .env | cut -d= -f2)"; echo

prune: ## remove this project's unused images and the build cache (never volumes)
	docker image prune -af --filter label=project=voice-banking-agent
	docker builder prune -af
