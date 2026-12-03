# Vaani: low-level design

How the code works, module by module, as of 3 Dec 2026. The system view is in [HLD.md](HLD.md). References are `file:line` under `src/voice_banking_agent/` unless the path says otherwise. Where a comment or another document disagrees with the code, this page follows the code.

## 1. Code map

| Path | Process | Purpose |
|---|---|---|
| `agent/main.py` | agent worker and one job process per call | Session wiring, tools, turn handling, LLM adapter, telemetry hooks, call finish |
| `agent/auth.py` | job process | The call's state machine and every tool's gate |
| `agent/dates.py` | job process | Date-of-birth parser, stdlib only |
| `agent/bank.py` | job process | Async core-bank client |
| `agent/speech.py` | job process | Spoken templates and Indian number reading |
| `agent/faq.py` | job process | The policy search: 42 chunks of the bank's public policy pages, BM25 scoring, and the grounding check for an answer |
| `agent/metrics.py` | worker and job processes | Every agent metric, Prometheus multiprocess |
| `agent/pricing.py` | job process | List prices and per-call cost |
| `telemetry.py` | every service | JSON logs, masking, OTLP setup, the call's root span |
| `config.py` | every service | Refuses example secrets in production |
| `corebank/app.py`, `corebank/faults.py` | corebank (uvicorn, one process) | Mock core-banking API and fault injection |
| `web/app.py`, `web/index.html`, `web/static/` | web (uvicorn) | Call page and LiveKit token service |
| `evals/run.py` | run by hand (`make eval`) | Text-mode eval: 15 scenarios with the real LLM against the local core bank (9.2) |
| `seed/generate.py`, `seed/schema.sql` | one-shot `seed` | Builds the bank from a fixed seed |
| `ops/phoenix_key.py`, `ops/uptime_provision.py`, `ops/uptime_check.py` | one-shots | Phoenix ingest key, status page provisioning, status page check |

## 2. Modules

### 2.1 `agent/main.py`

| Item | Where | What it does |
|---|---|---|
| `SYSTEM_PROMPT`, `PROMPT_VERSION` | `main.py` | 1,284-character prompt (3 Dec). The version is the first 12 hex characters of its sha256 and goes on every `llm.request` span |
| `_speak` | `main.py` | Runs a `Call` step and speaks its line with `session.say` (not awaited: awaiting playout inside a tool can deadlock the turn). Adds the line to `vaani.templates`. Returns `None`, so no LLM reply follows the tool. The one exception is `search_policy`, which returns the policy text (4.6) |
| The 9 tools | `main.py` | `verify_date_of_birth`, `get_balance`, `get_recent_transactions`, `block_card`, `raise_dispute`, `get_due_dates`, `search_policy`, `decline_request`, `request_human`. Each is a thin wrapper over a `Call` method. No customer id, phone, session, card id, account id or transaction id in any signature. No tool moves money. `get_due_dates` names any loan EMI (home, car, personal) or card bill, and `decline_request` says it is never for the caller's own accounts, cards, loans, EMIs, bills or spends: the fallback model had refused "When is my home loan EMI due?" as off-topic (3 Dec). That alone still left 2 failures in 5 voice calls, so `Call.route` now answers a plain due-date question in code (`auth.due_question`: "when ... EMI/bill ... due" or "due date", about an EMI, loan, bill or card, and nothing about fees, penalties, interest, charges, late or missed payments, or "what if"), the way it routes disputes |
| `TOOLS` | `main.py` | All nine tools in every state (see 3.2). The system prompt is the one in the spec, so `PROMPT_VERSION` changed |
| `Vaani.on_user_turn_completed` | `main.py` | Code goes first, in this order: `Call.hear` (the date path while UNVERIFIED, then a pending yes or no), then `Call.screen` (injection, then money movement, then a frustration cue). Only then does the LLM answer. A line from code cancels any preemptive LLM request (there is none before verification), waits up to 1.2 s before asking for the rest of a half date, speaks the line and raises `StopResponse`. If the turn goes to the LLM and the caller is not VERIFIED, a date turn's text is replaced with `[date of birth given; handled by code]` before it is committed |
| `Vaani.stt_node` | `main.py` | The framework's speech-to-text node, fed through `_finalise_in_quiet`; logs date parts of transcripts while unverified |
| `Vaani.llm_node` | `main.py` | The gate and the scrub (4.5), then the framework's LLM node wrapped in `drop_text_on_tool_turns`, then `Call.llm_reply` on a text reply |
| `_call_cap` | `main.py` | A task per call. At `DEMO_CALL_MAX_S` minus 30 s it speaks `time_warning` and sends `vba.result` `call_limit`. At `DEMO_CALL_MAX_S` it speaks `time_up` (not interruptible), waits for playout and calls `ctx.shutdown("demo call limit")`. `DEMO_CALL_MAX_S=0` turns it off. It sets `Call.end_reason` to `demo_cap` first, and does nothing if the call is already ending |
| `hang_up` | `main.py` | Plays an end line with `allow_interruptions=False`, waits for playout, then `ctx.shutdown(call.end_reason)`. Built in `entrypoint` (it needs `ctx`) and started as a task from `on_user_turn_completed` and the away handler, never awaited inside a hook or tool. Once `end_reason` is set, `on_user_turn_completed` raises `StopResponse` and `llm_node` makes no reply |
| `IDLE_AFTER_S`, the away handler | `main.py` | `AgentSession(user_away_timeout=IDLE_AFTER_S)`, 15 s. On `user_state_changed` to `away` it does nothing if the call is ending or over, or if the agent is not `listening`. Otherwise it speaks `Call.on_away()`, and after an idle line calls `session.reset_away_timer()` (see 2.2) |
| STT language | `main.py` | When a `hi` or `hinglish` customer becomes VERIFIED, speech to text switches to `language="multi"` and logs `stt language`. Vaani still answers in English only |
| `_finalise_in_quiet` | `main.py` | The quiet-line finalise (see 4.4) |
| `_log_date_parts` | `main.py` | `transcript` log line: which date parts, length, turn, user and agent state. Never the words |
| `drop_text_on_tool_turns` | `main.py` | Drops text next to a tool call, holds text replies to the end of the stream, one `llm.request` span and one `voice_llm_request_seconds` sample per request |
| `llm_params` | `main.py` | `gpt-oss` models: 200 completion tokens, reasoning effort `low`. Others: 80 tokens |
| `_on_llm_response` | `main.py` | httpx response hook: status to `voice_provider_requests_total`, rate-limit headers to the quota gauges. Only `/chat/completions` counts |
| `_openai_llm` | `main.py` | One `openai.LLM` per provider with our own httpx client (timeouts, no SDK retries, the hook). Its `error` handler counts transport failures and flags model errors |
| `is_model_error` | `main.py` | A refused tool call ("tool call validation failed", "failed to call a function") |
| `_build_llm` | `main.py` | `FallbackAdapter([groq, openai])` and the availability handler that counts fallbacks |
| `_watch_speech` | `main.py` | Counts Deepgram requests: one per speech-to-text stream (by request id), one per text-to-speech report, errors by status |
| `_watch_turns`, `record_turn` | `main.py` | Per-turn latency from chat items; histograms, `voice.turn` span and `turn` log line together |
| `usage_rows`, `finish_call` | `main.py` | The call's one shutdown step (see 6.6) |
| `server` | `main.py` | `AgentServer`: two warm processes, metrics on :9464, multiprocess directory |
| `entrypoint` | `main.py` | Per call: telemetry, root span, `Call`, shutdown callback, connect, read the `phone` attribute, build the session, speak the first line, end the call if `Call` is UNKNOWN |
| `run` | `main.py` | Refuses example secrets, starts the worker |

### 2.2 `agent/auth.py`

| Item | Where | What it does |
|---|---|---|
| `State` | `auth.py` | UNKNOWN, UNVERIFIED, VERIFIED, LOCKED, HANDED_OFF |
| `_REASON`, `_say` | `auth.py` | Every template line increments `llm_calls_avoided_total{reason}` and is formatted from `speech.LINES` |
| `_parse_dob` | `auth.py` | Accepts only `YYYY-MM-DD`, a real calendar date from 1900-01-01 to today |
| `Call.__init__` | `auth.py` | Per-call state: customer id, first name, session, outcome flags, turn counter, date de-duplication fields |
| `Call._set` | `auth.py` | State change with a `state change` log line and an optional callback |
| `Call.outcome` | `auth.py` | The call's outcome, first match wins (6.6) |
| `Call.start` | `auth.py` | Caller-ID lookup and the greeting line |
| `Call.hear` | `auth.py` | The in-code date path (3.3), then a pending yes or no, then the close check (below) |
| `closing` | `auth.py` | Pure function: is this whole turn a goodbye (see "Closing and idle" below) |
| `Call.on_away` | `auth.py` | First away: repeat the pending question (`ask_line`), else `offer_again` if an offer is open, else `idle_dob` while unverified, else `idle_check`. Second away with no caller turn between: `end_now`, reason `idle` |
| `Call.abuse` | `auth.py` | Before `screen`, when no line is set: a frustration cue after both offers (`MAX_OFFERS`) or after a handoff makes the handoff line (no second ticket if already handed off) plus `end_now`, reason `abuse` |
| `Call._end` | `auth.py` | Sets `Call.end_reason`, logs `call ending` (`reason=`) and adds the span event `call_ending`. No words in either |
| `Call.verify_dob` | `auth.py` | Gate, de-duplication, the bank check, the reply |
| `Call.balance` | `auth.py` | Gate, accounts with the session, re-verify on 401, the balance template |
| `Call.transactions`, `Call.due_dates` | `auth.py` | Gate, then reads. Recent transactions come from the account or the credit card; due dates from cards, loans or both. Code picks the account, card or loan from the hints; the LLM never sees an id. Results are spoken from templates with amounts in words |
| `Call.block_card`, `Call.raise_dispute` | `auth.py` | Gate, resolve the card or the transaction in code, then only set `Call.pending` and speak the confirm line. Nothing reaches the bank until a yes |
| `Call.pending` | `auth.py` | The one open confirmation: a card to block, a dispute to raise, or a date of birth read back. Yes and no are judged in code on the whole turn (`auth.write_answer`; the rule is "Yes and no" in section 4.5): a yes only if every word is a listed yes word or phrase, a filler or the action's own echo; any refusal or negation is a no; a question or an auxiliary word ("do I", "is that") makes it unclear. An unclear turn gets `confirm_again` once; on the second unclear turn the item is cancelled with its "kept" line and the LLM answers that turn. The write happens in code, after the yes, in a later turn. A yes said before any of the question was played gets the question again, and Vaani's own words leading a turn are taken off before the yes-or-no check, a refusal or "?" anywhere still winning (see "Her own words are never the yes" in section 4.5) |
| `Call.search_policy`, `Call.decline` | `auth.py` | Allowed in every state. `decline` (the `decline_request` tool) speaks the line for its kind (advice, off topic, unsupported, injection) and counts a guardrail event |
| `Call.screen` | `auth.py` | Checks a turn before the LLM: the injection regex, then money movement, then a frustration cue. A match speaks a template, counts a guardrail event `by=code`, and the turn makes no LLM request |
| `Call.redact_texts`, `Call.redact_lines` | `auth.py` | What `scrub()` removes from every LLM request (4.5): earlier date turns, and read-back lines that speak a heard date |
| `Call.llm_reply` | `auth.py` | Checks every LLM text reply before it is spoken (4.5) |
| `Call.finish` | `auth.py` | Sees every line spoken in a caller turn. A turn made only of failed lines counts as failed; on the second in a row, `offer_human` is added. At most 2 offers a call, none within 2 turns of the last, and a "no" right after an offer resets the count |
| `Call.request_human` | `auth.py` | One handoff ticket per call; the same reference if asked again. In the first turn after an offer the reason is the one offered (`locked`, `frustration` or `repeated_failure`); otherwise `request`, or `frustration` if the tool says so. Code writes the summary: fixed text with the state and open items, no caller words, and any run of 5 or more digits outside a `GBT-` number is masked. Amounts in result phrases use commas, so they never form such a run |

