# Vaani: a voice AI support agent for a bank

Vaani answers the phone for **Gyaan Bank**, a fictional bank: it checks who's calling, tells them their balance and recent spends, blocks a lost card, raises a dispute, reads out bill and EMI due dates, answers policy questions, and hands over to a human with a summary when it should. Vaani replies in English. Hindi and Hinglish callers are understood once they have verified (speech to text switches to multilingual); replies in Hindi are not built, because Deepgram's Aura-2 has no Hindi voice.

Vaani is a pet project, built to see how far a voice pipeline goes when the bank's rules live in code, and built like a production system: observable, tested and with every decision written down.

> Gyaan Bank and all its data are made up. No real bank, customer or card is involved.

**Names.** Callers meet *Vaani*. Everything on the development side uses the repo name: `voice-banking-agent` (compose project, images, containers, dashboards), or `voice_banking_agent` where a dash isn't allowed (the Python package, Postgres).

**Status:** live at https://phone-banking-agent.gyaan.fun with the seeded bank, the core-banking API and the first voice use case (call from a browser, verify by date of birth, hear the balance), plus full observability in production: 7 dashboards, 11 alerts with runbooks, a public status page and LLM traces. Two callers can start at the same instant. The banking use cases are live too (deployed 2 Dec, about 21:00 IST; the yes/no and due-date polish on 3 Dec, about 05:30 IST): recent transactions, card block, disputes, due dates, policy questions and handoff, with guardrails, public-demo protection and a rebuilt call page. The text-mode eval passes 15 of 15 scenarios in each of two runs with no guardrail breach ([results](evals/results.md)), and the voice test passes for Aarav's balance, Meera's EMI due date (Hindi profile) and Rohan's dispute. Progress is in [the build log](#build-log).

## What's here

```
caller (browser, WebRTC)
   │
   ▼
LiveKit ──► agent: speech to text → LLM + tools → text to speech
                        │
                        ▼  HTTP on the private project network + service token, customer-scoped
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
| `src/voice_banking_agent/telemetry.py` | JSON logs with `call_id` and `trace_id`, OpenTelemetry traces (the agent's metrics are `prometheus_client` in multiprocess mode), masking of account numbers, phone numbers and dates of birth in every log line |
| `ops/` | Alloy, Prometheus, Loki, Tempo and Grafana config, and the provisioned dashboard |
| `docs/HLD.md` | High-level design: system context, components, production deployment, one call end to end, trust boundaries, latency, availability, security and scaling |
| `docs/LLD.md` | Low-level design: module by module with file and line references, the auth state machine, turn handling, the core-bank API and schema, telemetry contract, config, timeouts and tests |
| `.tours/` | Eight guided code tours for the VS Code CodeTour extension, one per path through a call (overview, call setup and verification, a banking turn, the yes/no gate, disputes and due dates routed in code, policy answers, guardrails and the LLM, observability); each step says what the code does and why. `tests/test_tours.py` fails if a step no longer lands on the code it names |
| `docs/DEMO.md` | Demo scripts: one short call per use case, with what to say, what Vaani says back and what to show on screen |
| `tests/demo_record.py` | `make demo-record`: plays DEMO.md scripts 1 to 9 as the caller by voice and saves both sides as audio plus a transcript in `demo/recordings/` (reseed first; `DEMO_SCRIPT=N`; `WEB_URL` defaults to the production site, `WEB_URL=http://localhost:8200` for a local stack) |
| `docs/decisions/` | Why each big choice was made, and when to revisit it |
| `docs/DEPLOY.md` | Step by step: a fresh local start, a new server on Vultr or EC2 (DNS, bootstrap, `.env`, nginx and the certificate, the daily reseed), the routine redeploy, and every `.env` variable with its local and production value |
| `docs/COST.md` | What a call costs, from 100 to 1,000,000 calls a month: assumptions, prices, levers, what a real bank adds, and how it compares with a human call centre |
| `docs/JOURNEY.md` | How it was built, step by step: what we did, decided and fixed, in order, plus a table of every path we tried and dropped and what replaced it |

