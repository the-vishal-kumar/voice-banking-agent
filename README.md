# Vaani: a voice AI support agent for a bank

Vaani answers the phone for **Gyaan Bank**, a fictional bank: it checks who's calling, tells them their balance and recent spends, blocks a lost card, raises a dispute, reads out bill and EMI due dates, answers policy questions, and hands over to a human with a summary when it should. English, Hindi and Hinglish.

> Gyaan Bank and all its data are made up. No real bank, customer or card is involved.

**Names.** Callers meet *Vaani*. Everything on the development side uses the repo name: `voice-banking-agent` (compose project, images, containers, dashboards), or `voice_banking_agent` where a dash isn't allowed (the Python package, Postgres).

**Status (1 Dec 2026):** the seeded bank, the core-banking API, the observability stack and the first voice use case are in: call from a browser, verify by date of birth, hear the balance. Card block, disputes, Hindi and the rest come next. Progress is in [the build log](#build-log).

## What's here

```
caller (browser, WebRTC)
   │
   ▼
LiveKit ──► agent: speech to text → LLM + tools → text to speech
                        │
                        ▼  HTTPS + service token, customer-scoped
               core-banking API (FastAPI) ──► Postgres (seeded bank)
                        │
      OTLP traces + metrics, JSON logs
                        ▼
   Alloy ──► Prometheus · Loki · Tempo ──► Grafana       Phoenix (LLM traces)   Uptime Kuma
```

| Part | What it does |
|---|---|
| `src/voice_banking_agent/seed` | Builds the bank from a seed: 200 customers, ~43,000 transactions over 6 months, debit and credit cards, loans, tickets, and policy documents (fees, lost card, disputes, KYC, hours) |
| `src/voice_banking_agent/corebank` | Mock core-banking API: caller lookup, second-factor check with lockout, then a session bound to that customer and call for everything else: accounts, transactions, cards, card block, loans, tickets. Fault injection for drills |
| `src/voice_banking_agent/agent` | Vaani: the LiveKit agent, the identity state machine, the core-bank client, and the spoken templates (balances read in lakh and crore) |
| `src/voice_banking_agent/web` | The call page and the token service (port 8200) |
| `src/voice_banking_agent/telemetry.py` | JSON logs with `call_id` and `trace_id`, OpenTelemetry traces and metrics, masking of account numbers, phone numbers and dates of birth in every log line |
| `ops/` | Alloy, Prometheus, Loki, Tempo and Grafana config, and the provisioned dashboard |
| `docs/decisions/` | Why each big choice was made, and when to revisit it |
| `docs/COST.md` | What a call costs, from 100 to 1,000,000 calls a month: assumptions, prices, levers, and what a real bank adds |
| `docs/JOURNEY.md` | How it was built, step by step: what we did, decided and fixed, in order, plus a table of every path we tried and dropped and what replaced it |

## Run it

Needs Docker and [uv](https://docs.astral.sh/uv/).

```bash
make up
```

That builds the image, starts everything, and seeds the bank on first run. Then:

| | |
|---|---|
| Call page | http://localhost:8200 |
| Core-banking API docs | http://localhost:8100/docs |
| Grafana (dashboard "voice-banking-agent: overview") | http://localhost:3300 (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`) |
| Phoenix | http://localhost:6006 |
| Uptime Kuma | http://localhost:3311 |

Other commands: `make help`. Tests: `make test` (lint, then unit tests and API tests against a throwaway database).

## Make a call

Needs `DEEPGRAM_API_KEY`, `GROQ_API_KEY` and `OPENAI_API_KEY` in `.env` (OpenAI is only the fallback when Groq refuses). It also needs `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` (32+ characters): a new `.env` gets local values from `.env.example`; an older `.env` needs those two lines copied in. The call page and LiveKit refuse to start without them.

1. `make up`, then open http://localhost:8200 in Chrome or Firefox.
2. Pick a caller (Aarav Sharma is the default), press **Call Gyaan Bank** and allow the microphone.
3. Vaani greets you by first name and asks for your date of birth. Say it any way you like ("twelfth of April, nineteen ninety").
4. Ask "what's my balance?". Vaani reads it in lakh and thousand, from a fixed template.

What works today:
- Greeting by caller ID (the phone number travels in the call token, set by the server).
- Date-of-birth check against the core bank; a wrong answer says how many attempts are left, the third locks phone banking.
- Balance for every account the caller holds, joint accounts included.
- "Can I talk to a person?" at any point, even when locked: Vaani raises a handoff ticket and reads its reference.
- Anything else gets a short answer saying what Vaani can help with today.

Try **Ananya Reddy** for the locked path (say "yes" to the offer of a colleague). If you lock someone else on purpose, `make seed` resets the bank. Don't lock Aarav: the voice test calls as him.

Voice test (uses a little Deepgram, Groq and OpenAI credit): `make e2e`. It calls as Aarav, says the date of birth and asks for the balance by synthesised voice, and checks what it hears against the core bank.

If audio doesn't flow from the agent container on your machine, run the agent on the host instead: stop the container (`docker compose stop agent`) and run `make agent`.

Optional settings in `.env`: `GROQ_MODEL` (default `openai/gpt-oss-120b`), `OPENAI_MODEL` (default `gpt-4.1-mini`), `TTS_VOICE` (default `aura-2-pandora-en`).

## Demo callers

Log in as any of these with their phone number and date of birth. Each one has a story.

| Caller | Phone | Date of birth | Language | Scenario |
|---|---|---|---|---|
| Aarav Sharma | +91 50000 00001 | 12 Apr 1990 | English | Everyday: balance, recent spends |
| Priya Nair | +91 50000 00002 | 3 Sep 1994 | English | Lost her debit card: block it |
| Rohan Gupta | +91 50000 00003 | 27 Jan 1988 | Hinglish | Charged twice by Swiggy: dispute |
| Meera Iyer | +91 50000 00004 | 15 Nov 1979 | Hindi | Home loan EMI due in 3 days |
| Kabir Singh | +91 50000 00005 | 30 Jun 1992 | English | Credit card bill due in 2 days |
| Ananya Reddy | +91 50000 00006 | 8 Feb 1996 | English | Locked after 3 failed checks: needs a human |
| Vikram Joshi | +91 50000 00007 | 19 Dec 1985 | Hinglish | KYC expired |
| Fatima Khan | +91 50000 00008 | 22 Jul 1991 | Hindi | Joint account with her husband |
| Arjun Mehta | +91 50000 00009 | 5 Mar 1983 | English | Foreign card spends at 3 am he doesn't recognise |
| Sneha Das | +91 50000 00010 | 11 Oct 1998 | English | Card already blocked last week |

+91 5… isn't a mobile range in India, so none of these can belong to a real person.

## Break it on purpose

The core-banking API can be made slow or flaky at runtime, to test failover and to practise debugging from the dashboards:

```bash
make fault-slow t=transactions ms=1500   # transactions take 1.5 s
make fault-clear
```

Any fault: `PUT /admin/faults` with `{"target": "cards", "error_rate": 0.3}` (or `latency_ms`, `timeout`). The "Faults injected" panel turns red while one is active.

## Build log

- **Day 1:** seeded bank, core-banking API, observability stack, dashboard, tests, CI. Then the first voice call: browser to Vaani, date-of-birth check, balance in lakh and crore, handoff, per-turn latency metrics, and an end-to-end voice test.
