# Vaani: high-level design

What the system is, where it runs, and how one call moves through it. This describes the code as it is on 3 Dec 2026, not the plan. The module-level detail is in [LLD.md](LLD.md). Why each big choice was made is in [decisions/](decisions/).

## 1. Purpose and scope

Vaani answers the phone for Gyaan Bank, a made-up bank. Today a caller can:

- call from a browser and be greeted by first name, from caller ID;
- say their date of birth, which code reads and the core bank checks (three wrong dates lock phone banking). After a wrong date, Vaani repeats the date she heard, and from the second wrong date code reads each new date back and sends it only after a yes;
- hear the balance of every account they hold, joint accounts included;
- hear their last five transactions, on the main account or on the credit card;
- block a card: code asks "yes or no" and the block happens only on a yes in the next turn;
- dispute a charge (a duplicate, an unrecognised spend, or a named merchant): same confirmation, then a ticket whose last four digits are read back;
- hear the credit card bill and loan EMI due dates, worded against today ("that's in three days");
- ask a policy question (fees, disputes, lost cards, KYC, service hours) and get an answer from the bank's own policy documents, with its source shown on the call page;
- ask for a person at any point, even when locked, and get a handoff ticket reference. Vaani also offers a colleague after a frustrated remark or two failed turns in a row, and the ticket carries a summary written by code.

Vaani refuses financial advice, off-topic questions, anything that moves money, and any request to change her rules. No tool moves money. Small talk gets a short LLM answer. A demo call ends after five minutes. Vaani also ends a call herself when the caller closes ("that's all", "bye"), after two silences in a row, or on abuse after both offers of a colleague; code decides, never the LLM ([decision 11](decisions/0011-agent-ends-the-call.md)).

**Language.** Replies are always in English. Callers who mix Hindi and English are understood once verified: speech to text switches to the multilingual model for `hi` and `hinglish` callers after the date of birth is checked, so the date always goes through the English parser ([decision 9](decisions/0009-language-scope.md)).

**In scope of this document:** the call page, LiveKit, the agent, the mock core bank, Postgres, the observability stack, and the single production server.

**Built in the core bank but not used by the agent:** complaints. **Not built:** replies in Hindi (Aura-2 has no Hindi voice), Hindi number words in the date parser, and a phone line. Callers use WebRTC from the browser.

## 2. System context

```mermaid
flowchart LR
    caller(["Caller in a browser"])
    subgraph srv["One Vultr server"]
        nginx["nginx + TLS"]
        web["Call page and token service"]
        lk["LiveKit media server"]
        agent["Vaani agent"]
        bank["Mock core bank API"]
        db[("Postgres")]
        obs["Observability: Alloy, Prometheus, Loki, Tempo, Grafana, Phoenix, Uptime Kuma"]
    end
    dg["Deepgram: speech to text and text to speech"]
    groq["Groq: LLM"]
    oai["OpenAI: LLM fallback"]
    oncall(["On-call engineer"])

    caller -- "HTTPS: page and token" --> nginx
    caller -- "WSS signalling via nginx, then UDP or TCP media and TURN" --> lk
    nginx --> web
    nginx --> lk
    lk <--> agent
    agent -- "HTTP, service token, session" --> bank
    bank --> db
    agent -- "audio stream, text" --> dg
    agent -- "chat completions" --> groq
    agent -. "when Groq refuses (most busy-day requests on the free key)" .-> oai
    agent & bank & web -- "OTLP spans, JSON logs, metrics" --> obs
    oncall -- "HTTPS via nginx" --> obs
```

| Actor | Role | Where |
|---|---|---|
| Caller | Picks a demo customer on the call page, talks to Vaani over WebRTC | Browser (Chrome or Firefox) |
| nginx | TLS for six host names, reverse proxy to services bound to 127.0.0.1, an ops login for traces and status | Host |
| Web service | Serves the call page, lists demo callers, mints a 15-minute LiveKit token per call, and holds the public-demo limits (per-IP rate, daily cap, optional access code) | Container `web`, port 8200 |
| LiveKit | Media server: rooms, WebRTC, TURN | Container `livekit`, host network in production |
| Agent | One job process per call: speech to text, LLM with nine tools, text to speech, the identity state machine, confirmations, guardrails, the policy search and the five-minute call cap | Container `agent` |
| Deepgram | Nova-3 streaming speech to text (`en-IN`; `multi` after verification for Hindi and Hinglish callers) and Aura-2 text to speech (English only) | Hosted |
| Groq, OpenAI | `openai/gpt-oss-120b` on Groq first, `gpt-6-luna` on OpenAI behind it (reasoning off; `gpt-4.1-mini` until 2 Dec). Groq's free key allows 200K tokens a day (about 30–36 calls), so on a busy demo day OpenAI answers most requests (COST.md section 3) | Hosted |
| Core bank | Mock core-banking API: caller lookup, date-of-birth check with lockout, customer-bound sessions, accounts, transactions, cards, loans, tickets, fault injection | Container `corebank`, port 8100 |
| Postgres | The seeded bank: 200 customers, about 43,000 transactions. Reseeded every day at 04:00 IST (section 4.1) | Container `db` |
| Observability | Metrics, logs, traces, LLM spans, alerts, status page | Seven containers, see section 7.5 |

## 3. Components