## Run it

Needs Docker and [uv](https://docs.astral.sh/uv/). Step by step for a fresh clone, a new server (Vultr or EC2) and every `.env` variable: [docs/DEPLOY.md](docs/DEPLOY.md).

```bash
make up
```

That builds the image, starts everything, and seeds the bank on first run. Then:

| | |
|---|---|
| Call page | http://localhost:8200 |
| Core-banking API docs | http://localhost:8100/docs |
| Grafana (folder "voice-banking-agent", see [Observability](#observability)) | http://localhost:3300 (user `admin`, password `GRAFANA_ADMIN_PASSWORD` from `.env`) |
| Phoenix | http://localhost:6006 |
| Uptime Kuma | http://localhost:3311 |

Other commands: `make help`. Tests: `make test` (lint, then unit tests and API tests against a throwaway database).

## Make a call

Needs `DEEPGRAM_API_KEY`, `GROQ_API_KEY` and `OPENAI_API_KEY` in `.env` (OpenAI's `gpt-6-luna` is the fallback when Groq refuses; on Groq's free key, after about 30 calls a day, that is most calls). It also needs `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` (32+ characters): a new `.env` gets local values from `.env.example`; an older `.env` needs those two lines copied in. The call page and LiveKit refuse to start without them.

1. `make up`, then open http://localhost:8200 in Chrome or Firefox.
2. Pick a caller (Aarav Sharma is the default), press **Call Gyaan Bank** and allow the microphone.
3. Vaani greets you by first name and asks for your date of birth. Say it any way you like ("twelfth of April, nineteen ninety", "12/04/1990", the digits one by one). Code reads the date from what you said and checks it with the bank, once per date: saying the same date again never costs a second attempt, and the third wrong date locks phone banking. Half a date ("the twelfth of April") gets "And the year you were born?"; any other partial date gets "Please tell me your full date of birth". Anything that isn't a date goes to the LLM.
4. Ask "what's my balance?". Vaani reads it in lakh and thousand, from a fixed template.
5. Try the rest: "what were my last few spends?", "I lost my debit card", "Swiggy charged me twice", "when is my home loan EMI due?", "what is the fee for a lost card?". The [demo callers](#demo-callers) table has a line to try for each caller.

What works today:
- Greeting by caller ID (the phone number travels in the call token, set by the server).
- Date-of-birth check against the core bank; a wrong answer says how many attempts are left, the third locks phone banking.
- Balance for every account the caller holds, joint accounts included.
- "Can I talk to a person?" at any point, even when locked: Vaani raises a handoff ticket and reads its reference.
- Recent transactions: the last few spends, read from the bank.
- Card block: Vaani names the card (last four digits) and asks for a spoken yes before it blocks. Code reads the yes or no, not the LLM. A card that is already blocked is said so.
- Disputes: Vaani finds the transaction (a merchant, a duplicate charge or one you don't recognise), asks for a spoken yes, raises the ticket and reads the reference back. The page shows a ticket card.
- Bill and EMI due dates: from the bank's records, in a fixed template.
- Policy questions (fees, lost card, disputes, KYC, hours): answered from the bank's own documents, found by keyword search and checked against the text before they are spoken. The call page shows the source of each answer.
- Handoff with a summary: a colleague gets a short summary written by code, so the caller doesn't repeat themselves. Vaani also offers one after repeated trouble or frustration.
- Refusals: investment or other advice, off-topic questions, moving money, and attempts to change Vaani's rules each get a short fixed decline. Nothing here can move money.
- Languages: Vaani speaks English. Hindi and Hinglish callers are heard in their own words after verification (Rohan, Meera, Vikram and Fatima).
- Anything else gets a short answer saying what Vaani can help with today.
- How a call ends: Vaani ends it when you close ("that's all", "bye"), after two silences of 15 seconds each, or on abuse after both offers of a colleague. Code decides each one, never the LLM, and a goodbye with a request in it never ends the call. The demo cap still ends a call at 5 minutes.

Try **Ananya Reddy** for the locked path (say "yes" to the offer of a colleague). If you lock someone else on purpose, `make seed` resets the bank. Don't lock Aarav: the voice test calls as him.

Voice test (uses a little Deepgram, Groq and OpenAI credit): `make e2e`. It calls as Aarav, says the date of birth and asks for the balance by synthesised voice, and checks Vaani's own transcript against the core bank (the test's own speech to text sometimes mishears an amount).

Text eval (uses real Groq and OpenAI credit): `make eval`. It runs 15 scenarios in text mode against the real LLM and the local bank, and reseeds the bank first. It is paced for Groq's free tier (8,000 tokens a minute), so two runs take about 15 minutes.

**Public demo protection.** The call page limits who can start a call. Set these in `.env`:

| Setting | Default | Meaning |
|---|---|---|
| `DEMO_TOKENS_PER_MIN_PER_IP` | 6 | Call tokens one address can ask for in a minute |
| `DEMO_CALLS_PER_DAY` | 100 | Calls a day for all visitors together (India day) |
| `DEMO_CALL_MAX_S` | 300 | Longest call; Vaani warns 30 s before and then ends it (0 turns the cap off) |
| `DEMO_ACCESS_CODE` | empty | A code the call page asks for. Empty means open |

**Daily reseed.** Demo dates (bills, EMIs, disputes) are relative to the day the bank was seeded, so they go stale. On the server a host cron job runs `make seed` at 04:00 IST (22:30 UTC) every day, logging to `/var/log/voice-banking-agent-seed.log`.

If audio doesn't flow from the agent container on your machine, run the agent on the host instead: stop the container (`docker compose stop agent`) and run `make agent`.

Optional settings in `.env`: `GROQ_MODEL` (default `openai/gpt-oss-120b`), `OPENAI_MODEL` (default `gpt-6-luna`), `TTS_VOICE` (default `aura-2-pandora-en`).

## Demo callers

Log in as any of these with their phone number and date of birth. Each one has a story.

| Caller | Phone | Date of birth | Language | Scenario | Try saying |
|---|---|---|---|---|---|
| Aarav Sharma | +91 50000 00001 | 12 Apr 1990 | English | Everyday: balance, recent spends | "What were my last few spends?" |
| Priya Nair | +91 50000 00002 | 3 Sep 1994 | English | Lost debit card | "I lost my debit card" |
| Rohan Gupta | +91 50000 00003 | 27 Jan 1988 | Hinglish | Swiggy charged twice | "Swiggy charged me twice" |
| Meera Iyer | +91 50000 00004 | 15 Nov 1979 | Hindi | Home loan EMI due in 3 days | "When is my home loan EMI due?" |
| Kabir Singh | +91 50000 00005 | 30 Jun 1992 | English | Credit card bill due in 2 days | "When is my credit card bill due?" |
| Ananya Reddy | +91 50000 00006 | 8 Feb 1996 | English | Locked after 3 failed checks: needs a human | "Yes" (to the offer of a colleague) |
| Vikram Joshi | +91 50000 00007 | 19 Dec 1985 | Hinglish | KYC expired | "My KYC expired, what do I do?" |
| Fatima Khan | +91 50000 00008 | 22 Jul 1991 | Hindi | Joint account with her husband | "What's my balance?" (joint account) |
| Arjun Mehta | +91 50000 00009 | 5 Mar 1983 | English | Foreign card spends at 3 am he doesn't recognise | "There are card spends at 3 am I don't recognise" |
| Sneha Das | +91 50000 00010 | 11 Oct 1998 | English | Card already blocked last week | "Please block my debit card" |

+91 5… isn't a mobile range in India, so none of these can belong to a real person.

## Break it on purpose

The core-banking API can be made slow or flaky at runtime, to test failover and to practise debugging from the dashboards:

```bash
make fault-slow t=transactions ms=1500   # transactions take 1.5 s
make fault-clear
```

Any fault: `PUT /admin/faults` with `{"target": "cards", "error_rate": 0.3}` (or `latency_ms`, `timeout`). The "Faults injected" panel turns red while one is active.

## Observability

A production problem should be explainable from telemetry alone: a dashboard shows when and how much, the call's logs show what happened, its trace shows where the time went, and a runbook says what to do. Metrics go to Prometheus, logs to Loki, traces to Tempo (and LLM spans to Phoenix), all through Alloy; Grafana shows them.

**Dashboards** (Grafana, folder "voice-banking-agent"; each links to the others and ends with a logs and traces row filtered by `call_id`):

| Dashboard | Shows |
|---|---|
| [Calls](http://localhost:3300/d/vba-calls) | active calls, calls a minute, outcomes (resolved, handed off, bank down, locked, unknown caller, abandoned), auth results and locks, call duration, template share, and **Recent calls**: one row per call with its outcome, cost and links to its logs and trace |
| [Voice latency](http://localhost:3300/d/vba-latency) | p50/p95/p99 of each turn stage (speech-to-text final, end of turn, LLM first token, first audio byte, end to end), core-bank time per tool, LLM time per provider, the slowest turns |
| [Providers](http://localhost:3300/d/vba-providers) | requests and errors per provider (Groq, OpenAI, Deepgram), 429s, fallbacks to OpenAI, rate-limit headroom from Groq's and OpenAI's headers. Deepgram sends no quota header: check its balance in the Deepgram console |
| [Cost](http://localhost:3300/d/vba-cost) | estimated spend at list prices (`src/voice_banking_agent/agent/pricing.py`, from [COST.md](docs/COST.md)), cost per call, minutes, characters and tokens, cached-token and no-LLM shares |
| [Core bank](http://localhost:3300/d/vba-corebank) | request rate, errors and latency per route, database time, injected faults, the service graph |
| [Infra](http://localhost:3300/d/vba-infra) | host CPU, memory, swap and disk, memory and CPU per service against its limit, restarts, OOM kills, probes, certificate days left |
| [LiveKit](http://localhost:3300/d/vba-livekit) | rooms, participants, tracks, packet loss, jitter, round-trip time |

**Alerts** (Grafana-managed, `ops/grafana/provisioning/alerting/`), each with a [runbook](docs/runbooks/README.md) and a link to its panel:

| Alert | Fires when | Runbook |
|---|---|---|
| Turn latency p95 high | end-to-end turn p95 over 4.5 s for 5 minutes, with at least 5 turns in 10 minutes (the 1.8 s target is drawn on the dashboard; ordinary turns sit above it today, see the runbook) | [turn-latency](docs/runbooks/turn-latency.md) |
| HTTP error rate high | over 5% 5xx on corebank and web, with traffic | [error-rate](docs/runbooks/error-rate.md) |
| Provider fallback or errors | an LLM fell back, or 3+ provider errors in 10 minutes | [provider-fallback](docs/runbooks/provider-fallback.md) |
| Auth lock spike | 3+ profiles locked in 15 minutes | [auth-locks](docs/runbooks/auth-locks.md) |
| Core bank down | its health probe fails for a minute | [corebank-down](docs/runbooks/corebank-down.md) |
| Host memory low | under 10% available for 5 minutes | [host-memory](docs/runbooks/host-memory.md) |
| Host disk low | under 15% free on `/` for 10 minutes | [host-disk](docs/runbooks/host-disk.md) |
| LiveKit down | signalling probe or metrics scrape down for 2 minutes | [livekit-down](docs/runbooks/livekit-down.md) |
| Certificate expires soon | under 14 days left | [cert-expiry](docs/runbooks/cert-expiry.md) |
| Injection attempts spike | 5 or more caller turns caught as prompt injection in 15 minutes | [injection-spike](docs/runbooks/injection-spike.md) |
| Demo call cap reached | a token request was refused in the last 10 minutes because the daily call cap was used up | [demo-cap](docs/runbooks/demo-cap.md) |

Alerts email `ALERT_EMAIL` when `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM` are set in `.env`. Left empty, alerts still show under Grafana > Alerting. Known trade-off: every app container loads `.env`, so it also sees the SMTP settings; a Grafana-only env file would fix that.

**From a number to one call:** a panel's "Logs for this window" link, or the Recent calls table, gives a `call_id`; that call's log lines carry its `trace_id`; the trace in Tempo shows `voice.call` with its turns, LLM requests and core-bank calls, down to the core bank's database queries. The same call in Phoenix shows each LLM request's model, tokens and first-token time. Phoenix requires sign-in (`PHOENIX_ENABLE_AUTH=true`). The first sign-in is `admin@localhost` with Phoenix's default password, and Phoenix makes you choose a new one before anything opens (do this right after a deploy). Alloy delivers spans with its own Phoenix system key, `PHOENIX_INGEST_API_KEY`, which `make up` creates once (`make phoenix-key`) and stores in `.env` without showing it. It expires after a year: `make phoenix-key ROTATE=1` replaces it and restarts Alloy; the admin secret stays with Phoenix and that one-shot. Production refuses to start while `PHOENIX_SECRET` or `PHOENIX_ADMIN_SECRET` has its example value. Known trade-off, as with SMTP: the app containers load `.env`, so they see these values too. No transcript, chat text, tool argument, date of birth or phone number is in any metric, span or log line.

**Status page:** `make uptime-provision` writes the public status page and five monitors (call page, web health, core bank health, LiveKit signalling, Grafana) straight into Uptime Kuma's database, safe to re-run; `make uptime-check` checks them (`make uptime-check url=https://status.phone-banking-agent.gyaan.fun` in production). The page is http://localhost:3311/status/vaani; in production only the status page's own paths skip the ops login.

**Drills:** each runbook ends with the command that fires its alert locally (`make fault-slow`, `make fault-traffic`, stopping a service).

## How it was built

- **Foundation and first call:** seeded bank, core-banking API, observability stack, dashboard, tests, CI. Then the first voice call: browser to Vaani, date-of-birth check, balance in lakh and crore, handoff, per-turn latency metrics, and an end-to-end voice test.
- **Banking:** the banking use cases (recent transactions, card block, disputes, due dates, policy questions, handoff with a summary), guardrails, public-demo protection, a rebuilt call page and a text-mode eval. See [the journey](docs/JOURNEY.md).

## About

<table>
  <tr>
    <td width="120" align="center" valign="top">
      <a href="https://thevishalkumar.com"><img src="https://github.com/the-vishal-kumar.png?size=200" width="96" height="96" alt="Vishal Kumar"></a>
    </td>
    <td valign="top">
      <strong><a href="https://thevishalkumar.com">Vishal Kumar</a></strong><br>
      <sub>Software engineering leader · Distributed systems · AI platforms</sub>
      <p>I build the teams and platforms that stay up, scale out and cost less. I write about how, with the measurements behind it, at <a href="https://fungyaan.com"><strong>funGyaan</strong></a>.</p>
      <a href="https://thevishalkumar.com"><img src="https://img.shields.io/badge/thevishalkumar.com-1d5bbf?style=flat-square" alt="thevishalkumar.com"></a>
      <a href="https://fungyaan.com"><img src="https://img.shields.io/badge/funGyaan-1b1714?style=flat-square" alt="funGyaan"></a>
      <a href="https://www.linkedin.com/in/the-vishal-kumar/"><img src="https://img.shields.io/badge/LinkedIn-0a66c2?style=flat-square" alt="LinkedIn"></a>
    </td>
  </tr>
</table>
