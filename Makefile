QDRANT_URL      := http://localhost:6333
MILVUS_URL      := http://localhost:19530
SEMCODE_URL     := http://localhost:8090
# An exported QDRANT_API_KEY wins; otherwise it is read from .env, like docker compose does.
QDRANT_API_KEY  ?= $(shell sed -n 's/^QDRANT_API_KEY=//p' .env 2>/dev/null)
QDRANT_AUTH     := $(if $(strip $(QDRANT_API_KEY)),-H "api-key: $(strip $(QDRANT_API_KEY))")
# Same lookup for semcode's own bearer token, sent by index-code / index-history.
MCP_AUTH_TOKEN  ?= $(shell sed -n 's/^MCP_AUTH_TOKEN=//p' .env 2>/dev/null)
SEMCODE_AUTH    := $(if $(strip $(MCP_AUTH_TOKEN)),-H "Authorization: Bearer $(strip $(MCP_AUTH_TOKEN))")
# OBSERVABILITY=1 on any docker-* target layers the local Grafana stack on top
# (docker-compose.observability.yml), so no target needs an -observability twin.
# Plain targets pick the overlay up through COMPOSE_FILE; the -with-config ones pass -f.
OBSERVABILITY_OVERLAY := $(if $(filter 1 true yes,$(OBSERVABILITY)),docker-compose.observability.yml)
# PGVECTOR=1 does the same for PostgreSQL instead of Qdrant (docker-compose.pgvector.yml).
PGVECTOR_OVERLAY := $(if $(filter 1 true yes,$(PGVECTOR)),docker-compose.pgvector.yml)
# MILVUS=1 does the same for Milvus (docker-compose.milvus.yml).
MILVUS_OVERLAY := $(if $(filter 1 true yes,$(MILVUS)),docker-compose.milvus.yml)
$(if $(and $(PGVECTOR_OVERLAY),$(MILVUS_OVERLAY)),$(error Use either PGVECTOR=1 or MILVUS=1, not both))
OVERLAYS := $(PGVECTOR_OVERLAY) $(MILVUS_OVERLAY) $(OBSERVABILITY_OVERLAY)
export COMPOSE_FILE := docker-compose.yaml$(subst $() ,,$(addprefix :,$(OVERLAYS)))
COMPOSE_WITH_CONFIG := -f docker-compose.yaml -f docker-compose.config-yaml.yml $(addprefix -f ,$(OVERLAYS))
GRAFANA_URL     := http://localhost:3000

.PHONY: test-contract qdrant-clean qdrant-dashboard pgvector-clean pgvector-psql milvus-clean index-code index-history docker-build \
        docker-build-restart docker-build-restart-jina docker-up docker-up-jina docker-logs docker-logs-semcode \
        docker-build-restart-with-config docker-build-restart-jina-with-config docker-up-with-config docker-up-jina-with-config \
        docker-up-observability observability-down grafana-dashboard claude-otel

# Runs the vector store contract tests against throwaway databases on their own ports, so
# an index on the default ports is never involved.
test-contract:
	@trap 'docker stop semcode-test-qdrant semcode-test-pgvector semcode-test-milvus >/dev/null' EXIT; \
	docker run -d --rm --name semcode-test-qdrant -p 127.0.0.1:16334:6333 qdrant/qdrant:v1.21.0 >/dev/null && \
	docker run -d --rm --name semcode-test-pgvector -e POSTGRES_PASSWORD=test \
		-p 127.0.0.1:15434:5432 pgvector/pgvector:1.0.0-pg17 >/dev/null && \
	docker run -d --rm --name semcode-test-milvus --security-opt seccomp:unconfined \
		-e DEPLOY_MODE=STANDALONE -e ETCD_USE_EMBED=true -e ETCD_DATA_DIR=/var/lib/milvus/etcd \
		-e COMMON_STORAGETYPE=local -p 127.0.0.1:19533:19530 -p 127.0.0.1:19093:9091 \
		milvusdb/milvus:v3.0.8 milvus run standalone >/dev/null && \
	curl -sf --retry 90 --retry-delay 1 --retry-all-errors http://localhost:19093/healthz >/dev/null && \
	curl -sf --retry 30 --retry-delay 1 --retry-all-errors http://localhost:16334/readyz >/dev/null && \
	for i in $$(seq 30); do \
		docker exec semcode-test-pgvector pg_isready -q -h 127.0.0.1 && break; sleep 1; \
	done && \
	TEST_QDRANT_URL=http://localhost:16334 \
	TEST_PGVECTOR_DSN=postgresql://postgres:test@localhost:15434/postgres \
	TEST_MILVUS_URI=http://localhost:19533 \
	uv run --frozen --all-extras pytest tests/store_contract -q

