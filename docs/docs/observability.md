---
id: observability
title: Observability
sidebar_position: 7.5
---

# Observability

semcode can export OpenTelemetry metrics and traces over OTLP. This shows which tools are called, how long they
take, how often they come back empty or fail, how much text they put into the agent's context, how many
embedding tokens indexing and search spend, and how long each indexing run takes and what it did.

Telemetry is **off by default**. With no `OTEL_*` variables set, semcode installs nothing and behaves exactly as
before.

## Turning it on

Point semcode at any OTLP/HTTP endpoint: an OpenTelemetry Collector, Grafana (Cloud or the `grafana/otel-lgtm`
image), Datadog, Honeycomb, Langfuse, Logfire or Sentry.

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

These standard OpenTelemetry variables are read by the SDK:

| Variable | Purpose |
|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Base OTLP/HTTP endpoint. Setting it (or a per-signal endpoint below) turns telemetry on. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | Per-signal endpoints. |
| `OTEL_EXPORTER_OTLP_HEADERS` | Extra headers, e.g. an API key for a hosted backend. |
| `OTEL_SERVICE_NAME` | `service.name` resource attribute. Defaults to `semcode`. |
| `OTEL_RESOURCE_ATTRIBUTES` | Extra resource attributes, e.g. `deployment.environment=prod`. |
| `OTEL_METRIC_EXPORT_INTERVAL` | Metric export interval in milliseconds (SDK default 60000). |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | Trace sampling. |
| `OTEL_SDK_DISABLED` | `true` keeps telemetry off even when an endpoint is set. |

One semcode setting changes what traces contain:

| Variable | Default | Purpose |
|---|---|---|
| `TELEMETRY_CAPTURE_CONTENT` | `false` | `true` records search query text, truncated to 500 characters, on `retrieval` spans. Keep it off when traces go to a shared or hosted backend. |

semcode exports over OTLP/HTTP (protobuf) only. It never uses a console exporter, because on the stdio transport
that would write to stdout and corrupt the JSON-RPC stream.

## Local Grafana stack

`docker-compose.observability.yml` adds a `lgtm` service (`grafana/otel-lgtm`: an OpenTelemetry Collector,
Prometheus, Tempo, Loki and Grafana in one container) and points semcode at it. No `.env` change is needed: the
overlay sets `OTEL_EXPORTER_OTLP_ENDPOINT=http://lgtm:4318` and a 10-second metric export interval on the
`semcode` service, overriding the same variables in `.env`.

```bash
make docker-up-observability                          # rebuild semcode and start it with the stack
make docker-build-restart-jina-with-config OBSERVABILITY=1   # or add OBSERVABILITY=1 to any docker-* target
make grafana-dashboard                                # open http://localhost:3000 (admin / admin)
make observability-down                               # stop the stack; its data volume is kept
make claude-otel                                      # start Claude Code exporting to the stack (see below)
```

All three ports are published on loopback only: Grafana on `3000`, and OTLP on `4317` (gRPC) and `4318` (HTTP)
so other tools on the host, such as Claude Code, can export to the same collector.

To fill the dashboard, call a few tools from your MCP client, and run `make index-code` / `make index-history` for
the Indexing and Embeddings rows.

The **semcode** dashboard (Dashboards → semcode) is provisioned automatically. Its JSON lives in
`observability/grafana/dashboards/semcode.json`; to use it with another Grafana, import that file
(Dashboards → New → Import) and pick Prometheus and Tempo data sources with the uids `prometheus` and `tempo`, or
edit the uids in the JSON. Its rows:

