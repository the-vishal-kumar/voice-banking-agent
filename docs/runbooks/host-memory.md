# Host memory low

Alert `vba-host-memory` (critical). Dashboard: [Infra, panel 2](http://localhost:3300/d/vba-infra?viewPanel=2).

## What it means
Available memory is under 10 percent of the host total for 5 minutes. The 8 GB box has swap, so it will slow down before anything is killed. No data also fires.

## First look
- Ratio: `node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes`
- Swap used: `node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes`
- By service: `sum by (groupname) (namedprocess_namegroup_memory_bytes{memtype="resident"})`
- OOM kills: `increase(node_vmstat_oom_kill[1h])`
- Restarts: `changes(namedprocess_namegroup_oldest_start_time_seconds[1h])`

## Likely causes
1. One service growing (agent after many calls, Phoenix, Tempo, Loki).
2. Too many concurrent calls for the box.
3. Build cache or a second stack running on the same host.
4. The metrics exporter is down (no data), so check `up{job="integrations/unix"}`.

## Fix
- Find the biggest group in the by-service query, then `docker compose restart <svc>`.
- Free space for builds: `make prune`.
- If it keeps happening, raise the box size or lower the service limits in `compose.yaml`.
- Never restart `db` first; restart the app services.

## Drill to reproduce
Fire it with a preview instead of starving the host: in Grafana, Alerting, open `vba-host-memory`, copy it to a temporary rule (or use rule preview) and set the threshold to `< 0.99`. It evaluates Firing. Delete the copy afterwards. Optional OOM drill: run a throwaway container with `--memory 16m` that allocates memory, and watch `node_vmstat_oom_kill`.
