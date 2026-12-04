---
id: observability
title: Observability
sidebar_position: 7.5
---

# Observability

semcode can export OpenTelemetry metrics and traces over OTLP. This shows which tools are called, how long they
take, how often they come back empty or fail, and how much text they put into the agent's context.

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
```

All three ports are published on loopback only: Grafana on `3000`, and OTLP on `4317` (gRPC) and `4318` (HTTP)
so other tools on the host, such as Claude Code, can export to the same collector.

The **semcode** dashboard (Dashboards → semcode) is provisioned automatically. Its JSON lives in
`observability/grafana/dashboards/semcode.json`; to use it with another Grafana, import that file
(Dashboards → New → Import) and pick Prometheus and Tempo data sources with the uids `prometheus` and `tempo`, or
edit the uids in the JSON. Its rows:

| Row | Panels |
|---|---|
| Overview | Tool calls, error rate (`error` + `upstream_error`), p95 tool latency, clients, result characters, ≈ context tokens (characters ÷ 4) |
| Tools | Calls and outcomes per minute, p95 latency and result characters by tool, a per-tool table with p50/p95, average result size and the share of results over 40k / 50k characters |
| Search quality | Zero-result rate and average results per search, by tool |
| Dependencies | Outbound requests, p95 latency and errors by host (embedding API, GitHub/GitLab, Qdrant), file-cache hit ratio |
| Traces | Recent `tools/call` traces from Tempo |

Embedding tokens and indexing runs aren't on it yet: they arrive with later telemetry releases.

For ad-hoc queries, open **Explore**:

- **Prometheus** for metrics, e.g.
  `sum by (gen_ai_tool_name, semcode_tool_outcome) (mcp_server_operation_duration_seconds_count)`.
- **Tempo** for traces: search for `service.name = semcode`.

Grafana describes this image as development/demo grade. For a long-lived team setup, run the Collector, Prometheus
(or Mimir), Tempo, Loki and Grafana separately, and point `OTEL_EXPORTER_OTLP_ENDPOINT` at your Collector.

## What is exported

### Traces

- **One span per MCP message**, from the MCP Python SDK, e.g. `tools/call search_code`. It carries
  `mcp.method.name`, `gen_ai.tool.name` and, on failure, `error.type`.
- **HTTP client spans** for outbound calls made with httpx: the embedding API, GitHub/GitLab and Qdrant's REST API.
  They nest under the tool call that made them.

### Metrics

| Metric | Type | Attributes |
|---|---|---|
| `mcp.server.operation.duration` (s) | histogram | `mcp.method.name`, `mcp.protocol.version`, `network.transport`, `semcode.client.name`; on `tools/call` also `gen_ai.tool.name`, `semcode.tool.outcome`, `error.type` |
| `semcode.tool.result.size` (`{char}`) | histogram | `gen_ai.tool.name`, `semcode.tool.outcome` |
| `semcode.search.results` (`{result}`) | histogram | `gen_ai.tool.name` (search tools only) |
| `semcode.cache.requests` | counter | `semcode.cache.result` = `hit` \| `miss` \| `bypass` |
| `http.client.request.duration` (s) | histogram, from the httpx instrumentation | `server.address`, `http.request.method`, `http.response.status_code`, `error.type` |

- **`semcode.tool.result.size`** counts the characters of text a tool returned. Divide by about 4 for a rough
  token estimate. The buckets bracket Claude Code's limits: a warning at about 10k tokens (≈ 40k characters),
  results over 50k characters saved to a file, and a 25k-token cap (≈ 100k characters).
- **`semcode.search.results`** comes from `search_code`, `find_symbol`, `find_usages` and `search_commits`. Its
  lowest bucket gives the zero-result rate.
- **`semcode.cache.requests`** covers the `get_code_context` file-content cache. `bypass` means the entry had no
  blob SHA to key the cache on.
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

- **Metric attributes come from an allowlist only:** tool, method, outcome, error type, normalized client name and
  transport. Query text, file paths, symbol names, commit SHAs and repo names are never metric attributes.
- **Outbound URLs are trimmed:** HTTP client spans keep only the scheme and host (e.g. `https://api.github.com`),
  because full GitHub/GitLab URLs name repos and file paths.
- **Tool names are bounded:** a name the server doesn't register is recorded as `unknown`.
- **Tool arguments and results are never recorded,** on metrics or spans. They are private source code, and traces
  may go to a hosted backend.