| Row | Panels |
|---|---|
| Overview | Tool calls, error rate (`error` + `upstream_error`), p95 tool latency, clients, result characters, ≈ context tokens (characters ÷ 4) |
| Tools | Calls and outcomes per minute, p95 latency and result characters by tool, a per-tool table with p50/p95, average result size and the share of results over 40k / 50k characters |
| Search quality | Zero-result rate and average results per search, by tool |
| Embeddings | Embedding tokens, estimated cost, requests and retries; tokens per minute by purpose and by model; embedding request p95 latency; retries by dependency and reason |
| Indexing | Runs, failed runs, files indexed and failed, chunks written; average run duration by service; files and history commits by outcome; chunks by service |
| Agent side (Claude Code) | Claude Code's cost, the cost and tokens of requests that used a semcode result, their share of total cost, ≈ semcode result tokens for comparison, sessions; tokens by type, cost by semcode tool, cost by model. Needs [Claude Code telemetry](#claude-code-telemetry). |
| Dependencies | Outbound requests, p95 latency and errors by host (embedding API, GitHub/GitLab, Qdrant), file-cache hit ratio |
| Traces | Recent `tools/call` traces and recent indexing runs from Tempo |

The cost panel multiplies embedding tokens by the **Embedding price** variable at the top of the dashboard
(USD per million input tokens). It is `0` until you enter your provider's price.

For ad-hoc queries, open **Explore**:

- **Prometheus** for metrics, e.g.
  `sum by (gen_ai_tool_name, semcode_tool_outcome) (mcp_server_operation_duration_seconds_count)`.
- **Tempo** for traces: search for `service.name = semcode`.

Grafana describes this image as development/demo grade. For a long-lived team setup, run the Collector, Prometheus
(or Mimir), Tempo, Loki and Grafana separately, and point `OTEL_EXPORTER_OTLP_ENDPOINT` at your Collector.

## Claude Code telemetry

semcode can't see the model's tokens: per the MCP semantic conventions, servers don't report them. Claude Code
can export its own token and cost metrics to the same collector, and the dashboard's **Agent side** row puts them
next to semcode's numbers. "Tokens" then means three different things:

| | What it is | Measured by |
|---|---|---|
| Embedding tokens | Indexing, plus one embedding per search, on the embedding provider's bill | semcode (Embeddings row) |
| Context tokens | The size of semcode's results in the agent's context: semcode's marginal cost | semcode, result characters ÷ 4 |
| LLM tokens and cost | Whole API requests that consumed a semcode result, on the Anthropic bill | Claude Code (Agent side row) |

The third row counts everything those requests carried: system prompt, history, cache reads. It measures what
turns that used semcode cost, not semcode's share of it.

### Setup

With the local stack running, start Claude Code through the launcher:

```bash
make claude-otel                    # or: scripts/claude-otel.sh
make claude-otel ARGS=--resume      # claude arguments go in ARGS
CLAUDE_OTEL_TRACES=1 make claude-otel   # also export Claude Code's beta traces
```

It checks that the collector answers on `localhost:4318` (override with `SEMCODE_OTLP_ENDPOINT`), then runs
`claude` with the telemetry variables set for that process only. Other Claude Code sessions and projects are
unaffected, and there's nothing to remove when you stop the stack.

**To export from every session instead,** put the variables in your shell profile or in the `env` block of
`~/.claude/settings.json`. Claude Code ignores them in a repository's `.claude/settings.json`. They then apply to
every session in every project, so remove them when the stack is down:

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "http://localhost:4318/v1/metrics",
    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://localhost:4318/v1/logs",
    "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "cumulative",
    "OTEL_METRIC_EXPORT_INTERVAL": "10000",
    "OTEL_LOG_TOOL_DETAILS": "1"
  }
}
```

Either way, settings are read at startup, so start a new session. In Grafana's Explore, `claude_code_session_count_total` should appear after a
few seconds.

- **`OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative` is required with the local stack.** Claude Code
  exports delta counters by default, and the Prometheus in `grafana/otel-lgtm` doesn't store delta metrics.
- **`OTEL_LOG_TOOL_DETAILS=1` puts semcode's name on the cost and token metrics.** Without it Claude Code reports
  every user-configured MCP server as `"custom"`. The cost and token counters honour it from Claude Code
  v2.1.273; from v2.1.222 they attribute a request to a server only when it consumed that server's tool result.
- **The dashboard's "semcode MCP name" variable** must match the name semcode is registered under in Claude Code
  (`claude mcp add <name> ...`). It defaults to `semcode`.
- **Traces (optional):** `CLAUDE_OTEL_TRACES=1` with the launcher, or add
  `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1`, `OTEL_TRACES_EXPORTER=otlp` and
  `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://localhost:4318/v1/traces`. For now Claude Code's traces and
  semcode's show up as separate traces.

