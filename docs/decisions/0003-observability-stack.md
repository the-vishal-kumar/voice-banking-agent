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

Every log line and span carries `call_id`; logs carry `trace_id`. Metrics deliberately carry no per-call label (it would blow the series cap); a call's numbers are found through its logs and trace. `call_id` and `trace_id` are Loki structured metadata, not labels, so they don't explode the index.

## Options rejected
- **Langfuse (self-hosted)** for LLM traces: its documented minimum is ClickHouse at 8 GiB plus about 10 GiB for its other parts. Phoenix is one container and speaks OpenTelemetry.
- **Sentry / GlitchTip** for errors: errors are already in Loki and traces; a fourth store isn't worth the memory yet.
- **Hosted Grafana Cloud free tier**: would work, but self-hosting is part of the point and keeps data on our box.

## Consequences
The server is an 8 GB box, resized from 4 GB: 1.3 times the measured peaks of the whole stack came to about 4.2 GB, above the old 3.8 GB cap. Memory limits are capped at 6656 MiB (6.5 GiB) in total, which leaves the rest for the host, nginx, the Docker daemon and the page cache. This feature's limits add up to 5536 MiB, and 1120 MiB is kept back. The banking phase did not need it (its policy search is BM25 in the agent process, about 0 MiB; see [decision 7](0007-faq-lexical-retrieval.md)), so it is kept for a later Hindi voice (Deepgram Flux) or a self-hosted speech fallback; whichever service takes it gets its limit raised out of that reserve. Each limit is at least 1.3 times its measured peak: agent 1408m (two warm processes; peaked at 963 MiB), db 128m, corebank 128m, web 128m, LiveKit 160m (128m until 2 Dec: it peaked at 100.6 MiB after the banking voice runs), socket proxy 64m, Alloy 320m, Prometheus 512m, Loki 448m, Tempo 768m, Grafana 640m (unused bundled plugins disabled; 128 MiB moved from the agent on 2 Dec), Phoenix 576m, Uptime Kuma 256m. Tempo and Prometheus are about twice their measured peaks because they were still growing when they hit their old caps, so those peaks were floors, not the real tops. The Go services get a `GOMEMLIMIT` under their limit so they collect garbage before the kernel kills them: Grafana 256MiB, Tempo 448MiB, Loki 256MiB, Alloy 200MiB, LiveKit 100MiB (each under limit ÷ 1.3, so a Go heap can't grow into the headroom) (Prometheus v3 sets its own). Container logs rotate at 3 × 10 MB per service.

Retention: logs, traces, metrics (or 1 GB, whichever comes first) and Phoenix all 14 days.

Agent metrics are Prometheus files shared by the agent's job processes (one process per call) and scraped from the worker, not OTLP: each process exporting its own cumulative counters under one series made calls overwrite each other. Per-container memory and CPU come from Alloy's process exporter, not cAdvisor (see JOURNEY).
