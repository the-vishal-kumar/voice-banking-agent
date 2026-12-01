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

## Fix
- Calls keep working on the fallback, so this is not urgent unless OpenAI also errors.
- Rate limit: wait, or lower traffic; check the provider console.
- Bad key: put the new key in `.env` (do not print or paste it), then `docker compose up -d agent`.
- After a provider recovers, `docker compose restart agent` clears any stuck client state.

## Drill to reproduce
```
grep -v '^GROQ_API_KEY=' .env > "$TMPDIR/vba-scratch.env"
echo 'GROQ_API_KEY=invalid' >> "$TMPDIR/vba-scratch.env"
docker compose --env-file "$TMPDIR/vba-scratch.env" up -d agent
```
Make one call. The call finishes on OpenAI, `voice_llm_fallback_total{provider="groq"}` goes above 0 and the alert fires. Never commit or print the scratch file. Restore with `rm "$TMPDIR/vba-scratch.env"; docker compose up -d agent`.