### Privacy

`OTEL_LOG_TOOL_DETAILS=1` doesn't only name MCP servers. It also exports Bash commands, tool inputs (file paths,
URLs, search patterns) and skill names, and Claude Code's metrics carry your account and session ids, plus your
email when available. That is fine for the loopback-only local stack. Before pointing Claude Code at a shared or
hosted backend, decide deliberately whether it may hold that content. The launcher only enables it for the
sessions you start with it.

## What is exported

### Traces

- **One span per MCP message**, from the MCP Python SDK, e.g. `tools/call search_code`. It carries
  `mcp.method.name`, `gen_ai.tool.name` and, on failure, `error.type`.
- **HTTP client spans** for outbound calls made with httpx: the embedding API, GitHub/GitLab and Qdrant's REST API.
  Calls to PostgreSQL (`VECTOR_STORE=pgvector`) are not traced yet.
  They nest under the tool call that made them.
- **`embeddings {model}`** (CLIENT), one per embedding API request (one batch). It carries
  `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` and `semcode.embedding.purpose`, and
  sits around that request's HTTP span.
- **One trace per indexing run:** `semcode.index {service}` for code and `semcode.history {service}` for commit
  history, whether started by the `reindex` / `index_history` tools or the `/reindex` / `/reindex-history`
  endpoints. Underneath are phase spans, never one per file:
  - code: `discovery`, `discovery.index_state`, `fetch_parse` (the producer, which overlaps the next two),
    `embed` and `upsert` per batch, and `cleanup`;
  - history: `discovery`, `discovery.index_state`, `fetch_diffs`, `embed` and `upsert`.

  The root span carries the run's counts, e.g. `semcode.index.files.failed`, and `error.type` if it failed.
- **`retrieval`** (INTERNAL) in `search_code`, `find_usages` and `search_commits`, around the query embedding and
  the vector search, with `gen_ai.retrieval.top_k`. The query text is added only with
  `TELEMETRY_CAPTURE_CONTENT=true`.

### Metrics

| Metric | Type | Attributes |
|---|---|---|
| `mcp.server.operation.duration` (s) | histogram | `mcp.method.name`, `mcp.protocol.version`, `network.transport`, `semcode.client.name`; on `tools/call` also `gen_ai.tool.name`, `semcode.tool.outcome`, `error.type` |
| `semcode.tool.result.size` (`{char}`) | histogram | `gen_ai.tool.name`, `semcode.tool.outcome` |
| `semcode.search.results` (`{result}`) | histogram | `gen_ai.tool.name` (search tools only) |
| `semcode.cache.requests` | counter | `semcode.cache.result` = `hit` \| `miss` \| `bypass` |
| `gen_ai.client.embeddings.operation.input_tokens` (`{token}`) | histogram | `gen_ai.provider.name`, `gen_ai.request.model`, `semcode.embedding.purpose` |
| `gen_ai.client.embeddings.duration` (s) | histogram | as above, plus `error.type` |
| `semcode.retries` | counter | `semcode.dependency` (provider, `github`, `gitlab`), `semcode.retry.reason` = `rate_limit` \| `5xx` \| `transport` |
| `semcode.index.duration` (s) | histogram | `semcode.service`, `semcode.index.kind` = `code` \| `history`, `error.type` |
| `semcode.index.files` | counter | `semcode.service`, `semcode.file.outcome` = `indexed` \| `skipped` \| `empty` \| `failed` |
| `semcode.index.chunks` | counter | `semcode.service` |
| `semcode.history.commits` | counter | `semcode.service`, `semcode.commit.outcome` = `new` \| `skipped` \| `diff_updated` |
| `http.client.request.duration` (s) | histogram, from the httpx instrumentation | `server.address`, `http.request.method`, `http.response.status_code`, `error.type` |

