# Demo call cap reached

Alert `vba-demo-cap` (warning). Dashboard: [Calls, Banking row, Demo tokens (panel 115)](http://localhost:3300/d/vba-calls?viewPanel=115).

## What it means
The web service refused at least one token request in the last 10 minutes because the daily demo call cap (`DEMO_CALLS_PER_DAY`, default 100 per Asia/Kolkata day, all visitors together) was used up. Those visitors cannot start a call until the day rolls over or the cap is raised. It fires with no delay, and stays quiet when there is no data.

## First look
- Rejections by reason: `sum by (reason) (increase(web_token_rejected_total[1h]))`. This alert is only `reason="daily_cap"`.
- Cap hits: `sum(increase(web_token_rejected_total{reason="daily_cap"}[10m]))`
- Issued today: `sum(increase(web_token_issued_total[1d]))`. Compare with `DEMO_CALLS_PER_DAY` in `.env`.
- Is it one source: the Calls dashboard, Banking row, Demo tokens panel shows issued and rejected by reason. A matching jump in `rate_limit` rejections means a single visitor or script.
- The web logs no line per rejection; the counter is the record: `sum by (reason) (increase(web_token_rejected_total[1d]))`. Issued tokens are logged as `token issued` with `customer_id` and `room` only: `{service="web"} | json | msg="token issued"`.
- Real calls started: `sum(increase(voice_calls_total[1d]))` should be close to the tokens issued. Far fewer calls than tokens means tokens are being requested and not used.

The agent's own five-minute call cap is a different limit. It shows as `voice_call_ends_total{reason="demo_cap"}`.

## Likely causes
1. Real demand: the cap was sized too small for the day (a launch, a shared link).
2. Abuse: a script requesting tokens in a loop (look for `rate_limit` rejections too).
3. A drill left the cap at a low value (check `DEMO_CALLS_PER_DAY` in `.env`).
4. The counter is wrong after a restart: counters live in the web process and reset to zero when it restarts, so a restart can only lower the issued count, not raise it.

## Fix
- Real demand: raise `DEMO_CALLS_PER_DAY` in `.env`, then `docker compose up -d web` to recreate the service. The new value applies at once. Mind the provider quotas first (Calls and Providers dashboards).
- Abuse: set `DEMO_ACCESS_CODE` in `.env` and recreate `web` the same way, so a token needs the code.
- A low value left over from a drill: restore it to the normal value and recreate `web`.
- Otherwise do nothing: the cap clears itself at midnight India time, and the alert clears 10 minutes after the last refusal.

## Drill to reproduce
1. In `.env` set `DEMO_CALLS_PER_DAY=1`, then recreate the web service: `docker compose up -d web`. This restart also zeroes the web counters.
2. Request two tokens:
```
curl -s -X POST localhost:8200/token -H 'content-type: application/json' -d '{"phone":"+915000000001"}'
curl -s -X POST localhost:8200/token -H 'content-type: application/json' -d '{"phone":"+915000000001"}'
```
3. The first call is issued; the second is refused with 429. Expect `web_token_rejected_total{reason="daily_cap"}` to go to 1, the Demo tokens panel to show `rejected: daily_cap`, and the alert to go Firing within about a minute.
4. Restore the normal `DEMO_CALLS_PER_DAY` in `.env` and recreate `web` again. The alert clears about 10 minutes after the refusal leaves the window. Never print or commit tokens or keys when drilling.