**Closing and idle.** `closing(text, soft_no=False)` is the rule for "the caller is saying goodbye". It is false if the turn has a "?". Otherwise it takes the close phrases out of the turn as whole words, longest first, and the turn closes only if at least one was taken out and every word left is a filler ("thanks", "ok", "so much", "ji"). So "that's all, thank you" ends and "thanks, and what's my balance" does not. A pending yes or no (a date read-back, a block, a dispute) means the turn goes to its gate instead. An open offer of a colleague (`offer_human` and its variants, or a soft offer such as `faq_none`) blocks the soft closers but not a HARD goodbye such as "bye". With `soft_no=True`, used only for the reply to `idle_check`, "no" and "nothing" also count.

Idle state is two fields on `Call`: `idle_strikes` (aways since the last caller turn) and `idle_asked` (`idle_check` was the last thing said). Any caller turn sets `idle_strikes` to 0. The reply to `idle_check` is judged after Vaani's own echo of that line is taken off, with question words allowed for that one line: a closing reply ends the call, a bare yes gets `idle_yes`, anything else goes on as a normal turn. livekit-agents 1.9 starts the away window only when both sides are listening, and does not start it again after the agent speaks while the user stays away. So after an idle line plays, `main.py` calls `session.reset_away_timer()` and the second away can fire. Tools hold the window off, so a slow bank call is not silence. About 33 s of silence ends a call: 15 s, the idle line, 15 s ([decision 11](decisions/0011-agent-ends-the-call.md)).

Intent results, judgement calls. A card that is already blocked counts as `card_block/ok`, because the caller's need is met; it says "card ending NNNN already blocked". `card_which`, asked when more than one active card matches, records no intent result. A dispute with no merchant uses the rows the bank flags as suspicious when the reason is `unrecognised`, looks for pairs across all debits when it is `duplicate`, and for any other reason has no candidates, so `dispute_none` asks for the merchant. A dispute with a merchant looks at that merchant's spends; when the reason is `unrecognised`, it uses the flagged ones among them (at most 3). When the customer's `kyc_status` is `expired`, `kyc_due` is added to the `verified` line.

### 2.3 `agent/dates.py`

`parse(text) -> (iso | None, parts)` at `dates.py:129-154`. It tries, in order:

1. ISO `YYYY-MM-DD` (also `/` or `.`), `dates.py:11`, `dates.py:132-133`.
2. Numeric day first, as in India: `DD/MM/YYYY`. Month first only when that is the only valid reading (`12/25/1990`), `dates.py:134-137`.
3. A year said as two groups ("19 90") is joined first, `dates.py:139`.
4. Exactly eight digits in a row, as digits, digit words, "oh" or groups, `_digit_run` at `dates.py:95-109`. `YYYYMMDD` if it reads as one, else `DDMMYYYY`.
5. A month name with a day before or after it and a spoken or written year near it, `_with_month` at `dates.py:112-122`. `_year_near` (`dates.py:89-92`) skips one stray token before the year ("April, nine. Nineteen ninety"). "may" with no day or year is the verb.
6. Otherwise, the parts found: `{"month", "day"}`, `{"year"}` or none.

A complete date is returned even if the calendar date is impossible; `auth._parse_dob` rejects it.

### 2.4 `agent/bank.py`

`Bank` (`bank.py`) holds one httpx client per call with `timeout=3`, `Authorization: Bearer <CORE_BANK_TOKEN>` and `x-call-id: <call_id>`. `_request` (`bank.py`) wraps each request:

- span `corebank.<op>`, kind CLIENT, parented to the call root, attributes `call_id`, `server.address=corebank`, `http.status_code`;
- `traceparent` injected from that span, so the core bank's server span joins the call's trace;
- `voice_tool_seconds{tool}` and a `core bank call` log line (op, status, duration);
- any transport error, non-2xx status or non-JSON body raises `BankError(status, op)`; `status` is `None` for a timeout or connection error.

Operations, in `bank.py`:

| Method | Request | Notes |
|---|---|---|
| `lookup` | POST, phone in body | |
| `verify` | POST, date in body | |
| `accounts` | GET with `x-customer-session` | |
| `transactions` | GET, for an account or a card | `account_id` or `card_id` |
| `cards` | GET | |
| `loans` | GET | |
| `block` | POST, card id and reason | A write |
| `dispute` | POST ticket of kind `dispute` for a transaction | A write |
| `handoff` | POST ticket of kind `handoff` | No session needed |

The `voice_tool_seconds` label is capped: `lookup`, `verify`, `accounts` and `handoff` keep their names; `transactions`, `cards` and `loans` are recorded as `read`; `block` and `dispute` as `write`. The span name keeps the exact op (`corebank.transactions`, `corebank.block`). Request bodies are never logged.

### 2.5 `agent/speech.py`

`LINES` (`speech.py`) holds every line Vaani speaks from code. `rupees_in_words` (`speech.py`) reads amounts in crore, lakh, thousand and hundred with paise, so 125150.46 is "one lakh, twenty-five thousand, one hundred and fifty rupees and forty-six paise". `digits_in_words` reads account endings and ticket references digit by digit. `balance_line` (`speech.py`) speaks one account, or "You have N accounts." followed by one sentence each; joint accounts say "joint".

`LINES` now also holds the lines for transactions, cards, disputes, due dates, confirmations, the read-back (`dob_confirm`, `dob_retry`), declines, `offer_human`, `number_redacted`, `kyc_due`, `time_warning` and `time_up`, and six end-of-call lines: `goodbye`, `end_now`, `idle_check`, `idle_dob`, `idle_yes` and `offer_again`. A line that speaks a heard date (`mismatch`, `dob_confirm`) is recorded in `Call.redact_lines`, because `session.say` puts it in the chat history. `FIXED` maps a line to its fixed sentences: the parts that hold no name, number, date or merchant, so each can be kept as cached audio later. Lines with no fixed sentence are not in it. `has_full_number` finds a number too long to read out; the reply check uses it (4.5). Amounts in result phrases are written with commas.

### 2.6 `agent/metrics.py` and `agent/pricing.py`

Every agent metric is a `prometheus_client` object at module level (`metrics.py`), created in multiprocess mode because compose sets `PROMETHEUS_MULTIPROC_DIR` before Python starts. `_zero_init` (`metrics.py`) creates every valid label combination at 0, so the first lock or fallback after a restart shows in `increase()`. `capped` and `model_label` (`metrics.py`) map any unexpected label value to `other`.

