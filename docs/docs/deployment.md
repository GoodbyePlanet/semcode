---
id: deployment
title: Deployment
sidebar_position: 1.5
---

# Deployment

semcode runs as three containers defined in `docker-compose.yaml`: Qdrant (or [PostgreSQL](#postgresql-instead-of-qdrant) or [Milvus](#milvus-instead-of-qdrant)), the semcode MCP server, and
(optionally) a local Jina embedding model served by HuggingFace TEI.

**Prerequisites:** Docker, and a GitHub token with `Contents: read` on the repos you want indexed. For running
the server outside Docker (stdio clients, development) you also need Python 3.12+ and
[uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env   # then set GITHUB_TOKEN
```

---

## Choosing an embedding path

**Path A — local Jina via TEI (default, no API key required):**

```bash
make docker-up-jina
# or: docker compose --profile jina up -d
```

**Path B — hosted provider (Voyage / OpenAI / Jina API) or local Ollama:**

```bash
# 1. In .env, set EMBEDDINGS_PROVIDER=voyage|openai|jina-api|ollama and the relevant API key / URL.
# 2. Then start without the jina profile — the jina-embeddings container will not start:
make docker-up
# or: docker compose up -d
```

:::warning No automatic fallback

The default `EMBEDDINGS_PROVIDER` is `jina`. If you start without `--profile jina` but leave the provider on the
default, semcode boots (Jina is `required: false` in compose) but the first embedding call fails with a
connection error.

:::

See [Configuration](configuration.md) for every provider variable, and
[Startup Validation](configuration.md#startup-validation) before switching providers on an existing index.

---

## PostgreSQL instead of Qdrant

[Storage](storage.md) helps you choose a database.

**With the bundled PostgreSQL:** add `PGVECTOR=1` to any `docker-*` target. It layers `docker-compose.pgvector.yml` on
top, which starts PostgreSQL with pgvector and leaves Qdrant out:

```bash
make docker-up PGVECTOR=1        # hosted provider
make docker-up-jina PGVECTOR=1   # local Jina
# or: docker compose -f docker-compose.yaml -f docker-compose.pgvector.yml up -d
```

Use the flag on every target from then on, because a plain `make docker-up` goes back to Qdrant. Before changing from
one to the other, stop the old stack with `docker compose down` (add the same `-f` files it was started with). That
keeps the data.

**With a PostgreSQL you already run:** don't use the overlay. Set these in `.env` and start as usual:

```bash
VECTOR_STORE=pgvector
PGVECTOR_DSN=postgresql://user:password@db.example.com:5432/semcode?sslmode=require
```

The bundled Qdrant still starts in this case, unused. See
[Configuration](configuration.md#postgresql--pgvector) for the required version, extensions and connection poolers.

---

## Milvus instead of Qdrant

**With the bundled Milvus:** add `MILVUS=1` to any `docker-*` target. It layers `docker-compose.milvus.yml` on top, which
starts Milvus as a single container and leaves Qdrant out. It needs Docker Compose 2.23.1 or later.

```bash
make docker-up MILVUS=1        # hosted provider
make docker-up-jina MILVUS=1   # local Jina
# or: docker compose -f docker-compose.yaml -f docker-compose.milvus.yml up -d
```

As with PostgreSQL, use the flag on every target from then on, and stop the old stack before changing databases.

**With a Milvus you already run, or Zilliz Cloud:** don't use the overlay. Set these in `.env` and start as usual:

```bash
VECTOR_STORE=milvus
MILVUS_URI=https://milvus.example.com:19530
MILVUS_TOKEN=user:password
```

The bundled Qdrant still starts in this case, unused. See [Configuration](configuration.md#milvus) for all settings.

---

## Services

| Service                   | Profile | Port                         | Volume                                              | Purpose                |
|---------------------------|---------|------------------------------|-----------------------------------------------------|------------------------|
| **Qdrant**                | always  | `6333` (HTTP), `6334` (gRPC) | `qdrant_data`                                       | Vector DB              |
| **PostgreSQL** (`postgres`) | `PGVECTOR=1` overlay, replaces Qdrant | `5433`                | `postgres_data`                                     | Vector DB              |
| **Milvus** (`milvus`) | `MILVUS=1` overlay, replaces Qdrant | `19530` | `milvus_data` | Vector DB |
| **Jina Embeddings** (TEI) | `jina`  | `8087`                       | `embeddings_cache`                                  | Embedding model server |
| **semcode MCP**           | always  | `8090`                       | mounts `./config.yaml` read-only with `-with-config` | MCP + HTTP server      |
| **Grafana LGTM** (`lgtm`) | `OBSERVABILITY=1` overlay | `3000` (Grafana), `4317`/`4318` (OTLP) | `lgtm_data` | Optional local telemetry stack and dashboard |

All services have health checks and persistent volumes. The server starts with empty collections — trigger an
initial index with the `reindex` MCP tool or [`POST /reindex`](http-api.md).

### Network exposure

Every port above is published on the host's loopback interface only (`127.0.0.1:<port>`). From the machine
running Docker everything works as usual (`http://localhost:8090/mcp`, the Qdrant dashboard, `make index-code`),
but other machines on the network cannot connect.

That is deliberate: by default none of these services is authenticated. Anyone who can reach port `8090` can
search the indexed (private) code and call `/reindex`, which spends your `GITHUB_TOKEN` quota and embedding
credits, and anyone who can reach `6333` can read or delete the Qdrant collections directly.
The bundled PostgreSQL on `5433` has a well-known default password, so set `PGVECTOR_PASSWORD` in `.env` before its
first start if you plan to expose it. The bundled Milvus on `19530` has no authentication at all, so don't expose it.

Inside the container semcode still binds to `0.0.0.0` (compose sets `MCP_HOST`), which Docker's port forwarding
requires. To make the server reachable from other machines, change its mapping to `"8090:8090"` and turn on
authentication first. Keep Qdrant and the embedding server on loopback or on a private Docker network.

#### Authentication

Set `MCP_AUTH_TOKEN` in `.env` to require `Authorization: Bearer <token>` on every request, both MCP and
`/reindex*`:

```bash
echo "MCP_AUTH_TOKEN=$(openssl rand -hex 32)" >> .env
```

Then give the same token to your MCP clients (see the README's *Authenticated server* client config) and to CI
(the `SEMCODE_TOKEN` secret in the [GitHub Actions example](https://github.com/GoodbyePlanet/semcode/blob/main/examples/github-actions/reindex-on-merge.yml)).
Whether you need it depends on who can reach the server:

| Deployment | Who can reach it | `MCP_AUTH_TOKEN` |
|---|---|---|
| Laptop / Docker with loopback ports / `stdio` | only you | not needed |
| Org server behind a VPN | every VPN user, CI runners, any compromised device on the VPN | **recommended** — a VPN says "employee", not "allowed to read these repos", and `GITHUB_TOKEN` likely reads more than every VPN user can |
| No VPN (public IP, cloud VM, ingress) | the internet | **mandatory**, plus TLS at a reverse proxy or ingress |

The token is a single shared secret, not per-user auth: anyone holding it has full access, including `/reindex`.
It travels in a header, so put TLS in front of any server that isn't on loopback. When semcode listens on a
non-loopback address without a token, it logs a warning at startup (expected inside the default Docker setup,
where the published port is loopback-only).

Qdrant can be locked down too: set `QDRANT_API_KEY` in `.env` and compose starts Qdrant with that key required,
while semcode sends it on every request. Do the same when pointing `QDRANT_URL` at Qdrant Cloud or a shared Qdrant,
and use an `https://` URL for any Qdrant that isn't on the same host or Docker network (see
[Configuration](configuration.md#qdrant)).

---

## Curated services with `config.yaml`

You don't need a `config.yaml` at all — a missing file is treated as zero configured services, and repos can
register themselves through [`POST /reindex`](http-api.md#registering-a-repo-without-configyaml). That is why
`docker-compose.yaml` does **not** mount `config.yaml` by default, so `make docker-up` / `make docker-up-jina`
work out of the box.

If you also want curated services, copy `config.example.yaml` to `config.yaml` (see
[config.yaml Structure](configuration.md#configyaml-structure)) and use the `-with-config` targets, which layer
`docker-compose.config-yaml.yml` on top to add the mount:

```bash
make docker-up-with-config        # hosted provider
make docker-up-jina-with-config   # local Jina
# or: docker compose -f docker-compose.yaml -f docker-compose.config-yaml.yml up -d
```

Don't hand-edit the volume line in `docker-compose.yaml` itself — bind-mounting a `config.yaml` that doesn't exist
on the host silently creates an empty directory there, which breaks the server (surfaced as a clear error:
`CONFIG_PATH (...) is a directory, not a file`).

---

## Observability (optional)

`docker-compose.observability.yml` adds a local Grafana stack (`grafana/otel-lgtm`) with a provisioned semcode
dashboard, and points semcode's OpenTelemetry export at it. Add `OBSERVABILITY=1` to any `docker-*` target:

```bash
make docker-up-observability                   # rebuild semcode and start it with the stack
make docker-up-with-config OBSERVABILITY=1     # or with any other target (this one doesn't rebuild)
make grafana-dashboard                         # open http://localhost:3000 (admin / admin)
make observability-down                        # stop the stack, keep its data
make claude-otel                               # start Claude Code exporting its token and cost data to it
```

See [Observability](observability.md) for the dashboard, the exported metrics and spans, and how to send Claude
Code's token and cost data to the same stack.

---

## GitHub token at scale

A single `GITHUB_TOKEN` reads every repo semcode indexes. For a handful of `config.yaml` entries, a fine-grained
PAT scoped to those repos is fine. For org-wide self-registration — where any repo can onboard itself just by
adding the [GitHub Actions workflow](https://github.com/GoodbyePlanet/semcode/blob/main/examples/github-actions/reindex-on-merge.yml)
— a PAT would need its repo list updated every time a new repo starts using it. A GitHub App installed org-wide
(all repositories, `Contents: read`) avoids that. GitHub Enterprise Server is supported via `GITHUB_API_URL`.

---

## Transports

The server speaks `streamable-http` by default at `http://localhost:8090/mcp`. Set `MCP_TRANSPORT` to change it:

- **`stdio`** — the MCP client spawns the server itself:
  `uv run --directory /path/to/semcode python -m server.main` with `MCP_TRANSPORT=stdio`. Qdrant must still be
  reachable (e.g. `docker compose up -d qdrant`) and dependencies installed (`uv sync`), or PostgreSQL with
  `uv sync --extra pgvector`, or Milvus with `uv sync --extra milvus`. `GITHUB_TOKEN`,
  `QDRANT_URL`, and the embedding variables are still read from `.env` in the project directory.
- **`sse`** — the legacy MCP HTTP transport, superseded by `streamable-http`. Only use it for clients that don't
  support `streamable-http` yet. The endpoint is `http://localhost:8090/sse`.

Client configuration snippets for each transport are in the
[README](https://github.com/GoodbyePlanet/semcode#-connecting-other-clients).
