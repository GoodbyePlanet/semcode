# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Is

**semcode** is an MCP (Model Context Protocol) server that provides hybrid semantic code search over GitHub and
GitLab repositories. It lets AI clients search codebases using natural language or symbol names by combining dense vector
embeddings with BM25 sparse search and Tree-sitter-based code parsing.

## Commands

```bash
# Install dependencies
uv sync                   # production deps
uv sync --group dev       # include test/dev deps

# Run tests
uv run pytest                          # all tests
uv run pytest tests/parser/            # parser tests only
uv run pytest tests/test_pipeline.py   # single test file
make test-contract                     # vector store contract tests, on throwaway databases (Docker)

# Docker (Qdrant + optional local Jina TEI)
make docker-up            # hosted embeddings provider
make docker-up-jina       # local Jina TEI embeddings
make docker-logs          # all container logs
make docker-logs-semcode  # semcode container only
make docker-up-observability   # + local Grafana stack (or OBSERVABILITY=1 on any docker-* target)
make grafana-dashboard    # open Grafana (http://localhost:3000)
make observability-down   # stop the Grafana stack
make claude-otel          # start Claude Code exporting telemetry to the stack, this session only

make docker-up PGVECTOR=1      # PostgreSQL + pgvector instead of Qdrant (works on any docker-* target)
make docker-up MILVUS=1        # Milvus instead of Qdrant (likewise)

# Trigger indexing
make index-code           # POST /reindex
make index-history        # POST /reindex-history

# Qdrant utilities
make qdrant-clean         # delete all collections
make qdrant-dashboard     # open Qdrant UI

# PostgreSQL utilities (Docker setup)
make pgvector-clean       # drop the index tables
make pgvector-psql        # open a SQL prompt

# Milvus utilities (Docker setup)
make milvus-clean         # drop the collections
```

## Architecture

All server code lives under `server/`. The system has two main phases: **ingestion** and **retrieval**.

### Ingestion pipeline (`server/indexer/`)

1. **Discovery** — the service's `CodeSource` (`sources/`) lists files in its repo and applies filters from config
2. **Change detection** — compares Git blob SHAs to skip unchanged files
3. **Parsing** — `parser/registry.py` routes each file to the correct language parser; each parser uses Tree-sitter to
   extract `CodeSymbol` objects (functions, classes, methods, etc.) with framework metadata
4. **Embedding** — `embeddings/factory.py` creates two vectors per symbol: dense (Jina/Voyage/OpenAI/Ollama) + BM25
   sparse (`embeddings/bm25.py` with camelCase/snake_case tokenization)
5. **Upsert** — both vectors stored in Qdrant collection `code_symbols` with rich payload (language, type, file, line,
   signature, docstring, annotations, parent class, framework metadata)
6. **Cleanup** — removes stale entries for deleted files/symbols
7. **Git history** (optional) — `git_history.py` indexes commits into a separate `git_commits` collection (dense-only)

### Retrieval (`server/store/`, `server/tools/`)

- `store/base.py` defines the neutral types and the `SymbolStore` / `CommitStore` / `ServiceRegistry` protocols;
  `store/factory.py` picks the backend from `VECTOR_STORE`. Code outside `store/<backend>/` must not import a database
  client. Ids, `RRF_K` and other shared helpers live in `store/common.py`
- `store/pgvector/` is the PostgreSQL backend (optional extra `pgvector`); hybrid search is one SQL statement in
  `symbols.py`, and `convert.py` adapts values to PostgreSQL's limits
- `store/milvus/` is the Milvus backend (optional extra `milvus`, server 2.6.2+). `database.py` flushes after writes
  pause, because Milvus searches unflushed data through a much less accurate temporary index
- `store/qdrant/symbols.py` runs hybrid search via Qdrant `FusionQuery(fusion=RRF)` — combines dense and BM25 sparse results
  using Reciprocal Rank Fusion
- `store/qdrant/commits.py` handles commit search (dense-only)
- `tools/` contains the MCP tool implementations: `search.py`, `index.py`, `history.py`, `stats.py`