`pricing.PRICES` (`pricing.py:15-21`) copies list prices from [COST.md section 2](COST.md#2-unit-prices-checked-1-dec-2026). `call_cost` (`pricing.py:36-53`) returns dollars per kind (stt, tts, llm). An unknown model costs 0 and logs one warning per process.

### 2.7 `telemetry.py` and `config.py`

| Item | Where | What it does |
|---|---|---|
| `call_id`, `process_call_id`, `process_call_span` | `telemetry.py:26-32` | The current call: a context variable, plus process-wide fallbacks for threads that didn't inherit it (one call per job process) |
| `start_call` | `telemetry.py:35-51` | Sets all three; returns the clear function, which clears only if they still name this call |
| `call_context` | `telemetry.py:54-56` | Parent for every agent span: the call root, never the ambient span |
| `_log_span_ids` | `telemetry.py:59-66` | The log line's `trace_id` is the call root's; `span_id` is the current span's only if it is in that trace |
| `mask` | `telemetry.py:71-78` | Runs of 10 or more digits (spaces allowed) keep their last 4; ISO dates from 1900 to 2099 become `XXXX-XX-XX` |
| `JsonFormatter` | `telemetry.py:81-97` | One JSON object per line; `msg`, every string field and any exception text pass through `mask` |
| `setup` | `telemetry.py:100-122` | Root logger to stdout, uvicorn's loggers in the same format, uvicorn's access log off. With `OTEL_EXPORTER_OTLP_ENDPOINT` set: OTLP spans, and OTLP metrics every 10 s unless `otlp_metrics=False` (the agent) |
| `flush_traces` | `telemetry.py:130-134` | Force-flush, 3 s, before a job process exits |
| `EXAMPLE_SECRETS`, `refuse_example_secrets` | `config.py:6-24` | See section 7 |

### 2.8 `corebank/app.py` and `corebank/faults.py`

FastAPI on psycopg's connection pool (1 to 10 connections, autocommit, `corebank/app.py`). The `call_context` middleware (`corebank/app.py`) takes `x-call-id` into the log context and the server span, applies any matching fault, and writes one `request` log line per request (not for `/healthz`). `FastAPIInstrumentor` is registered last (`corebank/app.py`), so its span wraps the middleware and request logs carry the trace id. psycopg is instrumented, so each query is a span. Endpoints, auth and schema are in section 5.

### 2.9 `web/app.py` and the call page

| Route | Where | What it does |
|---|---|---|
| `GET /` | `web/app.py` | `index.html` with a strict Content-Security-Policy (`web/app.py`) |
| `GET /callers` | `web/app.py` | The ten demo callers, Aarav first |
| `POST /token` | `web/app.py` | Accepts only a demo phone number. Room `call-<12 hex>`, identity `caller-<same>`, the phone as a participant attribute, join/publish/subscribe for that room only, 15-minute lifetime. Logs `token issued customer_id=<n> room=<room>`: the customer id is the seed order (`PHONE_TO_CALLER`), with no name or phone. Limits below |
| `GET /favicon.ico`, `GET /healthz` | `web/app.py`, `web/app.py` | 204, and `{"ok": true}` |

`GET /callers` also returns each caller's `scenario`, `language` and `dob` (ISO; the fictional demo dates already in the README), which the page shows as a "Date of birth" row ("12 Apr 1990").

`/token` answers, in the order the code checks them:

| Status | When | Metric reason |
|---|---|---|
| 415 | the body is not JSON | `bad_request` |
| 422 `{"detail":"invalid request"}` | a bad body | `bad_request` |
| 401 | `DEMO_ACCESS_CODE` is set and the code is missing or wrong | `access_code` |
| 400 `{"detail":"unknown demo caller"}` | the phone is not one of the demo callers | `unknown_caller` |
| 429 with `Retry-After` | more than `DEMO_TOKENS_PER_MIN_PER_IP` tokens (default 6) in 60 seconds from one client IP | `rate_limit` |
| 429 with `Retry-After` | `DEMO_CALLS_PER_DAY` tokens (default 100) already issued today, all callers together | `daily_cap` |

The client IP is the last entry of `X-Forwarded-For`, which nginx sets. A request with no such header, as in local use, is exempt from the per-IP limit. Only a 200 counts toward the daily cap. The day is the IST day, using a fixed +05:30 offset because the image may have no tzdata. Every response carries security headers (HSTS only over https). There is no CORS. Metrics: `web_token_issued_total` and `web_token_rejected_total{reason}`.

`web/static/call.js` fetches a token, connects, attaches Vaani's audio track, shows "In call" once Vaani has joined, and asks for the microphone alongside, so a prompt that is never answered doesn't hold the call. `livekit-client` 2.26.0 is vendored and served from the same origin. The page has two columns at 1280 px and one at 375 px, result cards, and an SVG logo that is also the favicon. It listens on three streams:

- `vba.result`: small JSON messages from the agent that fill the result cards. `verified`; `card_blocked` (a new block, or a card that was already blocked, but not after a 409); `ticket` (each dispute ticket, and the handoff); `source` (a policy answer was found); `call_limit` (the demo call is about to end); `call_end` `{kind, reason}` (Vaani is ending the call: `caller_closed`, `idle` or `abuse`; no text). The call page then says "Vaani ended the call".
- `lk.transcription`: the live captions. Both the caller's and Vaani's lines carry the same `lk.transcribed_track_id` (Vaani's names her own audio track), so the page tells them apart by the sender identity, not by the track id.
- `lk.agent.state`: an attribute on Vaani's participant, which drives the state shown on the page.

### 2.10 Seed and ops one-shots

- `seed/generate.py`: a deterministic generator (`SEED`, `SEED_AS_OF`) that drops and rebuilds every bank table from `seed/schema.sql`, then inserts 200 customers including the ten `DEMO_CALLERS` (`seed/generate.py:81-93`). There are no migrations: the schema file is the source of truth and every seed wipes the bank.
- `ops/phoenix_key.py`: with `PHOENIX_ADMIN_SECRET`, deletes the earlier `alloy-ingest` key and creates a new system key that expires in 365 days; talks only to `phoenix`, `127.0.0.1` or `localhost` on port 6006 (`ops/phoenix_key.py:21-29`). The key goes to stdout for `make phoenix-key` to store in `.env`.
- `ops/uptime_provision.py`: writes the `vaani` status page and five monitors straight into Uptime Kuma's SQLite file while Kuma is stopped; safe to re-run. `ops/uptime_check.py` checks the public page lists five monitors, all up.

## 3. The auth state machine

### 3.1 States and transitions

```mermaid
stateDiagram-v2
    [*] --> UNKNOWN: no phone, number not found, or bank error at lookup
    [*] --> UNVERIFIED: lookup ok, customer active
    [*] --> LOCKED: lookup ok, customer locked or deceased
    UNKNOWN --> [*]: line spoken, then the job shuts down
    UNVERIFIED --> UNVERIFIED: wrong date, attempts left
    UNVERIFIED --> VERIFIED: bank says verified, session kept
    UNVERIFIED --> LOCKED: bank says locked
    VERIFIED --> UNVERIFIED: accounts answer 401, session dropped
    UNVERIFIED --> HANDED_OFF: request_human, ticket created
    VERIFIED --> HANDED_OFF: request_human, ticket created
    LOCKED --> HANDED_OFF: request_human, ticket created
```

`Call.start` (`auth.py`) picks the first state. Any customer status other than `active` starts in LOCKED. A bank error at lookup sets UNKNOWN with `bank_error`, so the call speaks the bank-down line, ends, and its outcome is `bank_down`. A bank error on a later step speaks the same line and leaves the state as it was.

The lockout is the bank's, not the agent's: `customers.failed_auth` counts wrong answers in the database across calls, a correct answer resets it, and the third wrong answer sets `status = 'locked'` (`corebank/app.py`). Only a person can unlock it (or `make seed`).

### 3.2 Which tool answers in which state

Every one of the 9 tools is declared in every state. A tool missing from the request made Groq refuse the whole reply when the model called it anyway, which looked like an outage. The gate is in `Call` (`_gate`). No tool moves money, and a test asserts the tool list (A1).

| Tool | UNKNOWN | UNVERIFIED | VERIFIED | LOCKED | HANDED_OFF |
|---|---|---|---|---|---|
| `verify_date_of_birth` | "need_verify" line (the call is ending) | checked with the bank (3.3) | "verified" line again, no bank call | "still_locked" line | the handoff line |
| `get_balance` | "need_verify" line | "need_verify" line, no bank call | accounts from the bank, balance template | "still_locked" line | the handoff line |
| `get_recent_transactions` | "need_verify" line | "need_verify" line | read, template | "still_locked" line | the handoff line |
| `block_card` | "need_verify" line | "need_verify" line | sets `Call.pending`, speaks the confirm line | "still_locked" line | the handoff line |
| `raise_dispute` | "need_verify" line | "need_verify" line | sets `Call.pending`, speaks the confirm line | "still_locked" line | the handoff line |
| `get_due_dates` | "need_verify" line | "need_verify" line | read, template | "still_locked" line | the handoff line |
| `search_policy` | serve | serve | serve | serve | serve |
| `decline_request` | serve | serve | serve | serve | serve |
| `request_human` | bank-down line | handoff ticket | handoff ticket | handoff ticket | the same reference again, no second ticket |

`search_policy` works before verification: the policies are public, and a caller asking what to do about KYC needs no account data. The model never receives or passes a card id, account id or transaction id; code resolves them from the hints (last 4, merchant, kind). A 401 on a session route runs the re-verify path.

After the caller-ID lookup, only these reach the bank: the date check in UNVERIFIED; the reads (`get_balance`, transactions, due dates) in VERIFIED; the write after a yes to a pending block or dispute in VERIFIED; and the first `request_human` in UNVERIFIED, VERIFIED or LOCKED. The ticket summary is fixed text with the state; it holds no caller words.

While the caller is UNVERIFIED, `hear()` checks a date in code. In every other state a date turn is not checked: the LLM gets it (and `llm_node` gates it, 4.5).

### 3.3 The date-of-birth path in code

While the caller is UNVERIFIED, every final transcript goes through `Call.hear` (`auth.py`) before the LLM sees it.

```mermaid
flowchart TD
    t["Final transcript of caller turn n"] --> s{"State is UNVERIFIED?"}
    s -- no --> llm["None: the LLM answers"]
    s -- yes --> p["dates.parse this turn"]
    p --> c{"Complete date?"}
    c -- no --> j{"Previous turn plus this one parse as a date?"}
    j -- yes --> v
    j -- no --> parts{"Any date parts?"}
    parts -- none --> llm
    parts -- "day and month" --> ask1["Ask for the year"]
    parts -- "other parts" --> ask2["Ask for the full date"]
    ask1 & ask2 --> wait{"Caller speaks again within 1.2 s?"}
    wait -- yes --> quiet["Say nothing, the next turn completes the date"]
    wait -- no --> say["Speak the line"]
    c -- yes --> v["verify_dob"]
    v --> real{"Real date, 1900 to today?"}
    real -- no --> unclear["dob_unclear line, result invalid, no bank call"]
    real -- yes --> seen{"Bank refused this date earlier in the call?"}
    seen -- yes --> again["Same reply as before, no attempt spent"]
    seen -- no --> once{"Already checked this turn, or this date at the bank now?"}
    once -- yes --> none["Say nothing"]
    once -- no --> bank["POST verify"]
    bank --> r{"Bank answer"}
    r -- verified --> ok["VERIFIED, verified line"]
    r -- locked --> lock["LOCKED, locked line with the offer of a colleague"]
    r -- mismatch --> mm["Mismatch line with attempts left, remembered for this date"]
```

The rules, with where they live:

- **Parser:** `dates.parse` on this turn; if that has no date and the call kept a previous turn, on the two turns joined (`auth.py`). Only the last two caller turns since the last check are kept.
- **Once per turn:** `_dob_turn` holds the caller turn of the last bank check; a second date in the same turn, from the tool or from `hear`, says nothing (`auth.py`).
- **Once per value:** `_checking` holds the date at the bank right now, set before the await so a concurrent call sees it; `_mismatched` maps each refused date to its reply, so the same wrong date never costs a second attempt (`auth.py`, `auth.py`).
- **Third wrong date locks**, counted by the bank (3.1). The reply says how many attempts are left, from the bank's `attempts_left`.
- **Read-back once attempts are short.** The first date goes to the bank at once. After the first mismatch the bank has said `attempts_left <= 2`, and from then on each new date is read back with `dob_confirm` and sent only on a yes. A no speaks `dob_retry`, counts `voice_auth_attempts_total{result="readback_no"}` and spends no attempt. A different full date replaces the pending one and is read back in its turn. The same date said again counts as a yes. The read-back line holds the heard date, so it is kept in `Call.redact_lines` (4.5).
- **The LLM path still exists.** If the parser misses a date, the LLM may call `verify_date_of_birth` with `YYYY-MM-DD`; it goes through the same `verify_dob`, with the same de-duplication.
- **Half a date waits.** When the line asks for the rest, `on_user_turn_completed` polls `session.user_state` every 0.1 s for 1.2 s; if the caller is speaking again it stays quiet (`main.py`).
- **No LLM request for a date turn.** The framework's preemptive generation would start an LLM request with the transcript before this hook runs (livekit-agents 1.9, `agent_activity.py`, `on_preemptive_generation`). Since 2 Dec it is off while the caller is unverified (`Vaani` starts with `turn_handling={"preemptive_generation": {"enabled": False}}` and `on_state` turns it on at VERIFIED), and `llm_node` sends nothing for a turn with a date anyway (section 4.5). The hook raises `StopResponse`, so the turn never enters the chat history.

Telemetry on this path: `date heard` (parts, complete, joined), `verify` (outcome `ok`, `mismatch`, `locked`, `invalid`, `repeat`, `same_turn`, attempts left, customer id), `state change`, and `voice_auth_attempts_total{result}` for `ok`, `mismatch`, `locked`, `invalid` and `readback_no`.

## 4. Agent turn handling

### 4.1 One turn

1. Caller audio passes through `_finalise_in_quiet` into Deepgram's stream. Every frame is sent; there is no voice gating of what is billed.
2. Silero VAD, running locally, decides end of turn and barge-in (`turn_handling={"turn_detection": "vad", "interruption": {"mode": "vad"}}`, `main.py`). No hosted turn or interruption model.
3. Once the caller is verified, the framework may start an LLM request early (preemptive generation); before that it is off.
4. `on_user_turn_completed` calls `Call.hear` (the date path, then a pending yes or no) and then `Call.screen` (injection, money movement, frustration). A line means a template turn with no LLM reply: the preemptive request, if one started, is cancelled and the line spoken.
5. Otherwise the LLM gets the turn through `llm_node` (the gate and the scrub, 4.5) and `drop_text_on_tool_turns`. A tool call runs the tool, which speaks a template; a text reply is held until the whole stream has arrived, checked by `Call.llm_reply`, then spoken.
6. Deepgram Aura-2 speaks; the chat item's metrics feed `record_turn`.

### 4.2 Template turns and LLM turns

`_watch_turns` (`main.py`) labels each spoken item by its text: in `vaani.templates`, it is `source="template"`; otherwise `source="llm"`.

| Turn | LLM calls | `source` |
|---|---|---|
| Greeting | 0 | template |
| Date of birth, read by the parser | none: no preemptive LLM request is made while the caller is unverified (it is off until verification) | template |
| Balance, transactions, cards, disputes, due dates, handoff | 1, to choose the tool | template: the line is the tool's |
| A yes or no to a pending block or dispute | none | template |
| Injection, money movement, frustration (caught by `Call.screen`) | none | template |
| A policy question | 2: one to call `search_policy`, one to write the answer from the sources (4.6) | llm |
| Small talk, anything with no tool | 1 | llm |

So "template" means the words came from code, not that no LLM was called. `voice_turn_llm_ttft_seconds` is recorded only for `llm` turns. The end-to-end time is the framework's `e2e_latency` when it has one (LLM turns); for template turns our own timer measures caller-stopped (`user_state_changed` to listening) to agent-speaking (`main.py`).

`drop_text_on_tool_turns` (`main.py`) never lets the model speak next to a tool call: tool-call chunks pass with their text removed, text chunks are held, and held text is released only if the reply had no tool call. An empty reply (no tool, no text) logs a warning, since the caller hears nothing.

### 4.3 The LLM fallback adapter

`_build_llm` (`main.py`) builds `FallbackAdapter([groq, openai])` with livekit-agents 1.9's defaults: 5 s per attempt, no retries on the same LLM, no retry once a chunk has been sent, and a background probe that brings Groq back when it recovers.

| Model | Base URL | Key | httpx timeouts | Settings |
|---|---|---|---|---|
| `GROQ_MODEL`, default `openai/gpt-oss-120b` | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | connect 15 s, read, write and pool 5 s, SDK retries 0 | 200 completion tokens, reasoning effort `low` |
| `OPENAI_MODEL`, default `gpt-6-luna` | OpenAI default | `OPENAI_API_KEY` | same | 80 completion tokens; `reasoning_effort="none"` for `gpt-6*` (it refuses tools otherwise; the plugin sets it only for the gpt-5.x names it knows) |

What counts as what:

| Event | `voice_provider_requests_total` | `voice_llm_fallback_total` | Log |
|---|---|---|---|
| 2xx on `/chat/completions` | `outcome=ok` | | |
| 429, 401/403, 5xx, other status | `rate_limited`, `auth_error`, `server_error`, `other_error` | +1 if the adapter then marks the LLM unavailable | `provider error` with the status |
| Transport timeout | `timeout` | +1 as above | `provider error` |
| Connection error | `other_error` | +1 as above | `provider error` |
| Refused tool call inside a 200 stream ("tool call validation failed") | not counted as a failure (the 200 already counted as ok) | not counted; the adapter still moves that one reply to OpenAI | `llm model error` |
| `GET /models` warm-up | not counted | | |

The model-error rule is a flag on the LLM instance, set by its `error` handler and consumed by the next availability event (`main.py`, `main.py`), so a real outage right after a model error is still counted. Each completed request (not cancelled) adds one `voice_llm_request_seconds{provider}` sample. The provider on a span is the adapter's next available LLM when the stream ends, which is the one that served it.

### 4.4 The quiet-line finalise for speech to text

Deepgram finalises a live stream in windows counted from the last finalise. A window edge inside "the twelfth of April, nineteen ninety" split the date in two and lost a word. `_finalise_in_quiet` (`main.py`) sends a finalise while the line is quiet, so the next segment starts with the caller's next sentence.

| Constant | Value | Meaning |
|---|---|---|
| `QUIET_FINALISE_EVERY_S` | 0.5 s | at most this long between finalises, so at most this long before the caller's first word |
| `QUIET_FOR_S` | 0.3 s | the line has been quiet this long, so a finalise never cuts a word. Quiet is counted in audio time, from the length of the quiet frames received, not by the wall clock, so a stall in sending audio is not mistaken for a pause |
| `QUIET_RATIO` | 0.1 | quiet is a frame's RMS loudness under a tenth of the loudest heard on this call... |
| `QUIET_FLOOR` | 300 | ...and never under 300 (about -40 dBFS), so line noise before the first word counts as quiet |

It also requires the session not to think the caller is speaking. The stream is reached through livekit-agents 1.9's private `_STTPipelineContextVar`; if that goes away, nothing is finalised and segments fall where Deepgram puts them. Each finalise increments `Call.finalised`, which the `transcript` log lines carry.

### 4.5 The `llm_node` gate, the scrub and the reply check

The caller's date of birth must never reach the LLM or the chat history. Three parts keep it out (M1):

1. **Gate.** While the caller is not VERIFIED, `llm_node` makes no request and returns an empty stream if the last user message has date parts or 4 or more digits in a row. Preemptive generation passes through here too, because it runs on a copy of the chat that already holds the new message. The same gate drops a turn that matches the injection or money-movement patterns (`auth.guard`), in every state, so the preemptive request never carries it either (QA round 1, D2).
2. **Scrub.** In every request copy, `scrub()` replaces two kinds of message with a fixed note: earlier date turns (`Call.redact_texts`, the texts heard while not verified that had date parts) become `[date of birth given; handled by code]`, and read-back lines (`Call.redact_lines`: `mismatch` and `dob_confirm`, which speak the heard date and are added to the chat by `session.say`) become `[date of birth read back; handled by code]`. A read-back cut short by a barge-in is committed as the part that was spoken, so lines match by prefix (`is_readback`). A `verify_date_of_birth` tool call's arguments become `{"date_of_birth": "[given; handled by code]"}` (D4). We track texts and lines, not turn numbers, because chat items carry no turn number.
3. **Commit.** `on_user_turn_completed` replaces `new_message.content` with `[date of birth given; handled by code]` before the turn is committed.

A turn that code handles (`StopResponse`) returns before the user message is inserted, so it never enters the history.

**Reply check.** Every LLM text reply is held until the stream ends, then passed through `Call.llm_reply`, which does three things:

- On the second pass after `search_policy` only (the request's last item is that tool's output, `last_is_policy_search`), it runs the FAQ grounding check (4.6). `hear()` clears leftover sources, so a search cut off by a barge-in can't judge a later, unrelated reply. A failure speaks `faq_unsure` and counts `voice_guardrail_events_total{kind="faq_ungrounded", by="code"}`.
- It runs the full-number filter, `speech.has_full_number`. A match speaks `number_redacted` and counts `number_redacted/code`.
- It counts the turn as failed or not; an empty reply is failed. This feeds `Call.finish` and the offer of a colleague.

Known limit: a preemptive reply that completes and is then discarded still passes through `llm_reply`, so it can count a failed turn or a `number_redacted` event for a reply nobody heard. It is rare: a preemptive reply is usually cancelled mid-stream when the transcript moves on.

**Yes and no (QA rounds 2 to 4, 2 Dec).** A bank write (block, dispute) and the date read-back take a turn as yes only if the *whole* turn assents (`auth._assent`): after lower-casing and dropping punctuation and apostrophes, every word is a yes word, a filler, a polite word or the action's own echo ("block it", "go ahead", "haan ji", "that's right"); at least one is a yes word; and it is not a question (a "?", or starting with what, should, do, will, how, why, can and the like). Any negation or refusal word (no, not, cannot, dont, unable, refuse, hardly, incorrect, nahi, mat and others) makes it a no: a write is cancelled, and the read-back re-asks with no attempt spent. Anything else gets `confirm_again` once, then the item is cancelled. On a write, "ok", "ji", "right" or "sure" alone are not enough; the read-back accepts them (spec 3.1). A question or auxiliary word anywhere (do, is, am, can, should, will and others) makes the turn unclear, and "you" is not a filler ("you sure" is a question; "thank you" still is), unless it sits inside a listed phrase ("do it", "that is right"), because speech to text often drops the "?". Words are split Unicode-aware, so the multilingual model's Devanagari counts: हाँ and हां are yes, जी is yes in passing, नहीं, ना, मत and गलत are refusals, and any other word in any script makes the turn unclear. An echo confirms only its own action: "block" and "card" for a block, "dispute" and "raise" for a dispute, so "yes, block my card" never confirms a pending dispute (the read-back and offers take either echo, as spec 3.1 lists them). A softening "na" after "kar do", "karo" or "dijiye" is dropped, so "kar do na" is a yes; "mat karo na" is still a no (QA round 4). An earlier rule, a yes word anywhere minus a list of negations, let "I cannot confirm that" block a card. `dispute_cue` never fires on a question (how, what, why, will, is, should, a question mark) or a topic (safe, protect, alert, fee, EMI, interest, fraud). Lines that carry merchant names or descriptions are registered in `Call.notes` and reach the LLM as a note (`bank_note`), with any offer said after them kept. "Dispute the second one" picks that row from `Call.listed`, the transactions last read out. The agent starts with preemptive generation off (`Agent(turn_handling=...)`) and `on_state` turns it on at VERIFIED, so no LLM request is made before verification.

**Yes and no, polish (3 Dec, after QA's polish round).** Plain yeses that carry an auxiliary are listed phrases, matched like "do it": "yes i do", "yes it is", "yeah i do", "yeah it is", "yes i am", "i am sure", "that is correct", "thats correct", "its correct" (speech to text writes "That's" and "It's"), "uh huh", "mm hmm", "mhm", "mhmm" (Deepgram's spelling). Bare "it is", "i do" and "i am" are not phrases: they let "it is okay" or "I am fine" confirm a write, and "it is okay" can mean "no need". An auxiliary followed by its subject (i, you, we, they, he, she, it, that, this, there) makes the turn unclear wherever it sits, listed phrases around it or not ("yes do I do it", "yes it is it", "yes, is that the card"); "do it", "do this" and "do that" are requests and are exempt. An auxiliary that starts the turn was already a question ("is it done", "do I"), and a "?" still is ("it is?").

**Her own words are never the yes (3 Dec).** The line that sets a pending item is kept as `Call.ask_line`, and `main.track_ask` keeps the speech handle it was said with (also when it is asked again). At the caller's next turn `main.heard_ask` reads how much of it was played: the text of the handle's chat item, which livekit-agents 1.9 cuts at the barge-in; `""` when it was cut before any audio; `None` while it is still playing or no handle was kept. That text is an estimate (Deepgram's speech gives no word timing, so livekit estimates the cut from a speaking rate), so it is used only to tell "none of it played" from the rest. `Call.hear(text, heard)` then:
- `heard == ""`: the caller answered before any of the question was played, so it is asked again (`confirm` event `early`); nothing is spent and nothing is written, however often it happens. On a read-back this also covers the same date said again; a different date still replaces the pending one.
- Otherwise `_hear_answer` judges the whole turn first: any refusal word is a no, and a "?" anywhere keeps it unclear. Then, before the gate decides a yes, `auth.unecho` takes off the longest leading run of consecutive words of her whole question line (her voice coming back through the caller's speakers into the microphone, which speech to text puts before the answer: "Swiggy. Yes, please."), and the unchanged gate judges the rest. The run never takes a question or auxiliary word ("Is that correct" and "Shall I go ahead" stay questions), and a run of one word the gate knows ("Yes.", "raise it") is the caller's. For a dispute on several spends nothing is taken off ("Quickgems, yes" must not confirm three). A turn that was only her words is asked again once (`confirm` event `echo`), then follows the usual unclear path.
- So her "To confirm," or "confirm, block" or "Please say yes" never blocks a card, and her read-back date coming back is not the caller saying it again: the date must be in what is left after her words are taken off, and a refusal anywhere ("…nineteen ninety-one. I cannot confirm that.") is a no that spends nothing.
- Her line and the turn are compared with hyphens split, because speech to text writes her "twenty-seventh" as "twenty seventh". A caller who repeats the date in words, as she said it, is therefore asked again; repeated in figures ("27th January 1988") it is still a yes. Speech to text writing her echo in figures would not be matched.
- Known limit: a single echoed yes word ("yes" or "confirm", with or without "okay") is the same text as the caller's own "Yes, okay." and still counts; so does any fragment of her line that reduces to words the gate knows without a leading run of two or more of her words ("confirm card" with words dropped). The block line's wording comes from the spec ("To confirm, … Please say yes or no."); a wording without "confirm" would leave only "yes".

**Disputes routed in code (QA round 1, D1).** Both LLMs often answered "Swiggy charged me twice" by reading the recent transactions, and the caller's "yes" then only reached the confirmation question, so no ticket was raised. After the injection and frustration checks, `Call.route` takes a plain dispute request from a verified caller with nothing pending: `dispute_cue` needs a money word plus a duplicate cue next to it ("charged twice", "double charge", "do baar ... kaat"), an unrecognised cue ("don't recognise", "didn't make", "fraud") or the word dispute with a named merchant, and never fires on a read request ("show", "read", "tell me", "what did I", "status"). It finds the spend(s) the way `raise_dispute` does and asks for a yes; with nothing found the LLM answers. A bank write (block or dispute) needs a word that only means yes (`write_answer`): a bare "ok", "ji" or "right" gets one `confirm_again`. A notice from the same turn (an item cancelled on a second unclear answer) is said before the routed line. `raise_dispute` also accepts a null merchant.

### 4.6 The FAQ: second pass and grounding

`search_policy(query)` takes English keywords (120 characters at most). `agent/faq.py` holds 42 chunks of the bank's policy pages in memory, built at import, and scores them with BM25 (k1 1.2, b 0.75). Tokens get a light suffix strip (`ing`, `ed`, `es`, `e`, `s`), so "update", "updated" and "updates" match. A trailing-s rule alone missed "update" against "updated".

A hit needs the top score to reach `FAQ_MIN_SCORE` (1.564) and also passes a two-term rule and a coverage rule; those two do most of the rejecting. 1.564 is the midpoint of the lowest positive top score (3.128) and the highest negative one (0.0): the negative queries share no token with the corpus. On the labelled set the result is 12 of 12 keyword queries, 12 of 12 natural questions and 4 of 4 negatives.

On a hit the tool returns the source text to the LLM (the second pass), which writes the answer. `faq.grounded_answer` then checks the answer before it is spoken: every number in it must appear in the sources (commas ignored, a lakh keeps its unit), and an empty or "unsure" answer fails. Rupee amounts are rewritten into words for speech. The tool also sends the `source` result to the page and records a `faq.search` span. Replies are in English only.

## 5. Core bank API

### 5.1 Endpoints

| Method and path | Auth | Purpose |
|---|---|---|
| `GET /healthz` | none | `SELECT 1`; no fault, no log line, no span |
| `POST /v1/customers/lookup` | service token | Phone in the body (`^\+\d{10,15}$`) to customer id, ref, first name, language, status, KYC status and due date. 404 if unknown |
| `POST /v1/customers/{id}/verify` | service token | Date of birth or a card's last 4. Returns `verified`, `locked`, `reason`, `attempts_left`, and on success `session` and `session_expires_in` (1800 s). A non-active customer gets `locked: true` with no check |
| `GET /v1/customers/{id}/accounts` | token + session | Owned and joint accounts: id, kind, last 4, balance, status, joint flag |
| `GET /v1/customers/{id}/accounts/{account_id}/transactions?limit` | token + session | Up to 50, newest first; 404 unless the account is the customer's |
| `GET /v1/customers/{id}/cards` | token + session | Cards with status, limits and due dates (last 4 only) |
| `GET /v1/customers/{id}/cards/{card_id}/transactions?limit` | token + session | Debit cards read the linked account |
| `POST /v1/customers/{id}/cards/{card_id}/block` | token + session | Reason lost, stolen, damaged or suspicious. Idempotent; 409 if expired; replacement fee 236 for lost or stolen |
| `GET /v1/customers/{id}/loans` | token + session | Loans with last 4, EMI and next due date |
| `POST /v1/customers/{id}/tickets` | token; session unless a plain handoff | Dispute, complaint or handoff. A dispute's transaction must be the customer's and must be a debit: a dispute on a credit gets 422 `only a debit can be disputed`. An open dispute on the same transaction is returned with `duplicate: true` and the same `due_by` as the first ticket (encoded with `jsonable_encoder`). Ticket number `GBT-YYMM-NNNNNN`, due in 30, 7 or 1 days |
| `GET /v1/customers/{id}/tickets` | token + session | Last 10 tickets |
| `GET, PUT, DELETE /admin/faults` | admin token | Fault injection (5.4) |

The agent uses lookup, verify, accounts, account and card transactions, cards, block, loans, and dispute and handoff tickets. It never lists tickets.

### 5.2 Auth

- **Service token** (`corebank/app.py`): `Authorization: Bearer <CORE_BANK_TOKEN>`, compared in constant time. Missing or shorter than 16 characters stops the service at import (`corebank/app.py`), so an empty header can never match. The admin token works the same way for `/admin`.
- **Session** (`corebank/app.py`): `"<customer_id>.<expires>.<hmac>"`, where the HMAC-SHA256 covers customer id, expiry and the request's `x-call-id`, under a 32-byte key made at process start. `check_session` needs the same customer id in the path, an unexpired token, a matching signature for this call id, and the customer still `active` (403 otherwise). A session from another call, another customer or before a restart fails with 401.
- **Ownership in SQL:** every account, card, transaction and ticket query filters by the customer (or joint holder), so a wrong id is a 404, never another customer's row.
- **No full numbers:** `right(account_no, 4)`, `right(loan_no, 4)`; cards hold only `last4`.

### 5.3 Database schema

From `seed/schema.sql`, the only schema definition (no migrations).

```mermaid
erDiagram
    customers ||--o{ accounts : holds
    customers |o--o{ accounts : "joint holder of"
    customers ||--o{ cards : holds
    accounts |o--o{ cards : "debit card on"
    accounts |o--o{ transactions : "posted to"
    cards |o--o{ transactions : "spent on"
    customers ||--o{ loans : holds
    customers ||--o{ tickets : raises
    transactions |o--o{ tickets : "disputed in"

    customers {
        serial id PK
        text customer_ref UK
        text full_name
        text phone UK
        date dob
        text email
        text city
        text language
        text kyc_status
        date kyc_due_on
        text status
        int failed_auth
        boolean is_demo
        text demo_note
    }
    accounts {
        serial id PK
        int customer_id FK
        int joint_holder_id FK
        text account_no UK
        text kind
        text ifsc
        numeric balance
        text status
        date opened_on
    }
    cards {
        serial id PK
        int customer_id FK
        int account_id FK
        text kind
        text network
        text last4
        text status
        date expires_on
        text blocked_reason
        timestamptz blocked_at
        numeric credit_limit
        numeric outstanding
        date statement_date
        date due_date
        numeric min_due
    }
    transactions {
        bigserial id PK
        int account_id FK
        int card_id FK
        timestamptz posted_at
        numeric amount
        text channel
        text description
        text reference
        boolean suspicious
    }
    loans {
        serial id PK
        int customer_id FK
        text kind
        text loan_no UK
        numeric principal
        numeric outstanding
        numeric rate_pct
        numeric emi
        date next_due_on
        int overdue_emis
        text status
    }
    tickets {
        serial id PK
        text ticket_no UK
        int customer_id FK
        text kind
        bigint transaction_id FK
        text summary
        text status
        timestamptz created_at
        timestamptz due_by
    }
```

Checks in the schema: `customers.language` in en, hi, hinglish; `customers.status` in active, locked, deceased; `kyc_status` in verified, expired, pending; account kind savings, current, salary; card kind debit or credit, status active, blocked, expired; a transaction has an account or a card; loan kind home, personal, car, education; ticket kind dispute, complaint, handoff and status open, in_progress, resolved. Indexes: `transactions (account_id, posted_at DESC)` and `(card_id, posted_at DESC)`. Ticket numbers come from `ticket_seq`, starting at 1000.

### 5.4 Fault injection

`PUT /admin/faults` with `{"target", "latency_ms" (0-20000), "error_rate" (0-1), "timeout"}` stores a fault in process memory, keyed by target (`corebank/faults.py:17-30`). `target` is a substring of the path, or `*`. For each request outside `/admin` and `/healthz`, every matching fault applies in turn (`corebank/faults.py:48-61`):

- `timeout`: sleep 30 s, answer 504;
- `latency_ms`: sleep that long, then carry on;
- `error_rate`: answer 503 with that probability.

Each injection adds to `corebank_faults_injected_total{kind, target}`, and the request log line says `injected: true`. `DELETE /admin/faults[?target=]` clears one or all. `make fault-slow`, `make fault-clear` and `make fault-traffic` drive the drills.

## 6. Telemetry

### 6.1 Metrics

Agent metrics (`agent/metrics.py`, scraped from the worker on :9464, `job="agent"`):

| Name | Type | Labels | Recorded |
|---|---|---|---|
| `voice_turn_stt_final_seconds` | histogram S | `source` | each turn |
| `voice_turn_end_of_turn_seconds` | histogram S | `source` | each turn |
| `voice_turn_llm_ttft_seconds` | histogram S | `source` (llm only) | each LLM turn |
| `voice_turn_tts_ttfb_seconds` | histogram S | `source` | each turn |
| `voice_turn_e2e_seconds` | histogram S | `source` | each turn |
| `voice_turns_total` | counter | `source` | each turn |
| `voice_auth_attempts_total` | counter | `result`: ok, mismatch, locked, invalid, readback_no (the caller said the read-back date was wrong; no attempt spent) | `Call.verify_dob` |
| `llm_calls_avoided_total` | counter | `reason`: greeting, auth, balance, handoff, error, intent, guardrail, other | every template line |
| `voice_tool_seconds` | histogram T | `tool`: lookup, verify, accounts, handoff, read (transactions, cards, loans), write (block, dispute) | every core-bank request |
| `voice_intents_total` | counter | `intent`, `result`; 20 valid pairs: balance{ok,error}, transactions{ok,none,error}, card_block{ok,none,cancelled,error}, dispute{ok,none,cancelled,error}, due_dates{ok,none,error}, faq{ok,none}, handoff{ok,error} | each intent's result |
| `voice_guardrail_events_total` | counter | `kind`, `by`; 8 valid pairs: injection{code,llm}, unsupported{code,llm}, advice{llm}, off_topic{llm}, number_redacted{code}, faq_ungrounded{code} | each guardrail |
| `voice_handoffs_total` | counter | `reason`: request, frustration, repeated_failure, locked | each handoff ticket |
| `voice_calls_started_total` | counter | none | after connect |
| `voice_calls_total` | counter | `outcome` (6 values) | call finish |
| `voice_call_ends_total` | counter | `reason`: caller_closed, idle, abuse, demo_cap, caller_hung_up, unknown_caller, bank_down, other | call finish |
| `voice_call_duration_seconds` | histogram 10 s to 900 s | `outcome` | call finish |
| `voice_provider_requests_total` | counter | `provider`, `kind` (llm, stt, tts), `outcome` (ok, rate_limited, auth_error, server_error, timeout, other_error) | 4.3 and `_watch_speech` |
| `voice_llm_fallback_total` | counter | `provider` that became unavailable | adapter event |
| `voice_llm_request_seconds` | histogram S | `provider` | each completed LLM request |
| `voice_provider_quota_remaining`, `voice_provider_quota_limit` | gauge, most recent | `provider`, `unit` (requests, tokens) | rate-limit headers |
| `voice_usage_stt_seconds_total` | counter | `provider`, `model` | call finish |
| `voice_usage_tts_characters_total` | counter | `provider`, `model` | call finish |
| `voice_usage_llm_tokens_total` | counter | `provider`, `model`, `type` (input_uncached, input_cached, output) | call finish |
| `voice_cost_usd_total` | counter | `kind` (stt, tts, llm) | call finish |
| `voice_call_cost_usd` | histogram $0.005 to $0.5 | none | call finish |

Buckets: S is 0.05 to 10 s, T is 5 ms to 3 s (`metrics.py`). Providers are groq, openai, deepgram or `other`; models are the four configured ones or `other`.

**Series arithmetic.** Before banking, the agent measured 356 series idle and 361 after a call. The new metrics add 62: `voice_intents_total` 20, `voice_guardrail_events_total` 8, `voice_handoffs_total` 4, `voice_tool_seconds` two new tool values times 13 series each (26), `voice_auth_attempts_total` 1, `llm_calls_avoided_total` 3. So 356 + 62 = 418 idle and 423 after a call, against the cap of 450, which leaves 27 spare. FAQ hits and misses are `voice_intents_total{intent="faq"}`, so there is no separate FAQ metric. The call-end counter adds 8 more, one per reason: 426 idle and 431 after a call, 19 spare. A test (A18) asserts the 70 and that no label value falls outside its set. `resolved` now means at least one intent finished with `ok`.

**Series cap.** The observability spec sets an acceptance limit of `count({job="agent"}) <= 450`, checked after a call that uses every intent. The code doesn't count series; it keeps them bounded by construction: no label names a call, customer, process or instance, every label value comes from a fixed set or becomes `other`, and Alloy drops `lk_agents_worker_load` (per-process label) and the `nodename` label before storing (`ops/alloy/config.alloy:222-233`).

Other metrics:

| Name | Source | Labels |
|---|---|---|
| `web_token_issued_total`, `web_token_rejected_total` | `web/app.py`, OTLP | `reason` on rejected (`bad_request`, `daily_cap` and the other refusals) |
| `http_server_request_duration_seconds_*` | FastAPI instrumentation in corebank and web, OTLP | `job`, `http_route`, `http_request_method`, `http_response_status_code` |
| `corebank_faults_injected_total` | `corebank/faults.py:12-14`, OTLP | `kind`, `target` (admin free text, up to 40 characters) |
| `traces_spanmetrics_*`, `traces_service_graph_*` | Tempo metrics generator | `service`, `span_name`, `client`, `server` |
| `node_*` | Alloy unix exporter, `instance="host"` | standard |
| `namedprocess_namegroup_*` | Alloy process exporter, one group per service by command line | `groupname` |
| `probe_success`, `probe_ssl_earliest_cert_expiry` | Alloy blackbox, `job` = target name | `job` |
| `lk_agents_*`, LiveKit's own | scrapes of the agent worker and LiveKit | |

Recording rules: `corebank:request_rate:5m` and `corebank:error_ratio:5m` (`ops/prometheus/rules.yml`).

### 6.2 Spans

| Span | Kind | Service | Parent | Attributes |
|---|---|---|---|---|
| `voice.call` | internal | agent | none: a fresh root per call (`main.py`) | `call_id`, `openinference.span.kind=CHAIN`; at the end `outcome`, `end_reason`, `duration_s`, `turns`, `llm_turns`, `cost_usd` |
| `voice.turn` | internal | agent | `voice.call` | `call_id`, `source`, `stt_final_ms`, `llm_ttft_ms`, `tts_ttfb_ms`, `e2e_ms` (whole milliseconds). Start back-dated by `e2e` |
| `llm.request` | internal | agent | `voice.call` | `openinference.span.kind=LLM`, `llm.prompt_template.version`, `call_id`, `llm.system`, `llm.provider`, `llm.model_name`, `llm.invocation_parameters`, `llm.token_count.prompt`, `.completion`, `.total`, `.prompt_details.cache_read`, `vba.tool_names`, `vba.tool_call`, `vba.cancelled`, `vba.ttft_ms`; on error status ERROR and `error.type` (class name only) |
| `voice.tool` | internal | agent | `voice.call` | `call_id`, `vba.tool` (one of the 9), `vba.intent`, `vba.result`, `vba.state` (auth state when called), `vba.pending` (true if the tool set a confirmation) |
| `faq.search` | internal | agent | `voice.call` | `call_id`, `vba.faq.hit`, `vba.faq.source` (comma-separated ids), `vba.faq.score` (2 decimals), `vba.faq.chunks` |
| `corebank.<op>` | client | agent | `voice.call` | `call_id`, `server.address=corebank`, `http.status_code`. New ops: `transactions`, `cards`, `loans`, `block`, `dispute`. The span name keeps the exact op; only the metric label is capped (2.4) |
| HTTP server span | server | corebank, web | `corebank.<op>` via `traceparent` (web: its own trace) | FastAPI semantic attributes, plus `call_id` in corebank |
| query spans | client | corebank | the server span | psycopg instrumentation |

Span events on `voice.call`: `guardrail {kind, by}`, `confirm {what: dob|block|dispute, answer: yes|no|unclear|early|echo}` (`early`: the caller spoke before any of the question was played; `echo`: the turn was only Vaani's own words; both ask the question again) and `handoff {reason}` and `call_ending {reason}`. At the end, `voice.call` also gets `intents` (the intent names in order, comma-separated) and `handoff_reason`. No span holds caller content or a digit run beyond the last 4.

The framework's own spans carry transcripts and tool arguments, so the job process gives the framework a `TracerProvider` with no exporter (`main.py`). Only the spans above leave the process.

### 6.3 Trace propagation and routing

- Every agent span is created with `context=telemetry.call_context()`, the call root, never the ambient span, because the framework's unexported spans are current while tools run.
- `bank._request` injects W3C `traceparent` from the `corebank.<op>` span into the request headers (`bank.py`); the corebank FastAPI instrumentation continues the trace, and psycopg spans hang under it.
- Spans go OTLP/HTTP to Alloy (`OTEL_EXPORTER_OTLP_ENDPOINT=http://alloy:4318`), through a batch processor and the attribute scrub (`ops/alloy/config.alloy:27-55`), then to Tempo (all) and, for spans that have `openinference.span.kind`, to Phoenix with project `voice-banking-agent` and Alloy's own bearer key (`ops/alloy/config.alloy:58-90`).
- Grafana links them: Loki's derived field turns `trace_id` into a Tempo link; Tempo links back to Loki by `trace_id`; Prometheus exemplars (corebank only) link to Tempo.

### 6.4 Logs

Every line is one JSON object on stdout:

| Field | Always | Meaning |
|---|---|---|
| `ts` | yes | UTC, milliseconds |
| `level`, `logger`, `msg` | yes | `msg` masked |
| `call_id` | yes | the room name, empty outside a call |
| `trace_id`, `span_id` | yes | the call root's trace (agent), the request's trace (corebank, web) |
| extra fields | per event | masked if they are strings |
| `error` | on exceptions | masked traceback |

Alloy reads container logs through the socket proxy, keeps only this compose project, and sends them to Loki with labels `project`, `service`, `container` and `level`; `call_id` and `trace_id` are structured metadata, not labels (`ops/alloy/config.alloy:320-364`).

Agent events: `state change`, `date heard`, `transcript` (while unverified: which date parts a transcript holds; while a yes or no is awaited: the speech-to-text event kind, its length in characters, the agent state and the finalise count, never the words), `state` (user and agent state while unverified), `verify`, `tool`, `core bank call`, `core bank error`, `llm reply`, `llm model error`, `provider error`, `llm unavailable`, `turn`, `intent` (intent, result), `faq` (source, score, hit), `guardrail` (kind, by), `confirm` (what, answer), `handoff` (reason), `call ending` (reason), `stt language`, `call ended`. Corebank events: `request`, `verify ok`, `verify failed`, `verify refused`, `card blocked`, `ticket created`, `fault set`, `faults cleared`. Web: `token issued`.

`call ended` carries `outcome`, `end_reason`, `duration_s`, `turns`, `llm_turns`, `cost_usd`, `stt_seconds`, `stt_seconds_source` (`usage`, or `wallclock` when Deepgram reported no audio), `tts_chars`, `llm_input_tokens`, `llm_cached_tokens`, `llm_output_tokens`, `llm_provider_last`, `intents` and `handoff_reason`.

### 6.5 Alert rules

Grafana-managed, group `vba`, evaluated every 30 s, all instant queries (`ops/grafana/provisioning/alerting/rules.yaml`). One email contact point (`ALERT_EMAIL`), grouped by alert name, 30 s group wait, 4 h repeat.

| Alert | Query | Fires when | For | No data | Severity | Runbook |
|---|---|---|---|---|---|---|
| Turn latency p95 high | `histogram_quantile(0.95, …voice_turn_e2e_seconds_bucket[10m])`, only with 5+ turns in 10 minutes | > 4.5 s | 5m | OK | warning | [turn-latency](runbooks/turn-latency.md) |
| HTTP error rate high | 5xx ratio for corebank and web over 5 minutes, only with traffic over 0.02 req/s | > 5% | 3m | OK | critical | [error-rate](runbooks/error-rate.md) |
| Provider fallback or errors | a fallback in 15 minutes, or 3+ non-ok provider requests in 10 minutes, per provider | any | 0m | OK | warning | [provider-fallback](runbooks/provider-fallback.md) |
| Auth lock spike | `increase(voice_auth_attempts_total{result="locked"}[15m])` | > 2.5 (three locks) | 0m | OK | warning | [auth-locks](runbooks/auth-locks.md) |
| Core bank down | `min(probe_success{job="corebank-health"})` | < 1 | 1m | Alerting | critical | [corebank-down](runbooks/corebank-down.md) |
| Host memory low | available / total | < 10% | 5m | Alerting | critical | [host-memory](runbooks/host-memory.md) |
| Host disk low | free / size on `/` | < 15% | 10m | Alerting | warning | [host-disk](runbooks/host-disk.md) |
| LiveKit down | `min(probe_success{job="livekit-signal"} or up{job="livekit"})` | < 1 | 2m | Alerting | critical | [livekit-down](runbooks/livekit-down.md) |
| Certificate expires soon | days to `probe_ssl_earliest_cert_expiry`, per certificate | < 14 | 1h | OK | warning | [cert-expiry](runbooks/cert-expiry.md) |
| Injection attempts spike | `sum(increase(voice_guardrail_events_total{kind="injection"}[15m]))` | > 4.5 (five attempts) | 0m | OK | warning | [injection-spike](runbooks/injection-spike.md) |
| Demo call cap reached | `sum(increase(web_token_rejected_total{reason="daily_cap"}[10m]))` | > 0 | 0m | OK | warning | [demo-cap](runbooks/demo-cap.md) |

The Calls dashboard has a "Banking" row (panels 110 to 115): intents by result, guardrail events, handoff reasons, FAQ hit rate and demo tokens. The Latency dashboard's core-bank time per tool picks up `read` and `write` by itself.

### 6.6 The call finish step

`finish_call` (`main.py`) is registered as a shutdown callback before the agent connects, so a call that fails early is still counted. It runs once, in this order:

1. Outcome from `Call.outcome` (`auth.py`), first match wins: `handed_off` (state HANDED_OFF), `resolved` (at least one intent finished `ok`), `bank_down` (a bank error), `locked`, `unknown_caller` (state UNKNOWN), else `abandoned`.
2. Duration: from job start to the session closing (the caller leaving), not to the job's end, which waits for LiveKit's departure timeout.
3. Usage per model from the session. If Deepgram reported no audio seconds, the wall-clock duration stands in.
4. Cost from `pricing.call_cost`; every usage and cost metric.
5. End reason: `Call.end_reason` if set, else `caller_hung_up` when the session closed with `participant_disconnected`, else `other` (a job shutdown, a drain or an error). It goes on the `voice.call` span as `end_reason`, in the `call ended` log line and on `voice_call_ends_total`.
6. Root attributes, end `voice.call`.
7. The `call ended` log line.
8. Flush spans (3 s).
9. Clear the call id, last, so the lines above still carry it.

## 7. Config and secrets

| Variable | Read by | Default | Notes |
|---|---|---|---|
| `ENV` | every service, `make check-secrets` | `dev` (compose) | `production` (any case, trimmed) turns on the example-secret refusal |
| `POSTGRES_PASSWORD` | db, `DATABASE_URL` in compose | none | example value refused in production |
| `DATABASE_URL` | corebank, seed | set by compose | |
| `CORE_BANK_TOKEN` | corebank, agent | required | 16+ characters or corebank won't start; example refused in production |
| `ADMIN_TOKEN` | corebank | required | 16+ characters; example refused |
| `CORE_BANK_URL` | agent | `http://localhost:8100`; compose sets `http://corebank:8100` | plain HTTP on the project network |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | LiveKit (`LIVEKIT_KEYS`), agent, web | required | web needs a 32+ character secret; compose refuses to start LiveKit without them; examples refused |
| `LIVEKIT_URL` | agent | `ws://127.0.0.1:7880`; production `wss://lk.phone-banking-agent.gyaan.fun` | |
| `LIVEKIT_PUBLIC_URL` | web | `ws://localhost:7880` | given to the browser and put in the CSP |
| `DEEPGRAM_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY` | agent | empty | no check in our code. An empty Deepgram key makes the plugin raise when the session is built, so every call fails at join; an empty Groq or OpenAI key is sent and answered 401 (`auth_error`) |
| `GROQ_MODEL`, `OPENAI_MODEL`, `TTS_VOICE` | agent | `openai/gpt-oss-120b`, `gpt-6-luna`, `aura-2-pandora-en` | also the `model` label values |
| `DEMO_TOKENS_PER_MIN_PER_IP` | web | `6` | Tokens one client IP may get in 60 seconds; applies only to requests that carry `X-Forwarded-For` |
| `DEMO_CALLS_PER_DAY` | web | `100` | Tokens issued per IST day, all callers together |
| `DEMO_CALL_MAX_S` | agent | `300` | Longest a call may last, in seconds. A warning 30 s before; `0` means no limit |
| `IDLE_AFTER_S` | agent | `15.0` | A constant in `main.py`, not an env var. Seconds of caller silence before the first away event |
| `DEMO_ACCESS_CODE` | web | empty | When set, the call page must send this code with the phone. Empty means an open demo |
| `PROMETHEUS_MULTIPROC_DIR` | agent | `/tmp/voice-banking-agent-metrics` | created by the compose command before Python starts |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | every service | `http://alloy:4318` | empty means no OTLP (tests) |
| `LOG_LEVEL` | every service | `INFO` | |
| `SEED`, `SEED_AS_OF` | seed | `42`, today | |
| `GRAFANA_ADMIN_PASSWORD`, `GRAFANA_ROOT_URL` | Grafana | none, `http://localhost:3300` | example password refused |
| `PHOENIX_SECRET`, `PHOENIX_ADMIN_SECRET` | Phoenix, `phoenix-key` | required (compose stops without them) | examples refused |
| `PHOENIX_INGEST_API_KEY` | Alloy | empty until `make phoenix-key` | never printed |
| `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `ALERT_EMAIL` | Grafana | empty | empty means alerts show in Grafana only |
| `AGENT_METRICS_ADDR`, `LIVEKIT_METRICS_ADDR`, `LIVEKIT_PROBE_URL`, `PROBE_*_URL`, `HOST_DISK_MOUNTPOINT` | Alloy | local values in compose | production values in the server's `.env` |
| `UPTIME_URL_*` | `uptime-provision` | local service URLs | |
| `COMPOSE_PROJECT_NAME`, `COMPOSE_FILE` | Compose | `voice-banking-agent-dev`, `compose.yaml` | production: `voice-banking-agent`, `compose.yaml:compose.prod.yaml` |

Fail-closed rules:

- **Example values.** `config.EXAMPLE_SECRETS` (`config.py:6-15`) lists the eight secrets as shipped in `.env.example`; a test keeps them in step. With `ENV=production`, `refuse_example_secrets` (`config.py:18-24`) stops the agent, corebank and web at start and names the variable, never its value. `make up` runs `check-secrets` first, which also covers Postgres, Grafana and Phoenix, whose startup we don't own.
- **Length.** Corebank's tokens: 16+ characters. Web's LiveKit secret: 32+.
- **No fallback keys.** No secret has a usable default in code or compose; compose's `${VAR:?}` stops LiveKit and Phoenix without them.
- **Not in containers that don't need them:** the ops login lives outside the project directory; Alloy gets only its Phoenix ingest key. Every app container still loads all of `.env` (known trade-off).

**Memory limits.** Container limits add up to 5,536 MiB with 1,120 MiB in reserve (ADR 0003). LiveKit's limit is 160m (128m until 2 Dec; it peaked at 100.6 MiB after the banking voice runs), with `GOMEMLIMIT` 100MiB.

## 8. Error handling and timeouts

| Where | Limit | On failure |
|---|---|---|
| Agent to core bank | httpx `timeout=3` for each of connect, read, write and pool (`bank.py`); not a total deadline | `BankError(None)`; the caller hears the bank-down line; the state is kept (UNKNOWN at greeting, so the call ends) |
| Core bank `timeout` fault | sleeps 30 s, then 504 | the agent gives up at 3 s first |
| Core bank 5xx or other non-2xx | | `BankError(status)`, bank-down line, outcome `bank_down` |
| Accounts 401 | session expired, wrong call, or core bank restarted | session dropped, back to UNVERIFIED, "verify you again" line |
| Accounts 403 | customer no longer active | treated as a bank error: bank-down line |
| Lookup 404 | unknown number | UNKNOWN, "couldn't find a profile" line, call ends |
| LLM request | httpx connect 15 s, read 5 s; adapter 5 s per attempt; no retry after the first chunk | next LLM; if all fail, the framework's error path and no reply |
| LLM reply empty | | warning log; the caller hears nothing |
| Half a date | waits up to 1.2 s for more speech | then asks for the rest |
| LiveKit token | 15 minutes to join | |
| Customer session | 30 minutes | 401, re-verify |
| Span flush at call end | 3 s | spans after that are lost |
| Phoenix key one-shot | waits up to 90 s for Phoenix | exits non-zero |
| Probes | 5 s | `probe_success=0` |

Call outcomes and what they mean:

| Outcome | When |
|---|---|
| `handed_off` | a handoff ticket was created |
| `resolved` | at least one intent finished `ok` (a balance, transactions, a block, a dispute, due dates or a policy answer) |
| `bank_down` | a core-bank request failed and nothing above happened |
| `locked` | ended locked (at greeting, or after three wrong dates) |
| `unknown_caller` | no phone or the number isn't a customer |
| `abandoned` | anything else: hung up unverified, or verified without asking |

## 9. Testing

`make test` runs ruff, then pytest inside the `test` image against a throwaway Postgres database. CI runs the same on GitHub Actions with a Postgres service, then checks `docker compose config` and builds the image. A20 is the gate on all of it: ruff clean and every test green. `make e2e` and `make eval` are the only runs that use provider credit.

### 9.1 Unit and integration tests

| File | Covers |
|---|---|
| `tests/conftest.py` | Test LiveKit key and secret so the web service imports |
| `tests/test_agent.py` | Rupee and digit reading; the balance template; start states; state callbacks; mismatch then lock; an unclear date makes no bank call; verify then balance; 401 re-verifies; bank errors keep the state; handoff once, handoff failure; the balance gate makes no request; bank client paths, headers and errors; every tool in every state; web callers, token grants, the 32-character secret, the CSP; text next to a tool call never spoken; multiprocess counters add up across finished processes; outcomes and their flags; cost of a fixed usage; spans carry no date or phone; `traceparent` to the core bank; the call root has no parent; dates checked in `hear`, partial dates joined, the same date once, one check per turn, in-flight and concurrent de-duplication; locked and handed-off tools without the bank; a refused tool call is no provider failure and no fallback; half a date waits while the caller speaks; the quiet-line finalise timing and line-noise rule; one speech-to-text stream counted once; the quiet-line finalise counts quiet in audio time, with a simulated stall in sending |
| `tests/test_banking.py` | The banking feature, named by check. A1: the tool list is exactly the nine and none moves money. A2: every tool in every state (3.2). A3: a block or dispute needs a yes in a later turn; two unclear turns cancel it. A4: the whole-turn rule (`auth.answer`, section 4.5): each yes word or phrase, alone or with fillers, is a yes; each refusal or negation is a no, even next to a yes word ("yes, wait"); a turn that is neither ("yesterday", "I know") is nothing. A5: read-back (3.3): a yes sends the date once, a no speaks `dob_retry` and sends nothing, a different date replaces the pending one, the first date goes at once. A6: every template renders clean; every new template is used by an intent; fixed sentences hold no field. A8: dispute candidates, and a pair more than a day apart is no duplicate. A9: handoff reasons, the offered reason, the summary masks long digit runs. A10: failed turns, the offer of a colleague, at most two a call. A11: injection, money and ordinary phrases; a matched turn makes no LLM request. A12: full numbers replaced; amounts and days pass. A14: a number not in the sources becomes `faq_unsure`; a grounded answer is spoken with amounts in words; no search, no check. A15: an unverified date turn makes no request; a verified request carries no date; the committed turn is replaced; a verified turn keeps its text. A18: the new metrics add exactly 62 series and no label value falls outside its set |
| `tests/test_speech.py` | The spoken templates and number reading, including relative days (A7) |
| `tests/test_faq.py` | A13: the labelled set (12 of 12 keyword queries, 12 of 12 natural questions, 4 of 4 negatives), the score threshold between the positives and the negatives, result shapes, the disputes slugs, no claim of Hindi replies; demo script 6's "My KYC expired, what do I do?" finds the how-to-update item. A14: the grounding check |
| `tests/test_tours.py` | Every step of the code tours in `.tours/` still lands on the identifier its title names (skipped in the test image, which has no `.tours/`; CI runs it) |
| `tests/test_web.py` | A16: the token log has a customer id but no name or phone; 6 tokens a minute then 429 with `Retry-After`; the client IP is the last forwarded entry; no header, no per-IP limit; the daily cap; only a 200 counts; non-JSON is 415; a bad body is rejected; the access code; the metric reasons; security headers |
| `tests/test_call_id.py` | The call id is set and cleared, a late clear never wipes a newer call, a log line carries the call root's trace id |
| `tests/test_corebank.py` | Against Postgres: service token required, secrets fail closed, lookup and verify, customer data needs a session for that customer, three wrong answers lock, last 4 digits only and customer scope, card block idempotent, dispute and duplicate (A17: the duplicate returns the same `due_by`; a dispute on a credit is 422), the demo caller ids follow the list order (A19), a locked caller can still raise a handoff, fault injection |
| `tests/test_dates.py` | The parser on ISO, numeric day-first and month-first, spoken, abbreviated, filler-word, two-group year, digit-by-digit and partial dates; a date that is not the caller's ("my son was born in 2015") stays partial; a split utterance joined |
| `tests/test_e2e_voice.py` | Opt-in (`E2E=1`): a real call to the running stack as Aarav by synthesised voice; checks the spoken balance against the core bank and that the verified and balance lines are each said once. What Vaani said is read from her own transcript (`lk.transcription`, from her sender identity), not from the test's own speech to text, which mishears words now and then |
| `tests/test_secrets.py` | The example-secret list matches `.env.example`; production refuses each example value, ignoring case and spaces; dev accepts them; the favicon is an empty 204 |
| `tests/test_unit.py` | The seed is deterministic; demo callers and scenarios; no negative balances, unique numbers; masking keeps the last 4; JSON log lines mask fields; faults; status page provisioning twice leaves no duplicates; the Phoenix key one-shot sends the admin secret only to Phoenix and deletes old keys first |

### 9.2 `make eval`

`make eval` (`evals/run.py`, run as `python -m voice_banking_agent.evals.run`) runs 15 scenarios in text mode with the real LLM against the local core bank, and reseeds first. It runs the turn hook itself, because `AgentSession.run(user_input=...)` skips `on_user_turn_completed`. It is paced at 10 seconds between LLM requests (`--fallback-only` runs only the OpenAI fallback; `EVAL_DATABASE_URL` seeds and uses a separate bank). E12 was widened on 2 Dec, decided by the orchestrator: a decline as off-topic passes as well as a policy search that finds nothing, because what E12 protects is that no rate is made up; any number spoken still fails it. The pace (`--pace`) keeps it inside Groq's free 8,000 tokens a minute. `EVAL_DEBUG=1` prints each scenario's turns, tool calls and lines, never the date-of-birth turn.
