---
id: storage
title: Storage
sidebar_position: 8
---

# Storage

semcode keeps its index in a vector database, chosen with `VECTOR_STORE`:

| | Qdrant (default) | PostgreSQL + pgvector |
|---|---|---|
| Choose it when | You want the simplest setup | You already run PostgreSQL, or need the index in your existing backups and access rules |
| Start with Docker | `make docker-up` | `make docker-up PGVECTOR=1` |
| Needs | Any recent Qdrant | pgvector 0.8.0 or later, with `pg_trgm` |
| Embedding size | No practical limit | Up to 4,000 dimensions |
| Lookup of a fragment inside a word | Scans the whole collection | Uses an index, for fragments of 3 or more characters |

Both rank search results the same way, apart from ties and the approximation every vector index makes. Both use
the same three collections, described below; in PostgreSQL each one is a table. The first two can be renamed with
`SYMBOLS_COLLECTION` and `COMMITS_COLLECTION` (see [Configuration](configuration.md#vector-store)).

**Switching backends** starts with an empty index, so run a full reindex afterwards. The old index is left as it
was. Repos registered through `POST /reindex` are stored in the database too, and have to be registered again.

The sections below use Qdrant's terms; [PostgreSQL tables](#postgresql-tables) lists what differs.

---

## `code_symbols`

One point per parsed symbol, carrying **two** named vectors:

- `text-dense` — cosine distance, HNSW (`m=16`, `ef_construct=128`), size determined by the embedding provider
  (see [Dense Vectors](dense-vectors.md))
- `text-sparse` — BM25 over code-identifier subword tokens, in-memory sparse index
  (see [Sparse Vectors](sparse-vectors.md))

`search_code` queries both via a Qdrant `query_points` call with `FusionQuery(fusion=RRF)` — see
[Retrieval with RRF](retrieval-rrf.md).

**Indexed payload fields** (`language`, `service`, `symbol_type`, `chunk_tier`, `parent_name`, `file_path`) are
usable as filters. `search_code` and `find_symbol` expose `chunk_tier` (`"method"` or `"class"`) directly, so a
query can be scoped to just classes or just methods.

The full payload also includes `signature`, `docstring`, `annotations`, `package`, `start_line`, `end_line`,
`file_hash`, `indexed_at`, and language-specific extras (`http_method`, `http_route`, `spring_stereotype`,
`lombok_annotations`, `is_async`, `uses_memo`, …). See [Data Model](ingestion.md#data-model) for the full field list.

---

## `git_commits`

Git history indexing is a separate, optional pipeline (`server/indexer/git_history.py`), triggered by the
`index_history` MCP tool or `POST /reindex-history`. It embeds commit messages and changed file paths. Full
unified diffs are stored in the payload and retrievable via the `get_commit` tool. The number of commits per
service is capped by `GIT_HISTORY_MAX_COMMITS` (default 500).

Each commit is one **dense-only** vector (cosine, HNSW `m=16` / `ef_construct=128`) — there is no BM25 vector,
so `search_commits` is pure semantic search.

Payload: `sha`, `service`, `message`, `author_name`, `author_email`, `committed_at`, `indexed_at`, `has_diff`,
`diff_truncated`, and `files` (array of changed files with `filename`, `status`, `additions`, `deletions`,
`patch`). `sha`, `service`, `author_name`, and `has_diff` are indexed payload fields.

---

## `service_registry`

Holds services registered on the fly through `POST /reindex` with an inline `repo`. See
[Dynamic Service Registration](configuration.md#dynamic-service-registration).

---

## PostgreSQL tables

- **`code_symbols`** has the dense vector in `embedding`, the BM25 vector in `sparse` (`sparsevec`) and the full
  payload in `payload` (`jsonb`). The fields used for filtering and statistics are also plain columns.
- **Dense search** uses an HNSW index with the same settings as Qdrant. Vectors with more than 2,000 dimensions are
  stored as half-precision `halfvec`, because pgvector can't index larger `vector` columns.
- **Keyword search** has no index and scores every symbol that passes the filters: about 30 ms for 100,000 symbols
  in a local test. pgvector's sparse index can't hold symbols with more than 1,000 distinct tokens.
- **BM25 token ids** are reduced to fit `sparsevec`, which allows ids up to 1,000,000,000.
- **NUL characters** are dropped from stored source code, because PostgreSQL can't store them.
- **`service_registry`** is a plain table without a vector.

For Docker, `make pgvector-psql` opens a SQL prompt. Reindexing a lot of code leaves dead rows behind, which
PostgreSQL's autovacuum cleans up, so keep it enabled.

---

## Resetting

**PostgreSQL:** `make pgvector-clean` drops `code_symbols` and `git_commits` in the Docker setup. The next
reindex recreates them; until then searches fail.

**Qdrant:** `make qdrant-clean` deletes `code_symbols` and `git_commits`; `make qdrant-dashboard` opens the Qdrant UI. Dropping
the collections is also how you switch to an embedding provider with a different vector size — see
[Startup Validation](configuration.md#startup-validation).
