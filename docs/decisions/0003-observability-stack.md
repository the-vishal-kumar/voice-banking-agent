# 3. Observability: Grafana, Prometheus, Loki, Tempo, Alloy, Phoenix

Status: accepted, 1 Dec 2026

## Context
The system has to be debuggable from its telemetry alone: one slow or wrong call should be traceable from a dashboard to its logs and its trace. It must be self-hosted, free, and fit on one small server alongside the app.

## Decision
- **OpenTelemetry** in the services for traces and metrics; JSON logs on stdout.
- **Grafana Alloy** as the single collector: receives OTLP, reads container logs from Docker, scrapes host metrics. One component instead of an OpenTelemetry Collector plus a log shipper plus node-exporter.
- **Docker socket behind a proxy.** Alloy reads container logs through a socket proxy that allows only read requests on containers and networks, on a private network that only Alloy joins (container details include other containers' environment variables). Mounting the Docker socket into Alloy directly would give anything that compromised it root on the host.
- **Prometheus** (metrics), **Loki** (logs), **Tempo** (traces), **Grafana** (dashboards and alerts). Tempo's metrics generator turns traces into per-service request, error and latency metrics and a service graph.
- **Phoenix** for LLM traces, prompt versions and eval runs.
- **Uptime Kuma** for the public status page.

Every log line, span and metric carries `call_id`; logs carry `trace_id`. `call_id` and `trace_id` are Loki structured metadata, not labels, so they don't explode the index.

## Options rejected
- **Langfuse (self-hosted)** for LLM traces: its documented minimum is ClickHouse at 8 GiB plus about 10 GiB for its other parts. Phoenix is one container and speaks OpenTelemetry.
- **Sentry / GlitchTip** for errors: errors are already in Loki and traces; a fourth store isn't worth the memory yet.
- **Hosted Grafana Cloud free tier**: would work, but self-hosting is part of the point and keeps data on our box.

## Consequences
About 1.5–2 GB of RAM for the stack, capped per container. Retention is 14 days for logs and traces, 15 days for metrics.