- **`semcode.tool.result.size`** counts the characters of text a tool returned. Divide by about 4 for a rough
  token estimate. The buckets bracket Claude Code's limits: a warning at about 10k tokens (≈ 40k characters),
  results over 50k characters saved to a file, and a 25k-token cap (≈ 100k characters).
- **`semcode.search.results`** comes from `search_code`, `find_symbol`, `find_usages` and `search_commits`. Its
  lowest bucket gives the zero-result rate.
- **`semcode.cache.requests`** covers the `get_code_context` file-content cache. `bypass` means the entry had no
  blob SHA to key the cache on.
- **Embedding tokens** are the counts each provider reports for a request: `usage.prompt_tokens` (OpenAI),
  `usage.total_tokens` (Voyage, Jina API), `prompt_eval_count` (Ollama) and the `x-compute-tokens` response
  header (local TEI). A provider that reports none records no token metric. `gen_ai.request.model` is omitted
  for local TEI, whose model is set in `docker-compose.yaml` rather than in semcode.
- **`semcode.embedding.purpose`** is `index` (code indexing), `history` (commit indexing) or `query` (searches).
- **`semcode.retries`** counts attempts that were retried, not the final failed attempt.
- **Indexing file outcomes:** `skipped` means unchanged since the last run (same blob SHA); `empty` means the file
  has no indexable symbols; `failed` means its fetch, parse or embedding failed, so its previous index entries were
  kept. A run that raises records `error.type` on `semcode.index.duration` and no file counts. The duration starts
  once the run holds its per-service lock, so it excludes waiting for a concurrent run.
- **`http.client.request.duration`** uses the stable HTTP semantic conventions: semcode sets
  `OTEL_SEMCONV_STABILITY_OPT_IN=http` unless you set it yourself. `server.address` tells the embedding API,
  GitHub/GitLab and Qdrant apart.
- **`semcode.client.name`** is the client's self-reported name mapped onto a short list (`claude-code`,
  `claude-ai`, `cursor`, `vscode`, `windsurf`, `cline`, `zed`, `codex`, `gemini-cli`, `mcp-inspector`), with
  `other` for anything else and `unknown` when the client sent none.

In Prometheus, dots become underscores and unit and `_total` suffixes are added, e.g.
`mcp_server_operation_duration_seconds`. Check the names in your backend before writing queries.

### Tool outcomes

semcode tools report problems as ordinary text so the model can read them, which hides them from error-rate
panels. `semcode.tool.outcome` labels each tool call instead. What the model sees doesn't change.

| Outcome | Meaning |
|---|---|
| `ok` | The tool returned a normal result. |
| `empty` | A search or listing found nothing (`search_code`, `find_symbol`, `find_usages`, `search_commits`, `list_indexed_services`). |
| `not_found` | The requested file, symbol, commit or service isn't in the index or config. |
| `upstream_error` | A dependency failed: fetching a file from GitHub/GitLab, or reaching Qdrant. |
| `error` | The call failed: the tool raised, the tool name is unknown, or the parameters were invalid. `error.type` says which. |

## Privacy

- **Metric attributes come from an allowlist only:** tool, method, outcome, error type, normalized client name,
  transport, embedding provider, model and purpose, retry dependency and reason, indexed service name and
  indexing outcomes. Query text, file paths, symbol names, commit SHAs and repo names are never metric attributes.
- **Outbound URLs are trimmed:** HTTP client spans keep only the scheme and host (e.g. `https://api.github.com`),
  because full GitHub/GitLab URLs name repos and file paths.
- **Tool names are bounded:** a name the server doesn't register is recorded as `unknown`.
- **Tool arguments and results are never recorded,** on metrics or spans. They are private source code, and traces
  may go to a hosted backend. The one exception is opt-in: `TELEMETRY_CAPTURE_CONTENT=true` adds search query
  text to `retrieval` spans.
