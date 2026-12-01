# Core bank down

Alert `vba-corebank-down` (critical). Dashboard: [Infra, panel 9](http://localhost:3300/d/vba-infra?viewPanel=9).

## What it means
The health probe of core bank has failed for 1 minute, or the probe returns no data at all (no data counts as down here). Callers cannot get balances; calls end as `bank_down`.

## First look
- Probe: `min(probe_success{job="corebank-health"})`
- Probes by job: `probe_success`
- Scrape: `up{job=~"prometheus|alloy|loki|tempo|grafana|agent|livekit"}` (if the probe is missing but the rest is up, check the Alloy probe config)
- Restarts: `changes(namedprocess_namegroup_oldest_start_time_seconds{groupname="corebank"}[1h])`
- Logs: `{project=~"voice-banking-agent.*", service="corebank"}`

## Likely causes
1. The corebank container stopped or is restarting (out of memory, crash).
2. The database is down or refusing connections.
3. Alloy is down, so the probe has no data.
4. An injected fault.

## Fix
- `docker compose ps corebank db alloy`
- `docker compose restart corebank` (restart `db` first if it is unhealthy)
- No data but corebank is fine: `docker compose restart alloy`
- `make fault-clear` if a fault is set.
- Check memory: `docker compose logs corebank --since 10m`.

## Drill to reproduce
```
docker compose stop corebank
```
Expect Firing in about 1.5 minutes, and the Kuma "Core bank health" monitor red. Clear with `docker compose start corebank`.
