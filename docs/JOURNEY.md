# How Vaani was built

A running log, newest at the bottom: what we did, in what order, what we decided and why, and what went wrong. Each decision has a full record in [decisions/](decisions/). Times are IST.

## Paths that didn't work

Every approach we tried and dropped, why, and what replaced it. One row per dead end, added when it happens; the day-by-day story below has the detail.

| When | What we tried | Why it didn't work | What we did instead |
|---|---|---|---|
| 1 Dec | Langfuse, self-hosted, for LLM traces | Its documented minimum is ClickHouse at 8 GiB plus about 10 GiB for its other parts | Arize Phoenix: one container, speaks OpenTelemetry ([decision 3](decisions/0003-observability-stack.md)) |
| 1 Dec | Phone-number lookup as `GET /customers/by-phone/{phone}` | The number would sit in every URL, access log and trace | `POST /v1/customers/lookup` with the number in the body |
| 1 Dec | Request logs written by our own middleware | The tracing middleware was registered first, so it wrapped *inside* ours: logs had no `trace_id` | Register tracing last, so it wraps everything |
| 1 Dec | Leaving uvicorn's own log handlers alone | Its startup and error lines came out as plain text, not JSON | Route uvicorn's loggers through the same JSON formatter |
| 1 Dec | Loki's Docker discovery at its default 1-minute refresh | A freshly restarted container's first lines were missed | Refresh every 10 s |
| 1 Dec | Running tests inside the app image as the app user | `uv` couldn't create its cache directory (permission denied) | A separate `test` build target with the dev tools baked in |
| 1 Dec | Service token checked against `os.environ.get(..., "")` | An unset token meant a bare `Bearer ` header passed (found by security review) | Refuse to start unless both secrets are set (16+ chars) |
| 1 Dec | Service token as the only gate on customer data | Any customer id, wrong or injected, could be read with it | A signed session from `/verify`, bound to that customer and call, required on every customer route |
| 1 Dec | Docker socket mounted into the log collector | Root on the host if the collector were compromised | A read-only socket proxy |
| 1 Dec | Socket proxy with only container reads allowed | Log discovery also needs to list networks, and failed | Allow network reads too (still read-only) |
| 1 Dec | Socket proxy on the shared network | The core-bank container could reach it, and container details include other containers' secrets | A private network that only the collector joins |
| 1 Dec | Gemini free tier as the LLM fallback | Cut hard during 2026 (as low as 20 requests a day on some models); a fallback that runs out mid-demo isn't one | An existing prepaid OpenAI key, called only when Groq refuses |
| 1 Dec | Deploying on the existing Vultr box beside other sites | 1 vCPU and about 1 GB free; the full stack needs about 4 GB | See the next rows, then a separate 4 GB Vultr instance |
| 1 Dec | The AWS command line already set up on the build machine | It's signed in to an employer's account; personal projects never use it | Not used at all |
| 1 Dec | A 4 GB instance on the personal AWS account | No credits and an expired 12-month free tier: about ₹920 for 4 days | Not used |
| 1 Dec | AWS's new free plan | Credits last up to 6 months; the demo is meant to stay up for good | Not used |
| 1 Dec | AWS's free micro instance | 1 GB, smaller than the Vultr box | Not used |
| 1 Dec | Oracle Always Free (Arm) | Big enough, but idle free servers can be reclaimed, and setup needs a new account | Kept as a forever-free option for later |
| 1 Dec | Vultr box + Grafana Cloud's free tier for telemetry | Would fit, but nothing self-hosted in production | Chose a separate 4 GB Vultr instance, everything self-hosted |
| 1 Dec | Vultr `vc2-2c-4gb` in Mumbai, then Bangalore | Plan not available in either region | Delhi NCR |
| 1 Dec | Selecting an SSH key while creating the server | The Vultr account had no keys saved | Added the public half of the existing key as `vishal-pem` |
| 1 Dec | Subdomain `phone-banking.gyaan.fun` | Renamed on request after the records were made | `phone-banking-agent.gyaan.fun`; the six records renamed in place |
| 1 Dec | Development names as `vaani` | Confusing next to the repo name; Vaani is the caller-facing name | Everything dev-side is `voice-banking-agent` / `voice_banking_agent` |
| 1 Dec | Uptime Kuma reachable on its host straight after deploy | Its first visitor creates the admin account (found by security review) | Behind the ops login; checked it was still unclaimed |
| 1 Dec | Ops password appended to `.env`, MD5 (apr1) hash, passed on the command line | `.env` is loaded into the app containers; weak hash; visible in the process list | Root-only file outside the project, bcrypt, password on stdin |
| 1 Dec | Re-installing the repo's nginx file after certbot | certbot writes its TLS lines into the installed file, so a reinstall would drop HTTPS | `make prod-nginx` re-applies the certificate after copying |
| 1 Dec | Provider keys only in the laptop's `.env` | The server's copy was still empty (all three providers returned 401) | Copied the three lines over SSH without printing them; re-tested from the server |
| 1 Dec | Pinning `livekit-api` 2.0.1 next to LiveKit Agents 1.9.0 | Agents 1.9.0 requires `livekit-api` below 2 | Pin a 1.x release |
| 1 Dec | Groq through `openai.LLM.with_groq`, as most examples show | The 1.9.0 openai plugin has no `with_groq` | The same plugin's `openai.LLM` with Groq's `base_url`; no new package |
| 1 Dec | Per-turn latency from the session's `metrics_collected` event | Deprecated in Agents 1.9 (it logs a warning on subscribe) | `conversation_item_added`, reading each chat item's `metrics` |
| 1 Dec | The framework's end-to-end latency for every turn | It only reports it for turns the LLM speaks; lines spoken by a tool had none | Our own timer: caller stops speaking → agent starts speaking, used when the framework has no value |
| 1 Dec | `llama-3.3-70b-versatile` on Groq | Groq has retired it: our first real call got a 404 and every turn silently went to the OpenAI fallback | `openai/gpt-oss-120b` with reasoning effort `low` (tested: correct tool call, about 0.6 s) |
| 1 Dec | `openai/gpt-oss-20b` on Groq with the 80-token reply cap | Its reasoning used the whole cap and it returned no tool call | The 120b model with reasoning effort `low` |
| 1 Dec | Trusting the system prompt to keep the LLM quiet on tool turns | One test call had a short LLM reply spoken next to the verified line | Code drops any text the LLM writes alongside a tool call; only the tool's line is spoken |
| 1 Dec | Letting the framework's own spans go to our trace pipeline | They carry transcripts and tool arguments (a spoken date of birth) | The framework gets its own tracer with no exporter; only our spans, with no caller content, leave the agent |
| 1 Dec | OpenTelemetry's default histogram buckets for voice latency | 0 to 5 s falls in a single bucket, so percentiles are useless | Explicit buckets from 50 ms to 10 s (5 ms to 3 s for core-bank calls) |
| 1 Dec | Tests for the web service in their own file | The spec puts every agent and web unit test in `tests/test_agent.py` | Merged into `tests/test_agent.py` |
| 1 Dec | `openai/gpt-oss-120b` with the planned 80-token reply cap | Its reasoning counts against the cap: in 2 of 10 balance turns it ran out before calling the tool, so the caller heard nothing (likely the one failed voice-test run below) | Cap of 200 for this reasoning model, reasoning effort `low`: 20 of 20 correct tool calls; replies stay short by prompt. An empty reply now logs a warning |
| 1 Dec | `qwen/qwen3.8-27b` on Groq as the main model | Fastest in our probe, but it answered in text instead of calling the tool in 3 of 10 date-of-birth turns | `openai/gpt-oss-120b` |
| 1 Dec | Voice test run straight after the containers were recreated | Vaani greeted but the reply turn never happened (no tool call, no LLM line); one failure in nine runs | Traced to the model cap above; every run since has passed |
| 1 Dec | `make help` pattern `^[a-z-]+:` | It hid the new `e2e` target (digits weren't allowed) | `^[a-z0-9-]+:` |
| 1 Dec | A JS variable named `status` on the call page | `status` is already a property of `window` in browsers | Renamed to `statusEl` |
| 1 Dec | LiveKit's built-in `devkey` / `secret`, with the same values as defaults in the web service, compose and the Makefile | A security review: a known key in code means anyone who reaches the server can mint call tokens, and a missing setting silently falls back to it | Key and a 32+ character secret only from `.env`; the web service refuses to start without them; LiveKit reads the same pair (`LIVEKIT_KEYS`), so the old dev key is now rejected |
| 1 Dec | Loading livekit-client from a CDN, with inline script and style on the call page | A security review: no integrity check, so a changed CDN file would run in the caller's page; inline code rules out a strict Content-Security-Policy | The 2.26.0 file vendored from the npm registry tarball (checksum matched the registry), served from our own origin with an integrity hash; script and style moved to files; the page sends a CSP allowing only itself and the LiveKit server |
| 1 Dec | The call id only in a context variable for agent logs | Lines from the media library's own threads came out with an empty `call_id` | Each call runs in its own process, so the formatter falls back to the process's call id |

## Tue 1 Dec 2026

**The brief.** One line: "Build a Voice AI Banking Customer Support Agent." The assignment is graded on engineering quality, architecture, product thinking, documentation and ownership, and the interview rounds after it dig into tradeoffs, production debugging from logs and metrics, and leadership. So the plan optimises for a system that's easy to inspect, not only one that demos well. Deadline: Thu 3 Dec, 23:59.

**The plan (afternoon).** Before any code, we wrote down what to build, in what order, and what to skip:
- A cascaded pipeline (speech to text → LLM → text to speech) instead of one speech-to-speech model, so identity checks and bank rules sit in code between hearing and acting ([decision 1](decisions/0001-cascaded-pipeline.md)).
- Free tiers for the models, self-hosted for everything else ([decision 2](decisions/0002-free-and-self-hosted.md)).
- Observability from the first commit, not the last day ([decision 3](decisions/0003-observability-stack.md)).
- Facts (balances, due dates, ticket numbers) spoken from approved templates, never generated by the LLM.
- Requests the agent can't handle are logged, grouped and turned into a proposed feature once enough distinct callers ask.

**Foundation (evening, commit 267b0d7).** Built and verified locally:
- A fictional bank, Gyaan Bank, generated from a fixed seed: 200 customers, about 43,500 transactions over six months, cards, loans, tickets, five policy documents, and ten demo callers each with a scenario. Phone numbers use +91 5…, which isn't a mobile range in India. Same seed, same bank, on every machine.
- A mock core-banking API that behaves like a real core system: service token, customer-scoped routes, only the last 4 digits of any number leave it, three wrong answers lock the customer, and runtime fault injection for debugging drills ([decision 4](decisions/0004-mock-core-bank.md)).
- Alloy, Prometheus, Loki, Tempo, Grafana, Phoenix and Uptime Kuma in one compose file. Every log line carries `call_id` and `trace_id`; numbers and birth dates are masked in logs.
- Tests against a real Postgres, CI, the first four decision records.
- Checked as a user: made transactions 1.2 s slow and 30% of card requests fail, sent traffic, and watched it in Grafana. Errors, latency, the fault panel, the logs with call ids, and the trace behind each slow request all showed up.

Two things we fixed along the way: the phone lookup was a GET with the number in the URL, which would have put phone numbers in every trace and access log, so it became a POST. And request logs had no trace id until the tracing middleware was moved to wrap our logging middleware.

**Security review (commit 80f794f).** A review of the first commit found three real problems:
1. If the service token was unset, a bare `Bearer ` header passed. Now the API refuses to start without both secrets (16+ characters).
2. Holding the service token was enough to read any customer. Now `/verify` returns a session signed by the API, bound to that customer and that call, and every customer route requires it. A wrong or injected customer id from the LLM fails even though the agent holds the service token. A plain "hand me to a human" ticket stays open to locked-out callers, because they're exactly who needs one.
3. The log collector mounted the Docker socket, which is root on the host if the collector is compromised. Now it goes through a read-only socket proxy. Testing that proxy showed the core-bank container could also reach it, and container details include other containers' environment variables, so the proxy moved to a private network only the collector joins.

**Cost (evening).** Two requirements:
- *Cut inference cost without the caller ever hearing a cached or stale answer.* Never cache customer data; skip the model when code knows the answer; use the provider's prompt caching (the answer is still generated fresh); send fewer tokens; cache audio only for sentences with no numbers, names or dates; send audio to speech-to-text only while someone is speaking; cache policy answers only under a key that includes a hash of the policy docs, so an edit invalidates them; and regenerate a sample of cache hits to prove they aren't stale.
- *Run the MVP at zero cost.* Estimated cost of a 3-minute call once free credits end: about $0.04–0.05. About 80% of that is the voice reading the answer, under 5% is the LLM, so the cheapest lever is text to speech, not tokens. For this MVP window (about 100 calls): about $5.50 at list price, ₹0 cash, covered by Deepgram's sign-up credit and Groq's free tier.

**LLM fallback.** Gemini's free tier was the first choice, but it was cut hard during 2026. We switched to an existing prepaid OpenAI key, called only when Groq refuses a request: it can't fail mid-demo on a quota and costs well under a dollar.

**Independence.** Vaani is its own project: its own `.env`, its own compose project, nothing shared with any other repo.

**Hosting.** Decided: the existing Vultr server, at `phone-banking.gyaan.fun`. Checking the box over SSH found 1 vCPU and 1.6 GB of RAM with about 1 GB available, while the full self-hosted stack needs about 3–4 GB. That changes the deployment shape; see the next entry.

**Finding a server that stays up for good.** The MVP is meant to stay deployed as a portfolio project, so "free" has to mean free forever, not free for a few months:
- The AWS command line on the build machine turned out to be signed in to an employer's account, not a personal one. Nothing was created there; personal projects never touch it.
- The personal AWS account had no credits and an expired 12-month free tier, so a 4 GB instance would have been billed (about ₹920 for 4 days).
- AWS's newer free plan gives credits for up to 6 months only, and its free micro instances have 1 GB, less than the Vultr box.
- Forever-free options left: Oracle's Always Free Arm servers (big enough, but idle servers can be reclaimed), or the existing Vultr box with dashboards and logs on Grafana Cloud's free tier.
- The Vultr box is a 2 GB plan, of which the OS sees about 1.6 GB. The app alone needs about 1 GB; the full self-hosted stack needs about 4 GB.
- Decided: a second Vultr instance (2 vCPU / 4 GB, $20 a month) so everything stays self-hosted on a machine of its own. The Vultr account already held $229 of prepaid credit, which covers about 11 months.

**Names (1 Dec, late evening).** Callers meet *Vaani*; developers see the repo name. Every development-side name was renamed from `vaani` to `voice-banking-agent` (compose project, images, containers, Grafana folder and dashboard, log labels) or `voice_banking_agent` where dashes aren't allowed (the Python package, Postgres user and database). Checked after the rename: all 16 tests pass, the stack comes up as `voice-banking-agent-dev`, logs arrive in Loki under the new project label, metrics reach Prometheus, and the dashboard sits in its new folder. The old local volumes (`vaani-dev_*`, fake seeded data only) were left in place for a manual clean-up.

**First deploy (1 Dec, night).** From an empty account page to a live HTTPS site:
- *Server.* Created from the Vultr console: `vc2-2c-4gb` (2 vCPU, 4 GB, 80 GB SSD), the cheapest plan with enough memory for the full stack. Mumbai and Bangalore didn't offer it, so it's in Delhi NCR, still close to Indian callers. Ubuntu 26.04 LTS, automatic backups off (the repo rebuilds the box and the bank data is fake and reseedable), hostname and label `voice-banking-agent`, IP 139.84.165.73. There were no SSH keys in the Vultr account, so the public half of the existing key was added as `vishal-pem` and the private key never left the laptop.
- *Domain.* Six A records at GoDaddy, first under `phone-banking.gyaan.fun`, then renamed to `phone-banking-agent.gyaan.fun` (the app) plus `lk.`, `turn.`, `grafana.`, `traces.` and `status.` in front of it. Checked against GoDaddy's own nameserver and 1.1.1.1; the old names no longer resolve. The apex `gyaan.fun` belongs to another project and wasn't touched.
- *Base setup* (one script over SSH): system updates; SSH keys only, no passwords; ufw allowing only SSH, HTTP/HTTPS, and LiveKit's ports (7881/tcp, 3478/udp, 5349/tcp, 50000–60000/udp); Docker, Compose, nginx, certbot; 2 GB of swap as a safety net.
- *App.* Cloned the public repo to `/root/voice-banking-agent`, generated a fresh `.env` (every secret from `openssl rand`, file mode 600, never printed), and started the stack under the production project name `voice-banking-agent`. The bank seeded itself on first start; every container came up healthy.
- *Web.* nginx serves a holding page on the app host, proxies Grafana (its own login), and puts traces and status behind a separate ops login. One Let's Encrypt certificate covers all six names (valid to 1 Mar 2027, renewed automatically); plain HTTP redirects to HTTPS.
- *Caught by a security review of the deploy commit, fixed the same hour:* Uptime Kuma lets its first visitor create the admin account, and the status host was briefly reachable without a login. It's now behind the ops login, and a check confirmed Uptime Kuma was still unclaimed and nobody had reached it. The ops password had first been written into `.env`, which is loaded into the app containers; it moved to a root-only file outside the project, the htpasswd file became bcrypt and readable only by root and nginx, and the password goes to `htpasswd` on stdin rather than the command line.
- *Also caught:* certbot writes its TLS lines into the installed nginx file, so reinstalling the repo's copy would have dropped HTTPS. `make prod-nginx` now re-applies the certificate after copying; a reinstall was run to prove TLS survives it.
- *Checked as a user:* the holding page loads over HTTPS, Grafana's login page loads, traces and status ask for the ops login, and plain HTTP redirects.
- *Provider keys (1 Dec, night).* Deepgram, Groq and OpenAI keys went into the laptop's `.env`, were checked against each provider (all three accepted), then copied line by line into the server's `.env` over SSH without the values ever being printed, and checked again from the server. The file stays root-only (mode 600).

**The first voice call (1 Dec, late night).** One use case end to end: a caller picks a demo customer on a web page, calls Gyaan Bank, and Vaani greets them, checks their date of birth with the core bank and reads the balance the Indian way.
- *Shape.* Three new services in the local compose file: LiveKit (the media server), the agent, and a small web service that serves the call page and mints a 15-minute LiveKit token per call. The room name is made by the server and is the `call_id` everywhere: the token, the core-bank `x-call-id` header, every agent log line and span.
- *Code owns the facts.* Every line that carries a fact is a fixed template, spoken by code: the greeting, the result of the date-of-birth check, the balance and the handoff. The LLM only turns "twelfth of April, nineteen ninety" into `1990-04-12`, picks the tool, and answers small talk. Balances are read out in lakh and crore from a tested function, so "1,25,150.46" becomes "one lakh, twenty-five thousand, one hundred and fifty rupees and forty-six paise", with no numerals for the voice to misread.
- *Identity in code, twice.* A small state machine (unknown, unverified, verified, locked, handed off) decides which tools the LLM can even see, and the balance tool checks again before any bank call. Attempts and lockout come only from the core bank, never a local counter. Tools take no customer id, phone or session; those live on the call.
- *Speech.* Deepgram for both directions (Nova-3 in Indian English to listen, Aura-2 to speak), Silero voice detection running locally for turn-taking and barge-in, and no hosted turn or interruption models.
- *Privacy.* No transcript, chat text or tool argument is logged or traced. The agent logs state changes, verify outcomes, tool durations, core-bank status codes and the customer id. The framework's own spans, which do carry the conversation, are given a tracer that exports nowhere.
- *Latency.* Per-turn metrics land in Prometheus: speech-to-text final, end of turn, LLM first token, first audio byte, caller-stops-to-agent-speaks, and core-bank time per tool. On the laptop a tool turn takes about 1.2 to 1.7 s from the caller going quiet to Vaani speaking.
- *What we changed on the way* (each one is in the table above): Groq is reached through the OpenAI plugin with Groq's address, latency comes from chat items instead of the deprecated event, Groq had retired the model we planned on so we moved to `openai/gpt-oss-120b`, and code now drops any words the LLM tries to say alongside a tool call.
- *Media in Docker on macOS worked first time.* The agent shares LiveKit's network namespace, so the `127.0.0.1` address LiveKit advertises reaches it, and the browser and test client reach it through the published ports. The host-run fallback (`make agent`) is there but wasn't needed.
- *Tested as a caller.* A voice test joins a real call as Aarav, listens to Vaani through speech to text, answers with synthesised speech ("My date of birth is the twelfth of April, nineteen ninety", then "What's my balance?") and checks the spoken balance against the core bank. Eight of nine runs passed; in the one failure Vaani greeted and then said nothing. A probe of the model found why: with the planned 80-token cap its reasoning sometimes used it all before calling a tool, so we gave it room (see the table). The test also checks that the verified line and the balance are each said exactly once. By hand we also drove a locked caller asking for a human (handoff ticket, reference read out digit by digit), a wrong date of birth ("two attempts left"), and a question with no tool (a short LLM answer).

**Security review of the voice call (1 Dec, late night).** Two findings, both fixed the same hour. LiveKit ran on its built-in development key, and the web service fell back to it when the setting was missing, so anyone who could reach the server could have minted their own call tokens. Now the key and a long secret come only from `.env`, the web service refuses to start without them, and LiveKit reads the same pair; a token signed with the old dev key is rejected. And the call page loaded its LiveKit library from a CDN with no integrity check. The library is now vendored from the npm registry (its checksum matched the registry's), served from our own origin, and the page sends a Content-Security-Policy that allows scripts only from itself and connections only to itself and the LiveKit server. The same pass gave the model more room so it never runs out mid-thought, made the "words next to a tool call" filter a tested function (it has since dropped a real 27-chunk reply), and made every agent log line carry the call id. Three more voice-test runs passed after the changes.

