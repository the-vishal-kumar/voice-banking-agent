# LiveKit down

Alert `vba-livekit-down` (critical). Dashboard: [LiveKit, panel 2](http://localhost:3300/d/vba-livekit?viewPanel=2).

## What it means
The LiveKit signalling probe or its metrics scrape is down for 2 minutes, or both have no data. If only one of the two is missing, nothing fires, so look at both below. Callers cannot join a room.

## First look
Check each side on its own, since the alert query merges them:
- Signalling probe: `probe_success{job="livekit-signal"}`
- Server scrape: `up{job="livekit"}`
- Merged (what the rule sees): `min(probe_success{job="livekit-signal"} or up{job="livekit"})`
- Logs: `{service="livekit"}`
- Rooms right now: `sum(livekit_room_total)`

## Likely causes
1. The livekit container stopped or crashed.
2. Probe down but scrape up: signalling port or TLS proxy problem.
3. Scrape down but probe up: LiveKit itself is probably fine; the metrics path is not. In production that path is nginx's bridge on 172.30.0.1:6789 (`voice-banking-agent-metrics.conf`, needs `net.ipv4.ip_nonlocal_bind=1`), the ufw rule for 172.30.0.10, and Alloy's fixed address; locally `LIVEKIT_METRICS_ADDR`. To stop scraping instead, set `LIVEKIT_METRICS_ADDR=` empty and `docker compose up -d alloy`.
4. Alloy is down, so both have no data.

## Fix
1. `docker compose ps -a livekit alloy agent`
2. Bring LiveKit back: `docker compose restart livekit` (or `docker compose start livekit` if it was stopped).
3. Locally, always follow with `docker compose restart agent`, then check `docker compose logs agent --since 1m | grep "registered worker"`. The agent shares LiveKit's network, so a new LiveKit container leaves it on a dead one. It gives up after 16 reconnects, about 2 min 15 s after the outage began, and Docker restarts it: if LiveKit is back by then it rejoins on its own (measured: a 60 s outage, registered again 76 s after LiveKit returned); if LiveKit is still down, the restart fails and the agent stays `exited` until step 3 (measured: a 3.5 min outage).
4. Production: the agent has its own network and reaches LiveKit through nginx, so a new LiveKit container doesn't strand it (not drilled there). Still check: if `docker compose ps agent` shows it exited, or its log has no `registered worker` since LiveKit came back, `docker compose restart agent`. Check the nginx site and the certificate for the `lk.` host (cert-expiry.md).
5. Both probe and scrape missing: `docker compose restart alloy`.
6. Make a test call (`make e2e` locally) before closing the incident.

## Drill to reproduce
```
docker compose stop livekit
```
Expect Firing in about 2.5-3 minutes (2 min 47 s measured), up=0 on the LiveKit dashboard and the Kuma signalling monitor red. Clear with Fix steps 2, 3 and 6.