```mermaid
flowchart TB
    subgraph browser["Browser"]
        page["index.html + call.js + vendored livekit-client"]
    end
    subgraph web["web container"]
        token["POST /token: room call-xxxx, phone in token attributes"]
    end
    subgraph agentc["agent container"]
        worker["AgentServer worker: 2 warm processes, serves :9464/metrics"]
        subgraph job["job process, one per call"]
            vaani["Vaani agent: stt_node, llm_node, on_user_turn_completed"]
            callsm["Call: auth state machine"]
            dates["dates.parse"]
            speech["speech.LINES templates"]
            faqm["faq: BM25 over the policy documents"]
            bankc["Bank client, 3 s timeout"]
            fb["LLM FallbackAdapter: Groq then OpenAI"]
            vad["Silero VAD, local"]
        end
    end
    subgraph cb["corebank container"]
        api["FastAPI routes /v1/..."]
        faults["Fault injection /admin/faults"]
    end
    db[("Postgres")]

    page --> token
    page <--> lk["LiveKit"]
    lk <--> worker
    worker --> job
    vaani --> callsm
    callsm --> dates
    callsm --> speech
    callsm --> faqm
    callsm --> bankc
    vaani --> fb
    vaani --> vad
    bankc -- "x-call-id, traceparent, Bearer token" --> api
    api --> faults
    api --> db
```

| Component | Code | Responsibility |
|---|---|---|
| Call page | `src/voice_banking_agent/web/` | Caller picker, joins the room, plays Vaani's audio, shows the live transcript, Vaani's state and result cards (verified, card blocked, ticket, policy source). Strict CSP: scripts and styles only from its own origin, connections only to itself and LiveKit |
| Token service | `web/app.py` | Accepts only the ten demo phone numbers, JSON only, behind the demo limits (section 7.3). Makes the room name (`call-` + 12 hex characters), which is the `call_id` everywhere |
| Agent worker | `agent/main.py` | Keeps two warm job processes, dispatches one per new room, serves the summed metrics of all job processes |
| Vaani (per call) | `agent/main.py` | Wires Deepgram, the LLM adapter, VAD and the nine tools into an `AgentSession`. Runs the code-first checks before the LLM sees a turn (date, yes or no, injection, frustration) and is the one gate every LLM request passes |
| Call state machine | `agent/auth.py` | UNKNOWN / UNVERIFIED / VERIFIED / LOCKED / HANDED_OFF. Every tool's gate. Holds the pending confirmation, the handoff summary and the failure count. Picks the template line |
| Date parser | `agent/dates.py` | Reads a date of birth out of a transcript ("twelfth of April, nineteen ninety", "12/04/1990", eight digits) |
| Templates | `agent/speech.py` | Every line that carries a fact. Rupees read in lakh and crore, references digit by digit, dates and days in words. The full-number filter |
| Policy search | `agent/faq.py` | Lexical (BM25) search over the policy documents, built at import, and the check that an answer is grounded in its sources |
| Bank client | `agent/bank.py` | The only path to bank data (lookup, verify, accounts, transactions, cards, loans, block, dispute, handoff). One span, one metric and one log line per request |
| Core bank | `corebank/app.py` | Service token, per-customer session bound to the call, ownership checks in SQL, only last 4 digits leave it, lockout after three wrong answers, only a debit can be disputed |
| Text-mode eval | `evals/run.py` | Drives the same `Call` and tools in text with the real LLM through 15 scenarios (`make eval`). Not part of the running system |
| Telemetry | `telemetry.py`, `agent/metrics.py` | JSON logs with `call_id` and `trace_id`, masking, OTLP spans, Prometheus multiprocess metrics for the agent |

## 4. Deployment

### 4.1 Production

One Vultr `vc2-4c-8gb` in Delhi NCR (4 vCPU, 8 GB, $40 a month), Ubuntu, Docker Compose project `voice-banking-agent`, files `compose.yaml` + `compose.prod.yaml` ([decision 5](decisions/0005-hosting-and-capacity.md)). Setting up a new server, step by step: [DEPLOY.md](DEPLOY.md).

```mermaid
flowchart TB
    internet(["Internet: callers, on-call"])
    subgraph host["Vultr host 139.84.165.73, ufw"]
        nginx["nginx :80 / :443, certbot certificate for 6 names"]
        subgraph hostnet["host network"]
            lk["livekit: signalling 127.0.0.1:7880, metrics 127.0.0.1:6789, media 50000-60000/udp, 7881/tcp, TURN 3478/udp, 5349/tcp, relay 30000-40000/udp"]
        end
        bridge["nginx 172.30.0.1:6789: /metrics only, Alloy only"]
        subgraph proj["project network 172.30.0.0/24"]
            web["web :8200"]
            agent["agent :9464 metrics"]
            corebank["corebank :8100"]
            db[("db :5432")]
            alloy["alloy 172.30.0.10"]
            prom["prometheus :9090"]
            loki["loki :3100"]
            tempo["tempo :3200"]
            grafana["grafana :3000"]
            phoenix["phoenix :6006"]
            uptime["uptime :3001"]
        end
        subgraph sock["dockersock network, internal"]
            proxy["docker socket proxy, read only"]
        end
    end

    internet -- "443" --> nginx
    internet -- "UDP media, TURN" --> lk
    nginx -- "phone-banking-agent: 127.0.0.1:8200" --> web
    nginx -- "lk.: 127.0.0.1:7880" --> lk
    nginx -- "grafana.: 127.0.0.1:3300" --> grafana
    nginx -- "traces.: ops login, 127.0.0.1:6006" --> phoenix
    nginx -- "status.: ops login except /status/vaani, 127.0.0.1:3311" --> uptime
    agent -- "wss://lk... via the public address" --> nginx
    agent -- "media to the public address" --> lk
    bridge --> lk
    alloy --> bridge
    agent --> corebank --> db
    alloy --> proxy
    alloy --> prom & loki & tempo & phoenix
```

