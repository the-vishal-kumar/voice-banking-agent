# 2. Hosted free tiers for speech and the LLM, self-hosted for everything else

Status: accepted, 1 Dec 2026

## Context
The project runs at zero cost: free tiers or self-hosted software. It shares one small CPU server with other sites.

## Options
- **Everything self-hosted** (Whisper, an open LLM, Piper). Free and private, but on a shared CPU each turn takes seconds, not hundreds of milliseconds.
- **Hosted APIs on free tiers** for the three latency-critical models (speech to text, LLM, text to speech), self-hosted for the rest. Fast, but bound by quotas and by someone else's uptime.

## Decision
Hosted free tiers for the models: Deepgram (speech, on its sign-up credit), Groq (LLM, free tier), Gemini as the LLM fallback. Self-hosted for media (LiveKit), data (Postgres), the mock bank and the whole observability stack. Self-hosted fallbacks (faster-whisper, Piper) are wired behind a circuit breaker, so a provider outage degrades quality instead of dropping calls.

## Consequences
- Quotas are a real failure mode: they get a dashboard panel, an alert, and a daily call cap on the public demo.
- A real bank would want the models in its own cloud or region (data residency); the provider layer is an interface so that swap is configuration.
