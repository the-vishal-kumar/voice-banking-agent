.DEFAULT_GOAL := help
SHELL := /bin/bash
export GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null || echo dev)
COMPOSE := docker compose

.PHONY: help env check-secrets up down seed ps logs test lint fmt agent e2e demo-record eval fault-slow fault-clear fault-traffic phoenix-key uptime-provision uptime-check prune prod-nginx prod-cert prod-cert-hook

help: ## list commands
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

env: ## create .env from .env.example if missing
	@test -f .env || cp .env.example .env

check-secrets: env ## production only: refuse the example secrets from .env.example
	@grep -qix 'ENV=production' .env || exit 0; \
	for k in LIVEKIT_API_KEY LIVEKIT_API_SECRET CORE_BANK_TOKEN ADMIN_TOKEN POSTGRES_PASSWORD GRAFANA_ADMIN_PASSWORD PHOENIX_SECRET PHOENIX_ADMIN_SECRET; do \
		have=$$(grep "^$$k=" .env | tail -n1 | cut -d= -f2-); want=$$(grep "^$$k=" .env.example | cut -d= -f2-); \
		[ "$$have" != "$$want" ] || { echo "$$k in .env still has its .env.example value (use openssl rand -hex 24)"; exit 1; }; \
	done

up: env check-secrets ## build and start everything, then seed the bank if it's empty
	@# the one host directory Alloy mounts for disk free (Linux servers; Docker Desktop makes it in its VM)
	@test "$$(uname)" = Darwin || install -d -m 755 /var/lib/voice-banking-agent/diskprobe
	$(COMPOSE) build corebank # one build: corebank, agent, web and seed share this image; parallel builds race on its tag
	$(COMPOSE) up -d --wait
	@$(COMPOSE) exec -T db psql -U voice_banking_agent -d voice_banking_agent -tAc "SELECT to_regclass('customers')" | grep -q customers \
		|| $(MAKE) seed
	@$(MAKE) --no-print-directory phoenix-key # Alloy's own Phoenix key, created on first run
	@echo "call page  http://localhost:8200"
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

agent: ## run the voice agent on the host instead of in compose (fallback if container media fails)
	LIVEKIT_URL=ws://localhost:7880 CORE_BANK_URL=http://localhost:8100 \
		uv run --env-file .env python -m voice_banking_agent.agent dev

e2e: ## voice test against the running stack: calls as Aarav and listens for the balance (uses provider credits)
	E2E=1 uv run --env-file .env pytest -q tests/test_e2e_voice.py

WEB_URL ?= https://phone-banking-agent.gyaan.fun
demo-record: ## record docs/DEMO.md scripts 1-9 as audio in demo/recordings (DEMO_SCRIPT=3, WEB_URL=...; run make seed FIRST, it does not reseed; uses provider credits)
	WEB_URL=$(WEB_URL) uv run --env-file .env python tests/demo_record.py $(DEMO_SCRIPT)

eval: ## text-mode eval: 15 scenarios with the real LLM against the local core bank (reseeds first; uses provider credits)
	CORE_BANK_URL=http://localhost:8100 uv run --env-file .env python -m voice_banking_agent.evals.run $(EVAL_ARGS)

fault-slow: ## drill: make core-bank transactions 1.5 s slow (make fault-slow t=cards ms=3000)
	curl -s -X PUT localhost:8100/admin/faults -H "Authorization: Bearer $$(grep ^ADMIN_TOKEN .env | cut -d= -f2)" \
		-H 'content-type: application/json' -d '{"target":"$(or $(t),transactions)","latency_ms":$(or $(ms),1500)}'; echo

fault-clear: ## clear every injected fault
	curl -s -X DELETE localhost:8100/admin/faults -H "Authorization: Bearer $$(grep ^ADMIN_TOKEN .env | cut -d= -f2)"; echo

fault-traffic: ## drill: 30 core-bank lookups a minute for 5 minutes (pairs with an error fault for the error-rate alert)
	@tok=$$(grep ^CORE_BANK_TOKEN .env | cut -d= -f2); for i in $$(seq 150); do \
		curl -s -o /dev/null -w '%{http_code} ' -X POST localhost:8100/v1/customers/lookup -H "Authorization: Bearer $$tok" \
			-H 'content-type: application/json' -d '{"phone":"+910000000000"}'; sleep 2; done; echo

