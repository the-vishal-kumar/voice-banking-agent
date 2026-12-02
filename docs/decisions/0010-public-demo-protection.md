# 10. Public-demo protection in the web process

Status: accepted, 2 Dec 2026

## Context
The demo is public, and every token starts a call that spends speech and LLM credit. Anyone can script `POST /token`, so the call page needs limits that hold when nobody is watching.

## Decision
The limits live in the web service itself, in one layer:
- **In-process, not nginx `limit_req`.** The web service runs one uvicorn process, so in-memory counts are exact, and the same code is tested locally with plain `pytest`. A second layer in nginx would be a second set of numbers to keep in step and would not run in local tests.
- **Per-IP limit.** `DEMO_TOKENS_PER_MIN_PER_IP` (6) tokens in any sliding 60 seconds. The refusal is `429` with `Retry-After` set to the seconds until the oldest token leaves the window.
- **Daily cap.** `DEMO_CALLS_PER_DAY` (100 since 2 Dec; it was 300) tokens per Asia/Kolkata day, all IPs together. The refusal is `429` with `Retry-After` set to the seconds until IST midnight.
- **Counters move only on a 200.** A refused or malformed request never uses up anyone's allowance.
- **Client IP is the last `X-Forwarded-For` entry.** In production the web port is bound to 127.0.0.1 and nginx sets the header from the real peer address, replacing what the client sent; the last entry is the one our proxy wrote, so a spoofed first entry gains nothing. A request with no header comes from the host or a container (a local browser, `make e2e`, probes). It is exempt from the per-IP limit but counts toward the daily cap, so local runs and same-instant test pairs keep working.
- **Access code (optional).** When `DEMO_ACCESS_CODE` is set, `/token` needs `{"phone": ..., "code": ...}`; a missing or wrong code is `401`. It is compared in constant time. Empty means the demo is open.
- **JSON only.** A `/token` request whose Content-Type is not `application/json` gets `415`, checked before the body is read. A cross-origin page cannot send that type without a CORS preflight, and the service answers none, so other sites cannot mint tokens from a visitor's browser. No CORS middleware is added.
- **Security headers** on every response: `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy` (microphone for this origin only), `Cross-Origin-Opener-Policy`, and `Strict-Transport-Security` only when nginx says the request came over HTTPS. The CSP stays on the HTML page.
- **Agent-side cap.** Separately, the agent ends a call at `DEMO_CALL_MAX_S` (300 seconds; 0 turns it off), with a spoken warning before the cut. The token limits bound how many calls start; this bounds how long each one can run.
- **Metrics.** `web_token_issued`, and `web_token_rejected` with `reason` in `rate_limit`, `daily_cap`, `access_code`, `unknown_caller`, `bad_request`. A request that is not JSON, or whose body is not valid, counts as `bad_request`. Prometheus stores them as `_total`.

## Consequences
- **A restart resets every counter.** That is acceptable for one process: the worst case is one extra window of calls after a restart.
- **Past one process, a shared store is needed.** Two uvicorn workers or two replicas would each count on their own, and the limits would double. Move the state to Redis before scaling out; the code marks this ceiling.
- The access code is a shared secret in `.env`, not a login. It keeps casual traffic out; it is not per-user authentication.
- The token log line carries the customer id and the room, never the caller's name or phone number.
