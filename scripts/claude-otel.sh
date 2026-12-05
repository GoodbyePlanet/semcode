#!/usr/bin/env bash
# Start Claude Code with OpenTelemetry export to the local Grafana stack
# (docker-compose.observability.yml), for this session only.
#
# The variables are set on this one process, so other Claude Code sessions and
# projects are unaffected and nothing needs cleaning up afterwards. Any arguments
# are passed to `claude`, e.g. `scripts/claude-otel.sh --resume`.
#
# OTEL_LOG_TOOL_DETAILS=1 makes Claude Code name semcode on its token and cost
# metrics, but it also exports Bash commands, tool inputs and file paths. That is
# why this only targets a loopback endpoint; see docs/docs/observability.md.
set -euo pipefail

endpoint="${SEMCODE_OTLP_ENDPOINT:-http://localhost:4318}"
endpoint="${endpoint%/}"

if ! command -v claude >/dev/null 2>&1; then
  echo "claude-otel: the 'claude' command was not found on PATH." >&2
  exit 1
fi

# Any HTTP answer (the collector returns 404 for /) means it is listening.
if ! curl -s -o /dev/null --max-time 2 "$endpoint/"; then
  echo "claude-otel: no OTLP collector at $endpoint." >&2
  echo "Start the stack first: make docker-up-observability (or OBSERVABILITY=1 on any docker-* target)." >&2
  exit 1
fi

export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_METRICS_ENDPOINT="$endpoint/v1/metrics"
export OTEL_EXPORTER_OTLP_LOGS_ENDPOINT="$endpoint/v1/logs"
# The Prometheus in grafana/otel-lgtm doesn't store delta counters, Claude Code's default.
export OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative
export OTEL_METRIC_EXPORT_INTERVAL=10000
export OTEL_LOG_TOOL_DETAILS=1

# CLAUDE_OTEL_TRACES=1 adds Claude Code's beta traces.
if [[ "${CLAUDE_OTEL_TRACES:-}" == "1" ]]; then
  export CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1
  export OTEL_TRACES_EXPORTER=otlp
  export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="$endpoint/v1/traces"
fi

echo "claude-otel: exporting Claude Code telemetry to $endpoint for this session." >&2
exec claude "$@"
