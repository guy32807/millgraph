"""Records what every agent did, as OpenTelemetry spans. They go to our own table, for the page that shows a case, and
to any tracing system if OTEL_EXPORTER_OTLP_ENDPOINT is set."""

import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime

import psycopg
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

from .config import settings

tracer = trace.get_tracer("millgraph")


def when(nanoseconds: int | None) -> datetime:
    return datetime.fromtimestamp((nanoseconds or 0) / 1e9, UTC)


class OurTable(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        rows = [
            (
                format(s.context.span_id, "016x"),
                format(s.context.trace_id, "032x"),
                format(s.parent.span_id, "016x") if s.parent else None,
                (s.attributes or {}).get("millgraph.case"),
                s.name,
                when(s.start_time),
                when(s.end_time),
                s.status.status_code.name,
                json.dumps(dict(s.attributes or {})),
            )
            for s in spans
            if s.context and s.instrumentation_scope and s.instrumentation_scope.name == "millgraph"
        ]
        try:
            with (
                psycopg.connect(settings.database_url, connect_timeout=3) as db,
                db.cursor() as cursor,
            ):
                cursor.executemany(
                    "INSERT INTO spans VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    rows,
                )
        except psycopg.Error:
            return SpanExportResult.FAILURE  # losing a trace is better than stopping the work
        return SpanExportResult.SUCCESS


def start(service: str) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OurTable(), schedule_delay_millis=1000))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return provider
