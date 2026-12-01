# HTTP error rate high

Alert `vba-error-rate` (critical). Dashboard: [Core bank, panel 2](http://localhost:3300/d/vba-corebank?viewPanel=2).

## What it means
More than 5 percent of requests to core bank and web return 5xx, for 3 minutes, while traffic is above 0.02 requests per second. Quiet periods never fire this.

## First look
- Ratio: `sum(rate(http_server_request_duration_seconds_count{job=~"corebank|web",http_response_status_code=~"5.."}[5m])) / clamp_min(sum(rate(http_server_request_duration_seconds_count{job=~"corebank|web"}[5m])), 1e-9)`
- Which service: `sum by (job) (rate(http_server_request_duration_seconds_count{job=~"corebank|web",http_response_status_code=~"5.."}[5m]))`
- Probe: `min(probe_success{job="corebank-health"})`
- Logs: `{project=~"voice-banking-agent.*", service="corebank"} |= "error"`
- Traces: `{name="voice.call" && status=error}`

## Likely causes
1. Fault injection left on (`error_rate` in `/admin/faults`).
2. Database down or restarting (`db` container, corebank health failing).
3. A bad deploy: errors start right at a restart.
4. Dependency of web (core bank) failing, so web returns 502/500.

## Fix
- `make fault-clear`
- `docker compose ps` then `docker compose restart corebank` (or `web`)
- Database: `docker compose restart db`, then corebank.
- Calls during the outage ended as `bank_down`; nothing to repair afterwards.

## Drill to reproduce
```
curl -s -X PUT localhost:8100/admin/faults -H "Authorization: Bearer $(grep ^ADMIN_TOKEN .env | cut -d= -f2)" \
  -H 'content-type: application/json' -d '{"target":"*","error_rate":1}'
make fault-traffic   # 30 requests/min to /v1/customers/lookup for 5 minutes
```
Expect Firing after about 3 minutes and the 5xx panel to rise. Clear with `make fault-clear`.