qdrant-clean:
	curl -sf $(QDRANT_AUTH) -X DELETE $(QDRANT_URL)/collections/code_symbols && \
	curl -sf $(QDRANT_AUTH) -X DELETE $(QDRANT_URL)/collections/git_commits
	@echo "Qdrant collections removed."

qdrant-dashboard:
	open $(QDRANT_URL)/dashboard

PGVECTOR_PSQL := docker compose -f docker-compose.yaml -f docker-compose.pgvector.yml exec postgres psql -U semcode

pgvector-clean:
	$(PGVECTOR_PSQL) -c 'DROP TABLE IF EXISTS code_symbols, git_commits'
	@echo "PostgreSQL tables removed. The next reindex recreates them; until then searches fail."

pgvector-psql:
	$(PGVECTOR_PSQL)

milvus-clean:
	@for name in code_symbols git_commits; do \
		curl -sf -X POST $(MILVUS_URL)/v2/vectordb/collections/drop \
			-H "Content-Type: application/json" -d "{\"collectionName\": \"$$name\"}" || exit 1; \
		echo; \
	done
	@echo "Milvus collections removed. The next reindex recreates them; until then searches fail."

index-code:
	curl -sf $(SEMCODE_AUTH) -X POST $(SEMCODE_URL)/reindex \
		-H "Content-Type: application/json" \
		--no-buffer

index-history:
	curl -sf $(SEMCODE_AUTH) -X POST $(SEMCODE_URL)/reindex-history \
		-H "Content-Type: application/json" \
		--no-buffer

docker-build:
	docker compose build

docker-build-restart:
	docker compose down && docker compose up --build -d

docker-build-restart-jina:
	docker compose --profile jina down && docker compose --profile jina up --build -d

docker-up:
	docker compose up -d

docker-up-jina:
	docker compose --profile jina up -d

# "-with-config" variants also mount config.yaml (see docker-compose.config-yaml.yml),
# for curated/static services alongside — or instead of — ad-hoc registration.
docker-build-restart-with-config:
	docker compose $(COMPOSE_WITH_CONFIG) down && docker compose $(COMPOSE_WITH_CONFIG) up --build -d

docker-build-restart-jina-with-config:
	docker compose $(COMPOSE_WITH_CONFIG) --profile jina down && docker compose $(COMPOSE_WITH_CONFIG) --profile jina up --build -d

docker-up-with-config:
	docker compose $(COMPOSE_WITH_CONFIG) up -d

docker-up-jina-with-config:
	docker compose $(COMPOSE_WITH_CONFIG) --profile jina up -d

# Rebuilds semcode and starts it with the local Grafana stack. Combine with other
# targets instead, e.g. `make docker-build-restart-jina-with-config OBSERVABILITY=1`.
docker-up-observability:
	$(MAKE) docker-build-restart OBSERVABILITY=1

# Stops and removes the Grafana stack, keeping its data volume. A plain `down`
# without OBSERVABILITY=1 doesn't know the lgtm service, so it would leave it running.
observability-down:
	docker compose -f docker-compose.yaml -f docker-compose.observability.yml rm -sf lgtm

grafana-dashboard:
	open $(GRAFANA_URL)

# Starts Claude Code exporting its token and cost telemetry to the local stack, for
# this session only. Pass claude arguments with ARGS, e.g. make claude-otel ARGS=--resume.
claude-otel:
	@./scripts/claude-otel.sh $(ARGS)

docker-logs:
	docker compose logs -f

docker-logs-semcode:
	docker compose logs -f semcode
