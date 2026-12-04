from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from server.telemetry import Telemetry, set_telemetry

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def read_fixture(fixtures_dir: Path):
    def _read(rel_path: str) -> bytes:
        return (fixtures_dir / rel_path).read_bytes()

    return _read


@dataclass
class OtelRecorder:
    """In-memory metrics and spans for the code under test (see the `otel` fixture)."""

    reader: InMemoryMetricReader
    exporter: InMemorySpanExporter
    tracer_provider: TracerProvider

    def points(self, name: str) -> list[Any]:
        data = self.reader.get_metrics_data()
        if data is None:
            return []
        return [
            point
            for rm in data.resource_metrics
            for sm in rm.scope_metrics
            for metric in sm.metrics
            if metric.name == name
            for point in metric.data.data_points
        ]

    def spans(self, name: str | None = None) -> list[ReadableSpan]:
        return [
            s
            for s in self.exporter.get_finished_spans()
            if name is None or s.name == name
        ]


@pytest.fixture
def otel() -> Iterator[OtelRecorder]:
    """Route semcode's telemetry to in-memory readers for one test.

    OpenTelemetry's global providers can be set only once per process, so this
    swaps semcode's `Telemetry` instance instead of touching the globals.
    """
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    previous = set_telemetry(
        Telemetry(meter_provider.get_meter("test"), tracer_provider.get_tracer("test"))
    )
    yield OtelRecorder(reader, exporter, tracer_provider)
    set_telemetry(previous)
    meter_provider.shutdown()
    tracer_provider.shutdown()