phoenix-key: ## Alloy's Phoenix ingest key, created once into .env, never shown (ROTATE=1 replaces it)
	@if [ -z "$(ROTATE)" ] && grep -q '^PHOENIX_INGEST_API_KEY=.' .env; then echo "PHOENIX_INGEST_API_KEY already set"; else \
		$(COMPOSE) build -q corebank || exit 1; \
		key=$$($(COMPOSE) run --rm -T --no-deps phoenix-key 2> >(grep '^{' >&2) | tail -n 1); \
		echo "$$key" | grep -Eqx '[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+' \
			|| { echo "phoenix-key: Phoenix returned no key"; exit 1; }; \
		rest=$$(grep -v '^PHOENIX_INGEST_API_KEY=' .env); \
		printf '%s\nPHOENIX_INGEST_API_KEY=%s\n' "$$rest" "$$key" > .env; \
		echo "PHOENIX_INGEST_API_KEY stored in .env"; $(COMPOSE) up -d alloy; fi

uptime-provision: ## status page and monitors written into Kuma's database (safe to re-run)
	$(COMPOSE) up -d --wait uptime
	$(COMPOSE) stop uptime # Kuma holds its SQLite file open; write only while it is stopped
	$(COMPOSE) run --rm --no-deps uptime-provision
	$(COMPOSE) start uptime

uptime-check: ## the public status page lists 5 monitors, all up (make uptime-check url=https://status...)
	uv run python -m voice_banking_agent.ops.uptime_check $(or $(url),http://localhost:3311)

prune: ## remove this project's unused images and the build cache (never volumes)
	docker image prune -af --filter label=project=voice-banking-agent
	docker builder prune -af

# --- production (on the server, from /root/voice-banking-agent; .env sets COMPOSE_PROJECT_NAME) ---------
DOMAIN := phone-banking-agent.gyaan.fun
HOSTS  := $(DOMAIN) lk.$(DOMAIN) turn.$(DOMAIN) grafana.$(DOMAIN) traces.$(DOMAIN) status.$(DOMAIN)

# The ops login (traces and status hosts) lives outside the project directory: .env is loaded into the
# app containers, and this password has no business there. bcrypt hash, readable only by root and nginx.
OPS_SECRET := /root/.voice-banking-agent-ops-login

prod-nginx: ## server: install the nginx site and the ops login, then reload
	install -m 644 ops/nginx/voice-banking-agent.conf /etc/nginx/sites-available/voice-banking-agent.conf
	ln -sf /etc/nginx/sites-available/voice-banking-agent.conf /etc/nginx/sites-enabled/voice-banking-agent.conf
	install -m 644 ops/nginx/voice-banking-agent-metrics.conf /etc/nginx/sites-available/voice-banking-agent-metrics.conf
	ln -sf /etc/nginx/sites-available/voice-banking-agent-metrics.conf /etc/nginx/sites-enabled/voice-banking-agent-metrics.conf
	@test -f /etc/nginx/voice-banking-agent.htpasswd || { \
		command -v htpasswd >/dev/null || apt-get install -y -qq apache2-utils >/dev/null; \
		pw=$$(openssl rand -hex 12); \
		install -m 600 /dev/null $(OPS_SECRET); printf 'user=admin\npassword=%s\n' "$$pw" > $(OPS_SECRET); \
		install -m 640 -o root -g www-data /dev/null /etc/nginx/voice-banking-agent.htpasswd; \
		printf '%s' "$$pw" | htpasswd -iB /etc/nginx/voice-banking-agent.htpasswd admin 2>/dev/null; \
		echo "ops login (traces, status): user admin, password in $(OPS_SECRET)"; }
	@# the repo's file has no TLS lines; once the certificate exists, put them back (and the redirect)
	@if certbot certificates 2>/dev/null | grep -q 'Certificate Name: voice-banking-agent'; then \
		certbot install --nginx --non-interactive --redirect --cert-name voice-banking-agent >/dev/null 2>&1; fi
	nginx -t && systemctl reload nginx

prod-cert: ## server: one Let's Encrypt certificate for every host, with the HTTPS redirect
	certbot --nginx --non-interactive --agree-tos --register-unsafely-without-email --redirect \
		--cert-name voice-banking-agent $(addprefix -d ,$(HOSTS))

prod-cert-hook: ## server: restart LiveKit when certbot renews the certificate (TURN reads it at start)
	install -d /etc/letsencrypt/renewal-hooks/deploy
	printf '#!/bin/sh\ndocker restart voice-banking-agent-livekit-1 >/dev/null 2>&1 || true\n' \
		> /etc/letsencrypt/renewal-hooks/deploy/voice-banking-agent-livekit.sh
	chmod 755 /etc/letsencrypt/renewal-hooks/deploy/voice-banking-agent-livekit.sh