| Host name | nginx sends it to | Access |
|---|---|---|
| `phone-banking-agent.gyaan.fun` | web, 127.0.0.1:8200 | Public |
| `lk.phone-banking-agent.gyaan.fun` | LiveKit signalling, 127.0.0.1:7880 (websocket) | Public; a LiveKit token is needed to join |
| `turn.phone-banking-agent.gyaan.fun` | nothing (404); the name is on the certificate for LiveKit's TURN/TLS | Public |
| `grafana.phone-banking-agent.gyaan.fun` | Grafana, 127.0.0.1:3300 | Grafana login |
| `traces.phone-banking-agent.gyaan.fun` | Phoenix, 127.0.0.1:6006 | Ops login (bcrypt htpasswd) and Phoenix's own sign-in |
| `status.phone-banking-agent.gyaan.fun` | Uptime Kuma, 127.0.0.1:3311 | Ops login, except the public status page `/status/vaani` and its assets |

| Port | Protocol | Open to | What |
|---|---|---|---|
| 22 | tcp | internet | SSH, keys only |
| 80, 443 | tcp | internet | nginx; 80 redirects to 443 |
| 7881 | tcp | internet | LiveKit media over TCP when UDP is blocked |
| 3478 | udp | internet | TURN |
| 5349 | tcp | internet | TURN over TLS, site certificate |
| 50000-60000 | udp | internet | WebRTC media |
| 30000-40000 | udp | internet | TURN relay |
| 6789 on 172.30.0.1 | tcp | 172.30.0.10 only | LiveKit metrics bridge for Alloy |
| 8100, 8200, 7880, 6789, 3300, 6006, 3311, 9090, 12345 | tcp | 127.0.0.1 only | Service ports behind nginx or for local use |

Points that matter:

