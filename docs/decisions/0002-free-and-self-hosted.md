# 2. Hosted free tiers for speech and the LLM, self-hosted for everything else

Status: accepted, 1 Dec 2026

## Context
The project runs at zero new cash cost: free tiers, self-hosted software, and accounts that already exist (the domain, an OpenAI key used only as a fallback, and prepaid Vultr credit that pays for the server). It runs on one CPU server, $40 a month from that credit since 2 Dec (see [0005](0005-hosting-and-capacity.md)).

## Options
- **Everything self-hosted** (Whisper, an open LLM, Piper). Free and private, but on a shared CPU each turn takes seconds, not hundreds of milliseconds.
- **Hosted APIs on free tiers** for the three latency-critical models (speech to text, LLM, text to speech), self-hosted for the rest. Fast, but bound by quotas and by someone else's uptime.

## Decision
Hosted free tiers for the models: Deepgram (speech, on its sign-up credit), Groq (LLM, free tier), and OpenAI as the LLM fallback on an existing prepaid key. Gemini's free tier was the first choice for the fallback but was cut to as low as 20 requests a day on some models in 2026; a paid key that's only called when Groq refuses costs well under $1 for the MVP and can't fail mid-demo on a quota. Self-hosted for media (LiveKit), data (Postgres), the mock bank and the whole observability stack. The LLM fallback is wired (Groq first, OpenAI behind it). Self-hosted speech fallbacks (faster-whisper, Piper) are planned behind a circuit breaker, so a provider outage would degrade quality instead of dropping calls; as of 2 Dec, speech in both directions is Deepgram only.

## Consequences
- Quotas are a real failure mode: they get a dashboard panel and an alert. A daily call cap, a per-address rate limit and a 5-minute call cap on the public demo are built (2 Dec, [decision 10](0010-public-demo-protection.md)).
- A real bank would want the models in its own cloud or region (data residency); today Deepgram, the Groq base URL and OpenAI are wired in `agent/main.py` and only model names and the voice come from the environment, so a swap is a small code change; making the providers configuration is planned.

## Revised 2 Dec 2026
- **Provider choice for the fallback, and the cap (decided by Vishal).** The daily demo cap is now 100 calls. The OpenAI fallback is now `gpt-6-luna` (was `gpt-4.1-mini`): about a quarter of the cost at about the same speed, called with reasoning off so it can call tools. With it answering every call, the worst month is about $1.74 of LLM cash (COST.md section 3). It declines another bank's loan rate as off-topic where the eval expected a policy search; the orchestrator accepted that as safe, since nothing is made up, and widened the eval's E12 check to allow it while still failing on any number spoken. Its price comes from third-party pages; OpenAI's own page could not be confirmed.
- **The free Groq key runs out before the demo cap does.** QA measured its daily limit: 200,000 tokens on `openai/gpt-oss-120b`, about 150–180 requests or 30–36 calls. The demo allows 100 calls a day (decided by Vishal on 2 Dec; it was 300), so on a busy day the OpenAI fallback, `gpt-6-luna`, answers most LLM requests. That is what the fallback is for. The worst month at the cap, with Luna answering everything, is about $1.74 of LLM cash (COST.md section 3). Paying for Groq's Developer tier was the other option and was not taken.
- **Aura-2 has no Hindi voice.** Its voices are English, Spanish, German, French, Dutch, Italian and Japanese. Replies stay in English (see [0009](0009-language-scope.md)).
- **The Flux option.** Deepgram's newer Flux text to speech has `-hi` voices. We haven't measured its first-byte latency, and it would be a new speech path to build and test. We keep it as the way to Hindi replies, with the self-hosted fallback, and don't use it now.
