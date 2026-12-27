"""OpenTelemetry tracer-provider setup, on only when OTEL_TRACES_ENABLED=true.
Callers add their own instrumentation. Needs the `logging` extra."""

import logging
import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.propagate import inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExportResult

logger = logging.getLogger(__name__)


class _ResilientOTLPSpanExporter(OTLPSpanExporter):
    """The stock exporter can raise from export() (a retry timeout can go
    negative). Telemetry must not take down what it observes, so log and report failure."""

    def export(self, spans):
        try:
            return super().export(spans)
        except Exception:
            logger.warning("span export failed unexpectedly — dropping this batch", exc_info=True)
            return SpanExportResult.FAILURE


def init_tracer_provider(default_service_name: str) -> bool:
    """Register a TracerProvider from OTEL_* variables; False if tracing
    is off."""
    if os.environ.get("OTEL_TRACES_ENABLED", "").lower() != "true":
        return False

    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": os.environ.get("OTEL_SERVICE_NAME", default_service_name)}
        )
    )
    provider.add_span_processor(
        BatchSpanProcessor(
            _ResilientOTLPSpanExporter(
                endpoint=f"{os.environ['OTEL_EXPORTER_OTLP_ENDPOINT']}/v1/traces"
            )
        )
    )
    trace.set_tracer_provider(provider)
    return True


def inject_trace_headers(headers: dict | None = None) -> dict:
    """`headers` plus the current trace context."""
    result = dict(headers or {})
    inject(result)
    return result