### MCP interface (`server/main.py`)

`MCPServer` (`mcp` 2.x) serves tools and prompts over stdio, SSE, or HTTP. HTTP indexing endpoints (`POST /reindex`,
`POST /reindex-history`) return streaming NDJSON for CI/CD consumption.

### Telemetry (`server/telemetry.py`)

Opt-in OpenTelemetry, off unless an `OTEL_EXPORTER_OTLP_*` endpoint is set. Instrument names are constants there;
tools label outcomes with `record_outcome` / `record_results`, embeddings, retries, retrieval and indexing runs
record through helpers in the same module. Metric attributes come from an allowlist: never put query text, paths,
repo or symbol names on them. The Grafana dashboard is `observability/grafana/dashboards/semcode.json`; see
`docs/docs/observability.md`.

### Configuration

`server/config.py` loads `config.yaml` via Pydantic. Services (repos to index), embedding provider, and Qdrant
connection are all defined there. Each service picks its code source with `source: github|gitlab` (default `github`)
and names its repo with `repo`/`ref`; `github_repo`/`github_ref` remain accepted as aliases.

### Code sources (`server/indexer/sources/`)

All repo access goes through the `CodeSource` protocol in `base.py` (list files, fetch blob/file, list commits, fetch
commit diffs). `GitHubSource` (`github.py`, delegating to `server/indexer/github_source.py`) and `GitLabSource`
(`gitlab.py`) implement it; `factory.get_source(svc)` picks one from `svc.source`. Shared retry, file filtering, and
diff batching live in `common.py`. Callers (`pipeline.py`, `git_history.py`, `tools/search.py`) must use
`get_source` rather than importing a provider directly. To add a provider: implement `CodeSource`, extend
`SourceName` in `config.py` and the factory, add settings for its API URL/token, and add `respx` tests like
`tests/test_gitlab_source.py`.

### Parser structure (`server/parser/`)

One file per language (24 languages). Each implements the abstract `CodeParser` from `base.py` and returns a list of
`CodeSymbol` dataclasses. When adding a new language: implement the parser, register it in `registry.py`, add fixture
files under `tests/fixtures/<language>/`, and add snapshot tests under `tests/parser/`.

### Embedding providers (`server/embeddings/`)

Pluggable via `factory.py` registry. Swap providers in config without reindexing. BM25 sparse vectors are always
generated alongside dense vectors.

### Test structure

```
tests/
├── parser/               # snapshot tests per language (24 files)
├── fixtures/             # canonical code samples for parser tests
├── embeddings/           # embedding provider tests
├── store_contract/       # behaviour every vector store backend must share; needs a real server
├── test_pipeline.py      # indexing pipeline integration
├── test_store.py         # Qdrant store operations
├── test_reindex_route.py # HTTP endpoint tests
└── conftest.py           # shared fixtures
```

Async tests use `asyncio_mode = "auto"` (pytest-asyncio). HTTP calls are mocked with `respx`.

## Versioning and releases

Releases are automated with release-please (`.github/workflows/release.yml`, `release-please-config.json`,
`.release-please-manifest.json`). Three rules matter when working in this repo:

1. **Never edit `version` in `pyproject.toml` by hand.** It is the single source of truth and release-please owns
   it. `server/main.py` reads it via `importlib.metadata.version("semcode")` for MCP `serverInfo.version`.
2. **Never hand-edit `CHANGELOG.md` above the `1.1.0` heading.** Entries from `1.2.0` onward are generated from
   commit messages. The `0.1.0`–`1.1.0` entries are a hand-written historical reconstruction and are frozen.
3. **Commit messages must be Conventional Commits** — they drive the version bump and the changelog.
   `feat:` → minor, `fix:`/`perf:`/`deps:`/`refactor:` → patch, `feat!:` or `BREAKING CHANGE:` → major.
   Reserve major for breaking changes to MCP tool signatures or the config schema.

When a PR is squash-merged, the PR title becomes the commit on `main`, so the PR title must itself be a
well-formed Conventional Commit.
