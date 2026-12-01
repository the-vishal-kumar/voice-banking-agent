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


def start_call(cid: str):
    """Mark this task and process as serving call `cid`. Returns the async function that ends it.

    The end only clears the process-wide id if it still names this call, so a late clear never wipes a newer one.
    """
    global process_call_id
    call_id.set(cid)
    process_call_id = cid  # one job per process

    async def end() -> None:
        global process_call_id
        if process_call_id == cid:
            process_call_id = ""

    return end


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
        span = trace.get_current_span().get_span_context()
        line = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": mask(record.getMessage()),
            "call_id": call_id.get() or process_call_id,
            "trace_id": format(span.trace_id, "032x") if span.is_valid else "",
            "span_id": format(span.span_id, "016x") if span.is_valid else "",
        }
        for key, value in getattr(record, "fields", {}).items():
            line[key] = mask(value) if isinstance(value, str) else value
        if record.exc_info:
            line["error"] = mask(self.formatException(record.exc_info))
        return json.dumps(line, ensure_ascii=False)


def setup(service: str) -> None:
    """Call once at process start."""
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
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=10_000)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))


def log(logger: logging.Logger, level: int, msg: str, **fields) -> None:
    """Structured log line: log(logger, logging.INFO, "card blocked", card_id=12)."""
    logger.log(level, msg, extra={"fields": fields})
