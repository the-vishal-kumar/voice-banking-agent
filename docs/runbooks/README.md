# Runbooks

One page per alert. Each has the same headings: What it means, First look, Likely causes, Fix, Drill to reproduce. Grafana is at `http://localhost:3300` locally; dashboard links below use the path `/d/<uid>`.

| Alert | Page | Dashboard |
|---|---|---|
| Turn latency p95 high | [turn-latency.md](turn-latency.md) | `/d/vba-latency` |
| HTTP error rate high | [error-rate.md](error-rate.md) | `/d/vba-corebank` |
| Provider fallback or errors | [provider-fallback.md](provider-fallback.md) | `/d/vba-providers` |
| Auth lock spike | [auth-locks.md](auth-locks.md) | `/d/vba-calls` |
| Core bank down | [corebank-down.md](corebank-down.md) | `/d/vba-infra` |
| Host memory low | [host-memory.md](host-memory.md) | `/d/vba-infra` |
| Host disk low | [host-disk.md](host-disk.md) | `/d/vba-infra` |
| LiveKit down | [livekit-down.md](livekit-down.md) | `/d/vba-livekit` |
| Certificate expires soon | [cert-expiry.md](cert-expiry.md) | `/d/vba-infra` |
| Injection attempts spike | [injection-spike.md](injection-spike.md) | `/d/vba-calls` |
| Demo call cap reached | [demo-cap.md](demo-cap.md) | `/d/vba-calls` |

## Debugging path

1. The alert (email, or Grafana, Alerting) names the runbook and links to a panel. The panel shows when and how much.
2. Dashboard Calls, row **Recent calls**, or the panel's "Logs for this window" link, narrows it to one `call_id`.
3. Logs for that `call_id`: `{project=~"voice-banking-agent.*"} | call_id="<id>"`. Each line carries a `trace_id`.
4. Open the trace in Tempo: the spans run `voice.call`, then `voice.turn`, `llm.request` and `corebank.*`, down to the core bank server span and the database spans.
5. For an LLM cause, open the same call in Phoenix (`http://localhost:6006`): model, tokens and latency, with no message content.

## Drills

`make fault-slow t=<target> ms=<n>`, `make fault-traffic` and `make fault-clear` inject and remove core bank faults. Each page's last section says which drill fires its alert. Never print or commit keys when drilling.
