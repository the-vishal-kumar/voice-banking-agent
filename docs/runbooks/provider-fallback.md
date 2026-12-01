# Provider fallback or errors

Alert `vba-provider-fallback` (warning). Dashboard: [Providers, panel 5](http://localhost:3300/d/vba-providers?viewPanel=5).

## What it means
Either the LLM fell back from Groq to OpenAI at least once in 15 minutes, or a provider returned at least 3 non-ok responses in 10 minutes. It fires with no delay, per provider.

## First look
- Fallbacks: `sum by (provider) (increase(voice_llm_fallback_total[15m]))`
- Errors by outcome: `sum by (provider, outcome) (increase(voice_provider_requests_total{outcome!="ok"}[10m]))`
- Quota headroom: `100 * max by (provider, unit) (last_over_time(voice_provider_quota_remaining[1h])) / max by (provider, unit) (last_over_time(voice_provider_quota_limit[1h]))`
- Logs: `{service="agent"} | json | msg="provider error"`
- Traces: `{name="llm.request" && status=error}`

## Likely causes
1. Rate limit (`outcome="rate_limited"`) or quota exhausted.
2. Invalid or expired key (`outcome="auth_error"`).
3. Provider outage or timeouts.
4. Deepgram has no quota header; check its console balance.

Not counted: Groq refusing one reply because the model's tool call failed validation (an unknown tool or bad arguments). That is the model's mistake, not an outage, so it adds no error and no fallback; the agent logs `llm model error` instead (`{service="agent"} | json | msg="llm model error"`). That one reply is still served by OpenAI, and Groq is probed back. Many of these mean a prompt or tool problem, not a provider one.

## Fix
- Calls keep working on the fallback, so this is not urgent unless OpenAI also errors.
- Rate limit: wait, or lower traffic; check the provider console.
- Bad key: put the new key in `.env` (do not print or paste it), then `docker compose up -d agent`.
- After a provider recovers, `docker compose restart agent` clears any stuck client state.

## Drill to reproduce
A throwaway compose override gives only the agent an invalid Groq key (`environment` wins over `.env`; `--env-file` would not reach the agent). Nothing is copied from `.env`, so no secret is written anywhere:
```
printf 'services:\n  agent:\n    environment:\n      GROQ_API_KEY: invalid\n' > "$TMPDIR/vba-f4.yaml"
docker compose -f compose.yaml -f "$TMPDIR/vba-f4.yaml" up -d agent
```
Make one call. The call finishes on OpenAI, `voice_provider_requests_total{provider="groq",outcome="auth_error"}` and `voice_llm_fallback_total{provider="groq"}` go above 0, and the alert fires. Restore with `docker compose up -d agent`.