- **LiveKit on the host network.** Publishing 10,000 UDP ports through Docker is slow, and callers must reach the public address. Signalling and metrics still listen on 127.0.0.1 only (`bind_addresses`).
- **The agent is not on the host network.** It stays on the project network, so it can't reach the host's 127.0.0.1 services. It reaches LiveKit as a caller does: signalling through nginx at `wss://lk.phone-banking-agent.gyaan.fun`, media to the public address.
- **Alloy has a fixed address** (172.30.0.10). Docker hands out dynamic addresses from .128-.254 only, so nothing can take it first. The firewall and nginx let only that address read LiveKit's metrics.
- **TLS.** One Let's Encrypt certificate for all six names. LiveKit mounts only this certificate's `live/` and `archive/` folders for TURN; a certbot deploy hook restarts LiveKit on renewal.
- **Secrets.** `.env` on the server, mode 600, `ENV=production`. Every service refuses to start while a shared secret still has its `.env.example` value.
- **Daily reseed at 04:00 IST.** The seed puts the demo dates relative to the day it runs (Meera's EMI in 3 days, Kabir's card bill in 2, Rohan's duplicate charge 2 days ago), so they are true only on seed day. A host cron line runs `make seed` at 04:00 IST and appends to `/var/log/voice-banking-agent-seed.log`. The seed wipes and rebuilds the bank, so every demo state (a blocked card, a ticket, a locked profile, failed attempts) goes back to the start each morning. It is a host job, not a container: the box stays at 13 containers ([decision 4](decisions/0004-mock-core-bank.md)).

### 4.2 Local

`make up` runs the same `compose.yaml` as project `voice-banking-agent-dev`. LiveKit runs in `--dev` mode on 127.0.0.1 with UDP 7882, and the agent shares LiveKit's network namespace (`network_mode: service:livekit`), so the 127.0.0.1 candidates LiveKit advertises reach it. Alloy scrapes the agent at `livekit:9464` and LiveKit at `livekit:6789`.

## 5. One call, end to end

Two calls are shown. First, Aarav Sharma calls, says his date of birth, asks for his balance and hangs up (this section). Then Rohan Gupta disputes a duplicate charge (5.1). The notes say what telemetry each step leaves. Every agent span hangs under the call's `voice.call` root; every log line carries `call_id` and that root's `trace_id`.

```mermaid
sequenceDiagram
    autonumber
    actor C as Caller browser
    participant W as Web
    participant L as LiveKit
    participant A as Agent job
    participant D as Deepgram
    participant G as Groq
    participant B as Core bank
    participant P as Postgres

    C->>W: POST /token with the demo phone
    W-->>C: LiveKit URL, token, room call-xxxx
    Note over W: log "token issued" (phone masked to last 4), web HTTP span and metric
    C->>L: join room (WSS signalling, then media)
    L->>A: dispatch job to a warm process
    Note over A: span voice.call starts, voice_calls_started_total +1
    A->>A: read phone from the participant's attributes
    A->>B: POST /v1/customers/lookup (phone in body)
    B->>P: SELECT customer by phone
    B-->>A: customer_id, first name, status active
    Note over A,B: span corebank.lookup (client) with traceparent, corebank server and DB spans, voice_tool_seconds lookup, log "core bank call"
    A->>A: state UNKNOWN to UNVERIFIED, greeting template
    Note over A: llm_calls_avoided greeting, log "state change", voice.turn source template
    A->>D: greeting text to Aura-2
    D-->>A: audio
    A->>L: Vaani speaks
    C->>L: "twelfth of April, nineteen ninety"
    L->>A: caller audio
    A->>D: every frame streamed, finalise sent while the line is quiet
    D-->>A: final transcript
    A->>A: Silero VAD ends the turn, then on_user_turn_completed
    A->>A: Call.hear: dates.parse gives 1990-04-12
    Note over A: no LLM request: preemptive generation is off until VERIFIED, and llm_node sends nothing for a date, log "date heard" (parts only)
    A->>B: POST /v1/customers/{id}/verify (date in body)
    B->>P: compare dob, reset failed_auth
    B-->>A: verified, session bound to customer and call_id
    Note over A,B: voice_auth_attempts ok, corebank.verify span, log "verify" ok, state VERIFIED
    A->>D: "Thank you, Aarav, you're verified..."
    A->>L: Vaani speaks
    C->>L: "what's my balance?"
    A->>A: hear() finds no date, screen() finds no injection, the LLM answers
    A->>G: chat completion with nine tools
    G-->>A: tool call get_balance (any text dropped)
    Note over A,G: span llm.request, voice_provider_requests groq ok, voice_llm_request_seconds, quota gauges
    A->>B: GET /v1/customers/{id}/accounts with x-customer-session
    B->>P: SELECT accounts (last 4 digits only)
    B-->>A: accounts and balances
    A->>A: balance_line in lakh and thousand
    A->>D: balance template to Aura-2
    A->>L: Vaani speaks
    Note over A: voice.turn source template, turn histograms, llm_calls_avoided balance
    alt the caller hangs up
        C->>L: hang up
        L-->>A: participant left, session closes
    else Vaani ends the call (caller closed, two silences, or abuse after both offers)
        Note over A: Call.end_reason set, log "call ending", vba.result call_end
        A->>L: end line, played without interruption
        A->>A: playout done, job shuts down, session closes
    end
    A->>A: finish_call (once)
    Note over A: outcome resolved, voice_calls_total, duration, usage, cost, voice.call ends, log "call ended" with end_reason, voice_call_ends_total, spans flushed
```

Where the telemetry goes:

| Signal | Produced by | Path | Store |
|---|---|---|---|
| Agent metrics (`voice_*`, `llm_calls_avoided_total`) | each job process, into shared files | the worker serves the sum on :9464; Alloy scrapes every 15 s | Prometheus |
| Core bank and web metrics (`http_server_request_duration_seconds`, `corebank_faults_injected_total`) | OpenTelemetry SDK | OTLP to Alloy, remote write | Prometheus |
| Spans | agent, corebank, web, psycopg | OTLP to Alloy, attribute scrub, then all spans to Tempo, spans with `openinference.span.kind` to Phoenix | Tempo, Phoenix |
| Span metrics and service graph | Tempo's metrics generator | remote write | Prometheus |
| Logs | every service, JSON on stdout | Docker log, read by Alloy through the read-only socket proxy | Loki, with `call_id` and `trace_id` as structured metadata |
| Health and certificate probes | Alloy blackbox exporter | scrape | Prometheus |
| Host and per-service memory and CPU | Alloy unix and process exporters | scrape | Prometheus |

### 5.1 A dispute call

Rohan Gupta (a `hinglish` caller) has been verified as above and says "Swiggy ne do baar paise kaat liye". Nothing happens to the bank until he says yes in a later turn.

```mermaid
sequenceDiagram
    autonumber
    actor C as Caller browser
    participant A as Agent job
    participant D as Deepgram
    participant G as Groq
    participant B as Core bank

    Note over A,D: on VERIFIED, speech to text switches to multi (stt language), the date was read by en-IN
    C->>A: "Swiggy ne do baar paise kaat liye"
    A->>A: hear() has no date and nothing pending, screen() finds no injection or frustration cue
    A->>A: route(): a plain complaint ("do baar ... kaat"), not a question: handled in code, no LLM request
    A->>B: GET accounts, GET transactions per account (50 rows), GET cards, GET transactions per credit card
    B-->>A: rows, last 4 digits only
    A->>A: candidates(): the same merchant and amount within 24 hours, newer row wins
    A->>A: Call.pending = dispute, the row, reason. Nothing is written
    A->>D: dispute_confirm "I found Swiggy, six hundred and forty-two rupees, on the ... Shall I raise a dispute on it?"
    A->>C: Vaani speaks
    Note over A: voice_intents has no result yet; the intent result is set when the answer comes
    C->>A: "haan"
    A->>A: hear(): pending dispute, whole turn judged in code (yes, no or unclear), confirm event
    A->>B: POST tickets kind dispute, transaction id, summary with the reason and merchant
    B-->>A: ticket_no, status, due_by, duplicate false
    Note over A,B: span corebank.dispute (metric tool write), voice_intents dispute ok, log "intent"
    A->>C: vba.result ticket (full number, for the page)
    A->>D: dispute_raised "Your ticket number ends in ... We'll update you within thirty days."
    A->>C: Vaani speaks
    Note over A: llm_calls_avoided intent, no LLM pass after the tool
```

What to notice:

- **Code routed it; the LLM was not asked.** Since QA's first round a plain dispute request (a money word with "twice", "do baar ... kaat", or "don't recognise") is found and confirmed in code, because both LLMs often read the transactions first and the caller's "yes" then reached only the confirmation question. A question ("why was I charged again for my EMI?") still goes to the LLM, which can call `raise_dispute` with two hints (merchant, reason). Neither path takes a transaction id: code finds the row, so nothing can dispute a row it was never shown. A plain due-date question ("When is my home loan EMI due?") is answered in code the same way since 3 Dec, because the fallback LLM sometimes refused it as off-topic; a question about fees, penalties, interest, charges, late or missed payments ("what happens if I miss my EMI?") still goes to the LLM.
- **The tool only sets `pending`.** Even two `raise_dispute` calls in one turn write nothing. The write route is reached only from `hear()`, on a yes from a later turn.
- **A no, or two answers that are neither,** cancels the item with a "kept" line (`dispute_cancelled`); the second unclear answer goes on to the LLM.
- **If the bank says the spend already has an open dispute,** Vaani reads that ticket's last four digits instead (`dispute_exists`). Since the 2 Dec change the duplicate answer also carries `due_by`.
- **The card block call is the same shape:** `block_card` resolves the card from the kind and last 4 hints, sets `pending`, asks "yes or no", and the block route is called once, on a yes.

## 6. Data flow and trust boundaries

```mermaid
flowchart LR
    subgraph t0["Untrusted: internet"]
        caller(["Caller"])
    end
    subgraph t1["Our server"]
        web["Web"]
        lk["LiveKit"]
        agent["Agent"]
        subgraph t2["Bank boundary: service token + session"]
            bank["Core bank"]
            db[("Postgres")]
        end
        subgraph t3["Telemetry: no caller content"]
            obs["Alloy scrub, Tempo, Loki, Prometheus, Phoenix"]
        end
    end
    subgraph t4["Third parties"]
        dg["Deepgram"]
        llm["Groq / OpenAI"]
    end

    caller -- "phone (demo list), voice" --> web
    caller -- "voice" --> lk
    web -- "phone inside the signed token" --> lk
    lk -- "voice, phone attribute" --> agent
    agent -- "all caller audio, every line Vaani speaks" --> dg
    agent -- "scrubbed transcripts, spoken lines, FAQ sources; never a date of birth" --> llm
    agent -- "phone, date of birth (request bodies only), confirmed writes" --> bank
    bank -- "first name, balances, transactions, cards, loans, last 4 digits" --> agent
    agent -- "vba.result: ticket number, card last 4, source id" --> lk
    lk -- "live transcript, Vaani's state, results" --> caller
    agent -- "ids, counts, timings, outcomes" --> obs
    bank -- "ids, routes, status codes" --> obs
```

**What is personal data here, and where it may go:**

| Data | May go to | Must never be in | How the code keeps it out |
|---|---|---|---|
| Phone number | web (request body), LiveKit token attribute, agent memory, core bank request body | URLs, spans, metric labels; logs beyond the last 4 digits | Lookup is a POST, never a path. `telemetry.mask` cuts any run of 10 or more digits to its last 4 in every log message and string field. The web log keeps `+XXXXXXXX0001` |
| Date of birth | Deepgram (as audio and transcript), agent memory, core bank verify body, the caller's own page (transcript); for the ten fictional demo callers only, `/callers` and the call page's details list (their dates are public in the README) | **the LLM**, logs, spans, metric labels | Read in code (`dates.parse`) and checked directly. Three parts keep it from the LLM: while the caller is not verified, `llm_node` makes no request at all for a turn with date parts or four digits in a row; every request's history has earlier date turns, and the lines where Vaani read a date back, replaced by a placeholder; and the turn's text in the chat history is replaced before it is committed. Logs record only which parts were heard (`day,month,year`). `mask` also replaces ISO dates in any log line |
| Transcripts and chat text | Deepgram, the LLM provider, the caller's own page | logs, spans | The agent logs lengths and date parts only. The framework's own spans carry transcripts, so the framework gets a tracer provider with no exporter. The page shows the caller's words back to the caller unmasked ([decision 8](decisions/0008-guardrails-what-the-llm-never-sees.md)) |
| Bank free text (transaction descriptions, merchant names) | Deepgram (inside a template, as speech), the caller | the LLM as data, prompts, logs, spans | Tools return nothing to the LLM: the text goes only into a template. The merchant is cut to letters, digits and a few marks, at most 30 characters. See the gap below for the spoken line |
| First name, balances, account last 4, ticket reference | Deepgram (text to speech), the caller, the LLM provider (Vaani's spoken lines join the chat history) | logs, spans, metrics | Templates are spoken with `session.say`; nothing logs the line |
| Full account, card and loan numbers | nowhere outside the core bank | anywhere | SQL returns `right(account_no, 4)`; cards only exist as last 4. If the LLM writes five digits in a row, code replaces the reply with `number_redacted` |
| Full ticket number | the caller's page (result card) | logs, the LLM | Sent as a `vba.result` message; the voice reads only the last 4 digits |
| Caller's full name | the token (JWT `name`) | logs, spans, metrics | The web log keeps the customer id and room only |
| `customer_id`, `call_id` | logs, span attributes | metric labels | Internal ids, not personal data on their own. No metric has a per-call or per-customer label |

**Confirmations are in code, not in the model.** A card block, a dispute, and a date of birth that could cost the last attempts happen only when a later caller turn answers yes to a pending item set in an earlier turn. Code judges the turn before the LLM sees it: it is a yes only if the whole turn is made of listed yes words and phrases (with fillers and the action's own echo); any refusal or negation makes it a no; a question or an auxiliary word makes it unclear, which is asked again once and cancelled on a second unclear turn. Vaani's own words coming back through the caller's microphone are taken off first, matched against her whole question, and a yes said before any of the question was played gets the question again ([LLD section 4.5](LLD.md#45-the-llm_node-gate-the-scrub-and-the-reply-check)). The tools `block_card` and `raise_dispute` only set the pending item. The prompt asks the model never to confirm for the caller; code does not rely on it. The same holds for every fact: balances, dates, references and policy figures come from templates or from quoted sources, never from model text ([decision 6](decisions/0006-facts-from-templates-confirmations-in-code.md)).

Defence in depth on the trace path: Alloy deletes `input.value`, `output.value`, `llm.input_messages.*`, `llm.output_messages.*`, `llm.prompts*`, `gen_ai.prompt*`, `gen_ai.completion*`, any `*.arguments` and any `lk.*transcript|text|content*` attribute before Tempo or Phoenix stores a span.

**Known gaps** (true of the code today):

- **A date the parser can't read.** The gate keys on what `dates.parse` and a four-digit check recognise. A date in a form the parser doesn't know (Hindi number words, for example) is not seen as a date and can reach the LLM like any other words. Hindi and Hinglish callers stay on `en-IN` speech to text until verified, which narrows this. Preemptive generation is no longer a gap: it is off until the caller is verified, and even after that `llm_node` makes no request for a date turn.
- **The injection detector is a list of English patterns.** It stops the common phrasings before any LLM call. A paraphrase, or Hindi, can get past it. What holds then is that no tool moves money, tools take no ids, and the number filter and templates sit after the model.
- **Merchant names stay out of the LLM.** Vaani's spoken lines join the chat history, so the lines that carry bank text (the recent transactions, a dispute confirmation) are replaced in every request by a note such as "[read out the caller's last five transactions]". "Dispute the second one" is resolved in code against the list last read out.
- **Third parties see content.** Deepgram hears all caller audio; the LLM provider sees transcripts of non-date turns and Vaani's spoken lines, including balances and last 4 digits (not merchant names), and the policy text a search returns. That is the residency problem in [COST.md section 6](COST.md#6-what-a-real-bank-deployment-adds).
- **Caller ID is chosen in the browser** from the demo list. The server only checks the number is one of the ten; a real deployment takes it from the phone network.

## 7. Non-functional picture

### 7.1 Latency

The target is **p95 under 1.8 s** from the caller going quiet to Vaani's first audio. It is drawn on the Latency dashboard, but the page fires at 4.5 s ([runbook](runbooks/turn-latency.md)): ordinary turns sit above the target today. There is no per-stage budget written down in the repo; the table shows where the time goes, measured.

| Stage | Metric | What it measures | Local p50 | Local p95 |
|---|---|---|---|---|
| Speech-to-text final | `voice_turn_stt_final_seconds` | end of speech to the final transcript | 0.45-0.50 s | about 0.7 s |
| End of turn | `voice_turn_end_of_turn_seconds` | end of speech to the turn being committed (Silero VAD silence) | 0.63 s | 0.74 s |
| LLM first token | `voice_turn_llm_ttft_seconds` | request to first chunk, LLM turns only | 0.30 s | 0.48 s |
| Core bank | `voice_tool_seconds` | one request | lookup and verify under 0.1 s | under 0.1 s without a fault |
| Text-to-speech first byte | `voice_turn_tts_ttfb_seconds` | text to first audio | 0.40 s | 0.49 s |
| End to end | `voice_turn_e2e_seconds` | caller stops to Vaani speaks | template 0.98 s, LLM 1.17 s | about 2.8 s template, 3.9 s LLM (runbook) |

The p50 figures are from the local Prometheus over 14 days, by `source` label. That window includes fault drills and scripted test calls, so the p95 column uses the runbook's figures for ordinary traffic where they exist. The stages overlap (speech-to-text final and end of turn both start at the end of speech), so they don't add up to end to end.

Where the target is lost: on an LLM-routed turn the serial path is end of turn (about 0.6 s of VAD silence) + LLM first token (about 0.3 s, plus the rest of the reply, held until the stream ends) + core bank + text-to-speech first byte (about 0.4 s). The medians fit 1.8 s; the tail doesn't. The date-of-birth turn makes no LLM request (preemptive generation is off until verification, and the `llm_node` gate returns an empty stream for a date). Tuning levers, not yet done: shorter VAD silence, streaming the LLM reply by sentence (`drop_text_on_tool_turns` holds it to the end), and a smaller model.

**FAQ turns pay a second LLM pass.** A policy question costs two requests: the first chooses `search_policy`; the search itself takes under 1 ms (BM25 in the standard library); the tool then returns the matching policy text, and a second request writes a short answer from it. That second pass adds about 0.6-0.9 s on top of a normal LLM turn (an estimate from the first-token and reply times above, not yet measured on the stack). The answer is held until the stream ends so that code can check it against its sources before it is spoken. Only FAQ turns pay this: a miss speaks `faq_none` at once with no second pass, and every other tool speaks a template with no LLM reply after the tool. A dispute adds several sequential core-bank reads (accounts, then each account's and credit card's transactions, then cards), each under 0.1 s without a fault ([ADR 0007](decisions/0007-faq-lexical-retrieval.md) has the memory and latency table for the embedding options that were dropped).

### 7.2 Availability and single points of failure

| Failure | Effect today | Handling |
|---|---|---|
| The server | Everything stops: voice, bank, telemetry, status page | None. One failure domain ([decision 5](decisions/0005-hosting-and-capacity.md)). Uptime Kuma runs on the same box, so nothing outside reports it |
| Groq | LLM turns move to OpenAI | `FallbackAdapter`, 5 s per attempt, background recovery probe. Alert "Provider fallback or errors" |
| OpenAI as well | LLM turns fail; date and template-only turns still work | None |
| Deepgram | No speech in either direction: the call is dead | None. Self-hosted speech fallbacks are planned, not built ([decision 2](decisions/0002-free-and-self-hosted.md)) |
| Core bank or Postgres | "I can't reach our banking system" line, outcome `bank_down`; at greeting the call ends after the line | 3 s client timeout. Alert "Core bank down" |
| Core bank restart | Every session ends (per-process signing key); callers must verify again | The agent catches the 401 and asks for the date again |
| LiveKit | No calls | Alert "LiveKit down" |
| Agent worker | The worker is the container's main process, so its exit ends the container and the calls in it; no agent joins new rooms until Docker restarts it | Docker restart policy |

### 7.3 Security

- **Two layers at the bank.** A service token on every request, then a session from `/verify` signed with HMAC and bound to that customer, that `call_id` and 30 minutes, required on every customer route. A wrong or injected customer id fails even with the service token. The one exception is a plain handoff ticket, so a locked caller can still reach a person ([decision 4](decisions/0004-mock-core-bank.md)).
- **Identity in code.** The LLM can't skip verification: every tool is declared in every state and the state machine refuses out-of-state calls with a fixed line. Tools take no customer id, and none takes a card, account or transaction id: code resolves them from hints (a kind, the last 4 digits, a merchant).
- **Facts from templates.** No balance, date or reference is ever written by the LLM; any text it writes next to a tool call is dropped. The one exception is a policy answer, which must quote its sources and passes the grounding check below.
- **Confirmations in code.** A block or a dispute needs a yes from a later turn, parsed by code (section 6).
- **Guardrails** ([decision 8](decisions/0008-guardrails-what-the-llm-never-sees.md)). In order:
  - *No tool moves money.* There are nine tools, a test fails if one is added or a name mentions transfer, pay, send money or withdraw.
  - *Code first.* Before the LLM sees a turn, patterns catch prompt injection ("ignore your instructions") and money movement ("transfer fifty thousand"). Vaani speaks a refusal and makes no LLM request. For advice and off-topic questions the LLM calls `decline_request`.
  - *Number filter.* Every LLM text reply is held and checked: a run of five or more digits, or five or more digit words, is replaced by `number_redacted`.
  - *Grounded policy answers.* After a policy search, any number in the answer must appear in the sources; if not, or if the answer is empty or just "I'm not sure", Vaani speaks `faq_unsure`.
  - *Untrusted bank text* (transaction descriptions) goes only into templates.
  - Each event counts in `voice_guardrail_events` and leaves a span event and a log line with no caller text.
- **Demo protection** ([decision 10](decisions/0010-public-demo-protection.md)). One layer, in the web process, tested locally. `POST /token` takes JSON only (415 otherwise, which forces a cross-origin preflight that fails; there is no CORS). Per client IP, at most six tokens in any 60 seconds (`DEMO_TOKENS_PER_MIN_PER_IP`); at most 100 tokens a day across all IPs, on the Asia/Kolkata day (`DEMO_CALLS_PER_DAY`); both answer 429 with `Retry-After`. The client IP is the last `X-Forwarded-For` entry, which nginx writes from the real peer address; a request with no such header comes from the host or a container, skips the per-IP limit and counts toward the daily cap. An optional shared access code (`DEMO_ACCESS_CODE`, empty means open) is compared in constant time. The agent ends every call at five minutes (`DEMO_CALL_MAX_S`), with a spoken warning 30 seconds before. Every web response carries `nosniff`, no-referrer, a microphone-only Permissions-Policy, same-origin opener policy, and HSTS when the request came over HTTPS. Refusals count in `web_token_rejected{reason}`; two alerts watch for an injection spike and the daily cap.
- **Fail closed.** Missing or short secrets stop the core bank (16+ characters) and the web service (LiveKit secret 32+). In production the agent, core bank and web refuse to start while any of the eight `.env.example` secret values is set; `make up` refuses them for every service, Postgres, Grafana and Phoenix included.
- **Network.** Every container port binds to 127.0.0.1; nginx is the only public entry. The Docker socket is behind a read-only proxy on an internal network only Alloy joins. LiveKit's metrics reach Alloy through a one-path nginx bridge for one address.
- **Browser.** Strict CSP, livekit-client vendored with an integrity hash, no third-party scripts.
- **Ops.** Traces and status sit behind a bcrypt ops login; Phoenix also has its own sign-in; Alloy delivers spans with its own expiring Phoenix key, never the admin secret.
- **Open points.** The demo limits live in the web process's memory: a restart resets them, and a second web process would need a shared store. The access code is off by default, so the daily cap and the five-minute limit are what bound provider spend. The call page shows transcripts unmasked to the caller. Every app container loads `.env`, so it also sees the SMTP and Phoenix values.

### 7.4 Scaling path

Two calls can start at the same instant (two warm processes); the box has not been load-tested beyond that. Agent memory peaked at 963 MiB with two warm processes against a 1408 MiB limit.

The next steps are in [COST.md section 4](COST.md#4-monthly-totals) and [decision 5](decisions/0005-hosting-and-capacity.md):

| Calls a month | Shape |
|---|---|
| 100 (today) | one `vc2-4c-8gb`, everything on it |
| 10,000 | LiveKit and the agent on a dedicated-CPU node; Postgres, core bank and observability on a second |
| 100,000 | 3 agent nodes, a LiveKit/SIP node, a Postgres node, an observability node |
| 1,000,000 | 8 agent nodes, 2 LiveKit/SIP, Postgres primary and replica, Redis for multi-node LiveKit, 2 observability nodes; Deepgram and Groq contracts instead of list limits |

Code limits that bind before the hardware does: the core bank keeps faults and its session signing key in process memory, so it can run only one process today (`corebank/app.py:74-76`, `corebank/faults.py:25`).

### 7.5 Observability

The aim is that a production problem can be explained from telemetry alone: a dashboard shows when, the call's logs show what, its trace shows where, a runbook says what to do ([decision 3](decisions/0003-observability-stack.md)).

- **Seven dashboards** in Grafana folder "voice-banking-agent": Calls (with a Banking row: intents by result, guardrail events, handoff reasons, FAQ hit rate, demo tokens), Voice latency, Providers, Cost, Core bank, Infra, LiveKit.
- **Eleven alerts**, Grafana-managed, each with a runbook in [runbooks/](runbooks/README.md): turn latency, HTTP error rate, provider fallback, auth lock spike, core bank down, host memory, host disk, LiveKit down, certificate expiry, injection attempts spike, demo call cap reached. Thresholds are in [LLD section 6.5](LLD.md#65-alert-rules).
- **One trace per call**: `voice.call` with `voice.turn`, `llm.request`, `voice.tool`, `faq.search` and `corebank.*` children; `traceparent` carries it into the core bank's server and database spans.
- **Phoenix** gets only `voice.call` and `llm.request`: model, tokens, first-token time, tool names, never the prompt or reply.
- **Retention** 14 days everywhere (metrics also capped at 1 GB).
- **Memory**: LiveKit's limit is 160m (128m until 2 Dec, after a 100.6 MiB peak); container limits add up to 5536 MiB, with 1120 MiB of the 6656 MiB cap still unused after the banking phase. The phase added no container: the policy index is under 1 MiB per job process and the limiter state is a dict in the web process. The reserve stays for a later Hindi text-to-speech path or a self-hosted speech fallback ([decision 5](decisions/0005-hosting-and-capacity.md)).

## 8. Key decisions

- [0001 Cascaded pipeline](decisions/0001-cascaded-pipeline.md): speech to text, LLM with tools, text to speech, so identity and bank rules sit in code between hearing and acting.
- [0002 Hosted free tiers for the models, self-hosted for the rest](decisions/0002-free-and-self-hosted.md): Deepgram and Groq, OpenAI as the LLM fallback; LiveKit, Postgres, the bank and observability on our box.
- [0003 Observability stack](decisions/0003-observability-stack.md): OpenTelemetry, Alloy, Prometheus, Loki, Tempo, Grafana, Phoenix, Uptime Kuma.
- [0004 A separate mock core bank with fault injection](decisions/0004-mock-core-bank.md): service token plus a per-customer session, ownership in SQL, last 4 digits only, the bank owns lockout.
- [0005 One Vultr server, sized by measured memory](decisions/0005-hosting-and-capacity.md): one 8 GB box for all 13 containers, and when to split it.
- [0006 Facts from templates, confirmations in code](decisions/0006-facts-from-templates-confirmations-in-code.md): every fact is spoken from a template or a quoted source, and a block or a dispute happens only on a yes parsed in code, from a later turn.
- [0007 FAQ by lexical retrieval, not embeddings](decisions/0007-faq-lexical-retrieval.md): BM25 in the standard library over about 40 policy chunks; an embedding model would not fit the agent's memory, and the real cost of an FAQ turn is the second LLM pass.
- [0008 Guardrails and what the LLM never sees](decisions/0008-guardrails-what-the-llm-never-sees.md): the date of birth never reaches the LLM, an injection and money-movement detector in code, a full-number filter, and no transcript masking on the page; with the known limits.
- [0009 Language scope: English replies, Hinglish understood](decisions/0009-language-scope.md): Aura-2 has no Hindi voice, so replies stay English; speech to text switches to `multi` for `hi` and `hinglish` callers once verified.
- [0010 Public-demo protection in the web process](decisions/0010-public-demo-protection.md): per-IP and daily limits, optional access code, JSON-only token route and security headers in one in-process layer, plus the agent's five-minute call cap.
