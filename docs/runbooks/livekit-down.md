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
3. Scrape down but probe up: metrics port or Alloy scrape config (`LIVEKIT_METRICS_ADDR`).
4. Alloy is down, so both have no data.

## Fix
- `docker compose ps livekit alloy`
- `docker compose restart livekit`, then `docker compose restart agent` (the agent shares livekit's network).
- Both missing: `docker compose restart alloy`.
- Production: check the nginx and certificate for `lk.` host (cert-expiry.md).

## Drill to reproduce
```
docker compose stop livekit
```
Expect Firing in about 2.5 minutes, up=0 on the LiveKit dashboard and the Kuma signalling monitor red. Clear with `docker compose start livekit` then `docker compose restart agent`.
