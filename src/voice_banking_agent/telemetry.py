"""Logs, traces and metrics for every service.

Logs are JSON on stdout (Alloy ships container logs to Loki). Traces and metrics go over OTLP to Alloy,
which forwards them to Tempo and Prometheus. Every log line carries trace_id and call_id, so one bad
call can be followed from a Grafana panel to its logs and its trace.
"""

import contextvars
import json
import logging
import os
import re
import sys
import time

from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

call_id: contextvars.ContextVar[str] = contextvars.ContextVar("call_id", default="")
# For processes that serve exactly one call (each voice agent job): lines from threads and tasks that didn't
# inherit the context var (the media library's own logs) still carry the call id.
process_call_id = ""
# The call's root span (voice.call). Log lines carry its trace id even inside the framework's own spans, which
# belong to a provider with no exporter; our spans are parented to it explicitly (call_context()).
process_call_span: trace.Span | None = None


def start_call(cid: str, span: trace.Span | None = None):
    """Mark this task and process as serving call `cid`, with root span `span`. Returns the async end function.

    The end only clears the process-wide id if it still names this call, so a late clear never wipes a newer one.
    """
    global process_call_id, process_call_span
    call_id.set(cid)
    process_call_id = cid  # one job per process
    process_call_span = span

    async def end() -> None:
        global process_call_id, process_call_span
        if process_call_id == cid:
            process_call_id = ""
            process_call_span = None

    return end


def call_context() -> Context:
    """Parent for our spans: the call root if there is one, else a fresh trace (never the ambient span)."""
    return trace.set_span_in_context(process_call_span) if process_call_span else Context()


def _log_span_ids() -> tuple[str, str]:
    span = trace.get_current_span().get_span_context()
    root = process_call_span.get_span_context() if process_call_span else None
    if root is not None and root.is_valid:
        span = span if span.is_valid and span.trace_id == root.trace_id else root
    if not span.is_valid:
        return "", ""
    return format(span.trace_id, "032x"), format(span.span_id, "016x")


# Account numbers and phone numbers are long digit runs; card numbers never exist in full here.
# Keep the last 4 digits so a support engineer can still match a log line to a customer.
_LONG_DIGITS = re.compile(r"(?<!\d)(\d[\d ]{4,}\d)(\d{4})(?!\d)")
_DOB = re.compile(r"\b(19|20)\d{2}-\d{2}-\d{2}\b")


def mask(text: str) -> str:
    """Hide account/phone numbers (keep last 4) and ISO dates of birth in free text."""
    text = _LONG_DIGITS.sub(lambda m: "X" * len(re.sub(r"\D", "", m.group(1))) + m.group(2), text)
    return _DOB.sub("XXXX-XX-XX", text)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        trace_id, span_id = _log_span_ids()
        line = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": mask(record.getMessage()),
            "call_id": call_id.get() or process_call_id,
            "trace_id": trace_id,
            "span_id": span_id,
        }
        for key, value in getattr(record, "fields", {}).items():
            line[key] = mask(value) if isinstance(value, str) else value
        if record.exc_info:
            line["error"] = mask(self.formatException(record.exc_info))
        return json.dumps(line, ensure_ascii=False)


def setup(service: str, otlp_metrics: bool = True) -> None:
    """Call once at process start. The agent passes otlp_metrics=False: its metrics are Prometheus files."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    for name in ("uvicorn", "uvicorn.error"):  # uvicorn's own lines in the same JSON format
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True  # our middleware logs requests, with call_id

    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint:  # tests and one-off scripts run without a collector
        return
    resource = Resource.create({"service.name": service, "deployment.environment": os.environ.get("ENV", "dev")})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)
    if not otlp_metrics:
        return
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=10_000)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))


def log(logger: logging.Logger, level: int, msg: str, **fields) -> None:
    """Structured log line: log(logger, logging.INFO, "card blocked", card_id=12)."""
    logger.log(level, msg, extra={"fields": fields})


def flush_traces() -> None:
    """Send buffered spans now: a job process can exit right after its call."""
    provider = trace.get_tracer_provider()
    if hasattr(provider, "force_flush"):
        provider.force_flush(timeout_millis=3000)
