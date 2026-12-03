# What a Vaani call costs, from 100 to 1,000,000 calls a month, and against a human call centre

Prices checked on **1 Dec 2026** against each provider's own page where one exists (sources at the end). Dollars throughout, with rupees at **₹94 per $** (the rupee traded at 93.3–94.5 in November 2026). Every figure is list price before GST.

**The short version.** A 3-minute call costs about **$0.06–0.075 (₹5.5–7)** at scale. That is about **2 cents (₹1.8–2.3) per minute**, phone line included. Text to speech is the largest item at about 55% of the bill. The phone line comes next at about 20%, then speech to text at 10–20%. The LLM is about 6% and the servers are under 5%. So the planned savings rightly aim at speech (voice-gated speech to text, an audio cache) rather than tokens.

## 1. What is measured and what is assumed

Nothing below comes from billing data yet. Right now the demo runs on Deepgram's sign-up credit and Groq's free tier, so the cash cost is ₹0. The table says where each input comes from.

| Input | Value used | Source |
|---|---|---|
| Speech-to-text audio format | 16-bit PCM, 16 kHz, mono (256 kbit/s) | **Read from the code**: the Deepgram plugin sends `linear16` |
| Is speech to text gated by voice activity today? | **No.** Every caller audio frame is streamed to Deepgram. Silero VAD only decides when a turn ends and when the caller barges in | **Read from the code**: the framework's default `stt_node` streams the whole input to a streaming STT. VAD only wraps STT that can't stream |
| Spoken template lengths | greeting 106 chars, verified 67, one-account balance ~156, handoff 169, wrong date of birth 118 | **Measured**: `len()` of each line in `speech.py` |
| System prompt | 1,284 characters, 203 words (3 Dec). With the nine tool schemas and chat framing, the text eval measured 960–1,050 prompt tokens a request (section 3). An earlier estimate of 400–450 tokens was made with two or three schemas | Prompt length **measured**; tokens a request **measured** in the text eval |
| LLM reply cap | 200 tokens, reasoning effort `low` | **In the code** |
| Turn latency | 1.2–1.7 s from the caller going quiet to Vaani speaking, on a laptop | **Measured** (docs/JOURNEY.md) |
| Call length | 3 minutes | Assumed |
| Caller speech, after voice gating | 1.4 min of the 3 (1.2 min of speech plus pre-roll and hang time) | Assumed |
| Characters spoken back | 1,350 per call over 6 spoken turns: the greeting (no LLM), 3 template lines each chosen by one LLM call (verification, a fact such as balance or transactions, a confirmation or ticket), and 2 lines the model writes (a clarifying question or policy answer, and the close). So 4 of the 6 turns are templates, and 1 of the 6 needs no LLM at all. The transaction read-out or policy answer makes up most of the characters | Assumed. Today's balance-only call speaks about 410 |
| LLM calls per call | 5 (3 routing calls before template lines + 2 written replies) | Assumed |
| Tokens per LLM call | 2,500 input (a bigger prompt once all five intents and FAQ search are in, plus the conversation so far); 100 output, reasoning included | Assumed |
| Busy hour | 12% of a day's calls | Assumed (a typical contact-centre profile) |
| Capacity of an agent server | 15–20 concurrent calls per 4 dedicated vCPU | From LiveKit's guidance of 10–25 per 4 cores and 8 GB. **Not load-tested on this stack yet** |

**What "template turn" means here.** In this code, the greeting and the date-of-birth check are spoken without any LLM call: since 2 Dec code reads and checks the date, and preemptive generation stays off until the caller is verified. The balance and the handoff each take one LLM call to choose the tool. The tool then speaks a fixed template, and no second LLM pass writes the reply. So templates don't remove the routing call. On the balance path they remove the generation pass after each tool: 3 LLM calls instead of 5. (That count, and profile A's 5 calls, still include one call for the date of birth, so the LLM line is slightly high today; not recomputed.) They also keep every number out of the model's mouth.

## 2. Unit prices (checked 1 Dec 2026)

| Item | Price used | Where sources disagree |
|---|---|---|
| Speech to text, Deepgram Nova-3 streaming, English (`en-IN`) | **$0.0048/min** pay-as-you-go; $0.0042 on Growth | Deepgram's page shows this as a cut from $0.0077 (and $0.0065 on Growth). The plan's cost section still uses $0.0077 |
| Speech to text, Nova-3 multilingual (Hindi/Hinglish) | $0.0058/min; $0.0050 on Growth | was $0.0092 |
| Text to speech, Deepgram Aura-2 | **$0.030 per 1,000 characters**; $0.027 on Growth | none |
| LLM, Groq `openai/gpt-oss-120b` | **$0.33 per million input tokens, $0.71 per million output**; cached input 50% off ($0.165) | Groq's model page says $0.33/$0.71. Price aggregators dated October 2026, and the plan, say $0.15/$0.60. This file uses Groq's own page. At $0.15/$0.60 the LLM line roughly halves, which hardly changes the total |
| LLM, Groq `openai/gpt-oss-20b` | $0.17 in, $0.36 out | none |
| LLM fallback, OpenAI `gpt-6-luna` (since 2 Dec; `gpt-4.1-mini` before: $0.40 in, $1.60 out) | $0.10 in, $0.01 cached, $0.50 out (third-party price pages that agree; OpenAI's own page not confirmed) | Answers whenever Groq refuses; on the free Groq key that is most demo requests on a busy day (section 3). The totals below assume Groq on a paid tier |
| Phone, Plivo India | **₹0.38/min** inbound or outbound, 30-second pulse, audio streaming included, number ₹200/month | An older Plivo page shows ₹0.40/min with a 60-second pulse |
| Phone, Exotel | quote only; streaming to a bot is a separate product | A generic Indian range of ₹0.50–1.50/min comes from a third party, not from Exotel |
| Phone, Twilio India | no Indian inbound PSTN rate is published; outbound to an Indian mobile is $0.0496/min (about ₹4.7) | Indian numbers need KYC everywhere |
| Servers, Vultr Delhi NCR | vc2-2c-4gb $20 · vc2-4c-8gb $40 · CPU-optimised 4c/8gb $80 · CPU-optimised 8c/16gb $160 · high-frequency 4c/16gb $96 · high-frequency 8c/32gb $192 | From Vultr's public plans API. Some aggregators list the 2c/4gb plan at $24 |
| Bandwidth, Vultr | 2 TB free per account plus each plan's allowance (3–7 TB), pooled; then **$0.01/GB** egress; ingress free | none |
| GPU, Vultr | no GPU plans in Delhi, Mumbai or Bangalore (L40S at $1,123/month elsewhere) | From the plans API |
| GPU, E2E Networks (India) | L4 at about **$0.57/hour** (about $416/month) | Other sources put it at ₹49–70/hour |
| Text to speech, Sarvam Bulbul (Indian provider) | ₹15–30 per 10,000 characters ($0.016–0.032 per 1,000) | Third-party figures only; not confirmed on Sarvam's own page |

## 3. Cost of one call

Two profiles for the same 3-minute call:

- **A, as built:** speech to text is not gated, there is no audio cache, and prompt caching is not counted. Today's prompt is probably below the 128–1,024-token prefix Groq needs before caching applies.
- **B, with the planned speech savings:** voice-gated speech to text; 20% of characters served from an audio cache (this needs the templates split into fixed and variable sentences; see section 5); half the input tokens hitting the prompt cache.

| Per call | A: as built | Arithmetic | B: with the planned savings | Arithmetic |
|---|---|---|---|---|
| Speech to text | $0.0144 | 3.0 min × $0.0048 | $0.0067 | 1.4 min × $0.0048 |
| Text to speech | $0.0405 | 1,350 chars × $0.030/1k | $0.0324 | 1,080 chars × $0.030/1k |
| LLM | $0.0045 | 5 × (2,500 × $0.33 + 100 × $0.71) / 1M | $0.0034 | input half at $0.165, half at $0.33 |
| **Models, subtotal** | **$0.059 (₹5.6)** | | **$0.043 (₹4.0)** | |
| Phone (Plivo) | $0.0131 | 3.25 billed min × ₹0.38 ÷ 94 (30-second pulses add about 0.25 min) | $0.0131 | |
| **Per call before servers** | **$0.073 (₹6.8)** | | **$0.056 (₹5.2)** | |
| Per minute | $0.024 (₹2.3) | | $0.019 (₹1.7) | |

With Hindi or Hinglish on the multilingual model, speech to text rises to $0.0174 (A) or $0.0081 (B). That adds $0.001–0.003 per call.

**FAQ turns (2 Dec 2026).** A policy question adds one LLM request on top of the 5 above, because the second pass writes the answer from the retrieved passages. One request at the section 1 sizes is 2,500 × $0.33 / 1M + 100 × $0.71 / 1M = $0.000825 + $0.000071 = **$0.000896, about $0.0009**. At 1 call in 4 asking a policy question (the share the FAQ-cache lever in section 5 uses) that is 0.25 × $0.000896 = **+$0.00022 per call**: A goes from $0.0045 to $0.0047 for the LLM, and B (half the input at $0.165) from $0.0034 to $0.0036, because a B request costs $0.00069 and 0.25 × $0.00069 = +$0.00017. Treat $0.0009 as a floor: the second pass carries the passages, so its input is likely a bit larger than 2,500 tokens, and each extra 500 input tokens add about $0.00017 to that request. Not measured yet.

**Which LLM answers the demo today (measured by QA, 2 Dec 2026).** The free Groq key has a daily limit of 200,000 tokens on `openai/gpt-oss-120b`. A request with the 9 tool definitions is about 1,000–1,400 tokens, so the key covers about 150–180 requests a day, or about 30–36 calls at about 5 requests a call. The public demo allows 100 calls a day, so on a busy day the OpenAI fallback, `gpt-6-luna` ($0.10 per M input, $0.01 cached, $0.50 output), answers most requests. In the 2 Dec evals Groq answered between 1 and 19 of about 28 requests a pair of runs, depending on how much of its daily quota was left.

| LLM line per call | Groq (paid, as in the table above) | `gpt-6-luna` fallback as the main path | Arithmetic (Luna) |
|---|---|---|---|
| A: as built | $0.0045 | $0.0015 | 5 × (2,500 × $0.10 + 100 × $0.50) / 1M |
| B: half the input cached | $0.0034 | $0.0009 | 5 × (1,250 × $0.01 + 1,250 × $0.10 + 100 × $0.50) / 1M |
| Models subtotal, A | $0.059 | $0.056 | |

So the Luna fallback costs about $0.003 *less* per call than Groq's paid tier on A. Its price comes from third-party pages that agree; OpenAI's own page could not be confirmed.

*Historical: the same table for `gpt-4.1-mini`, the fallback until 2 Dec ($0.40 per M input, $1.60 output):* A $0.0058 a call (5 × (2,500 × $0.40 + 100 × $1.60) / 1M), B $0.0039, about $0.0013 more than Groq on A. At the old 300-call cap that was at most about $52 a month; at today's 100-call cap it would be about $6.24.

**The demo's daily cap and its worst case (decided by Vishal, 2 Dec 2026).** `DEMO_CALLS_PER_DAY` is 100 (was 300), so the worst month is 3,000 calls. **With `gpt-6-luna`, the fallback since 2 Dec, the worst case is about $1.74 a month**: 1,050 prompt and 22 completion tokens a request (measured in the text eval with only the fallback answering) is 1,050 × $0.10 / 1M + 22 × $0.50 / 1M = $0.00012 a request, $0.0006 a call of 5 requests, and 3,000 × $0.00058 ≈ $1.74, even if Groq's free tier answers nothing. For comparison, measured the same way (2 runs, 28 requests), `gpt-4.1-mini` used 960 prompt and 20 completion tokens a request on average, so one request is 960 × $0.40 / 1M + 20 × $1.60 / 1M = $0.00042. A call at the section 1 size (5 requests) is about $0.0021, and **3,000 × $0.0021 ≈ $6.24 a month** even if Groq's free tier answers nothing, under the $10 goal. `gpt-6-luna` was measured the same way (1,050 prompt, 22 completion tokens a request; $0.10 per M input, $0.50 per M output, $0.01 cached, from third-party price pages that agree; OpenAI's own page could not be confirmed): about $0.00012 a request, $0.0006 a call, $1.74 a month at the cap. It answers about as fast (median time to first token 0.89 s against 0.84 s for `gpt-4.1-mini`; p90 1.19 s against 1.11 s; both from the first side-by-side eval in the same harness. Two later Luna-only runs on the final banking code measured 0.78 s median and 1.07 s p90). It is called with reasoning off, which it needs to call tools. Its one eval difference (E12: it declines another bank's loan rate as off-topic instead of searching the policies) was accepted by the orchestrator as safe, because nothing is made up; `OPENAI_MODEL=gpt-4.1-mini` brings the old fallback back.

**Deepgram still runs on its sign-up credit.** At the cap, 100 calls a day of 3 minutes use about 100 × ($0.0144 + $0.0405) = $5.50 of credit a day, and up to about $9 a day if every call runs the full 5 minutes. The repo's docs don't record the credit balance, so how long it lasts at that rate isn't stated here.

**Today's demo call** (date of birth, balance, one small-talk reply, about 1.5 minutes, about 410 characters, 3 LLM calls of about 600 tokens) (since 2 Dec the date of birth is read and checked in code, and the framework's preemptive generation stays off until the caller is verified, so the date turn makes no LLM request at all; the 3 LLM calls here were counted before that change, so the figure may be slightly high) works out to about $0.020, or ₹1.9, at list price, with no phone line.

## 4. Monthly totals

Concurrency is sized for the busy hour. Busy-hour load in erlangs = calls per month ÷ 30 × 12% × 3 min ÷ 60. Channels are taken from Erlang B at 1% blocking. Peak days, such as the first working day after salaries, can run 1.5× higher. Up to 100K calls the spare node below covers that. At 1M a peak day is about 300 erlangs, or about 320 channels, so it needs 2 more agent nodes ($320) or autoscaling.

| Calls/month | Busy-hour load | Channels for 1% blocking |
|---|---|---|
| 100 | 0.02 erlang | 1–2 |
| 10,000 | 2 erlangs | 7 |
| 100,000 | 20 erlangs | 30 |
| 1,000,000 | 200 erlangs | 221 |

### Servers (Vultr Delhi NCR, sized for the peak)

**Today (measured, 2 Dec).** One `vc2-4c-8gb` runs all 13 containers: voice, agent, web, core bank, Postgres and the full observability stack. It was resized from `vc2-2c-4gb` ($20) because 1.3× headroom over measured memory peaks came to about 4.2 GB, more than the 4 GB box. Container limits total 5,536 MiB; 1,120 MiB is kept in reserve and the rest is left to the OS. The banking phase did not use the reserve (policy search is BM25 in the agent process, about 0 MiB), so it is kept for a later Hindi voice (Deepgram Flux) or a self-hosted speech fallback. Largest measured peaks under call load and all fault drills (local, 1 h 22 min on the final code, 2 Dec): agent 963 MiB, Phoenix 405 MiB, Tempo 389 MiB, Grafana 386 MiB, Loki 241 MiB; every service at least 1.42× under its limit. A 1-hour watch on the server after deploy (2 Dec, 13:38–14:43 IST, light traffic) replaced the planned 3-hour local run: no OOM kills, no restarts, host memory available never below 4.4 GB, agent peak 804 MiB of 1,408. Grafana read 584 of its 640 MiB, but only about 195 MiB of that is its own memory; the rest is page cache for its database and plugin files, which the kernel reclaims at the limit instead of killing it, so the limit stays. Why one box, and when to split it: [decision 0005](decisions/0005-hosting-and-capacity.md). The table below is the projection; the 100-call row is today's box.

| Calls/month | Nodes | $/month |
|---|---|---|
| 100 | the current vc2-4c-8gb running everything (resized from vc2-2c-4gb, $20, on 2 Dec) | 40 |
| 10,000 | one CPU-optimised 4c/8gb for LiveKit and the agent (dedicated vCPU, so a noisy neighbour can't stutter the audio) + one vc2-4c-8gb for Postgres, the core bank and observability | 120 |
| 100,000 | 3 × CPU-optimised 4c/8gb for agents (2 needed for 30 channels, plus 1 spare) + 1 × 4c/8gb for LiveKit and the SIP bridge (audio-only rooms are light) + vc2-4c-8gb for Postgres + high-frequency 4c/16gb for observability | 456 |
| 1,000,000 | 8 × CPU-optimised 8c/16gb for agents (about 35 each for 221 channels, plus 1 spare) + 2 × 8c/16gb for LiveKit/SIP + 2 × 4c/8gb for Postgres (primary and replica) + 2c/4gb for Redis (multi-node LiveKit) + 2 × high-frequency 8c/32gb for observability | 2,164 |

At the 1M tier, scaling the agent nodes down at night would cut about 30–40% from the agent line. That isn't counted.

### Totals

| Calls/month | Speech to text | Text to speech | LLM | Phone | Servers | **Total A** | **Total B** | Per call B | Per minute B |
|---|---|---|---|---|---|---|---|---|---|
| 100 | 1 / 1 | 4 / 3 | 0 / 0 | 1 + 2 rent | 40 | **$49** | **$48** | $0.48 (₹45) | $0.16 |
| 10,000 | 144 / 67 | 405 / 324 | 45 / 34 | 131 | 120 | **$845** | **$677** | $0.068 (₹6.4) | $0.023 |
| 100,000 | 1,440 / 672 | 4,050 / 3,240 | 448 / 345 | 1,314 | 456 | **$7,708** | **$6,027** | $0.060 (₹5.7) | $0.020 |
| 1,000,000 | 14,400 / 6,720 | 40,500 / 32,400 | 4,480 / 3,449 | 13,138 | 2,164 | **$74,682** | **$57,871** | $0.058 (₹5.4) | $0.019 |

Cells show A / B in dollars. At 100 calls the server is 70% of the bill, about $0.20 per call. From 10,000 calls a month the per-call cost is set by the vendors, not the servers.

**Re-run with the FAQ request (2 Dec 2026).** The table above is the 5-request baseline. The extra FAQ request at 1 call in 4 adds $0.000224 per call to A and $0.000172 to B. Servers, phone, speech and bandwidth don't change, so the $40 `vc2-4c-8gb` row and the node counts stand.

| Calls/month | Extra per call, A / B | Extra per month, A / B | **Total A** | **Total B** | Per call B |
|---|---|---|---|---|---|
| 100 | +$0.00022 / +$0.00017 | +$0.02 / +$0.02 | $49 | $48 | $0.48 (unchanged) |
| 10,000 | same | +$2.24 / +$1.72 | $847 (was 845) | $679 (was 677) | $0.068 (₹6.4) |
| 100,000 | same | +$22 / +$17 | $7,730 (was 7,708) | $6,044 (was 6,027) | $0.060 (₹5.7) |
| 1,000,000 | same | +$224 / +$172 | $74,906 (was 74,682) | $58,043 (was 57,871) | $0.058 (₹5.4) |

That is +0.3% of the bill at every volume, so it doesn't move the per-call figures at the precision shown. The headline figures elsewhere in this file stay on the baseline. Groq's rate limit below also rises by 5% (5 requests a call become 5.25), with the same conclusion at each tier.

### The other lines

| Line | Per call | At 1M calls/month | Cost |
|---|---|---|---|
| Bandwidth out | As built over WebRTC: 5.8 MB of PCM to speech-to-text (3 min × 32 kB/s) + 0.9 MB of Opus to the caller ≈ **6.7 MB**. Over SIP, gated: 2.7 MB + 2.0 MB of G.711 ≈ **4.7 MB** | 4.7–6.7 TB | **$0**: the fleet's included transfer is about 100 TB. Even at the $0.01/GB overage rate it would be under $70. Uncompressed upload to speech-to-text is the largest stream, which is another reason to gate it |
| Observability storage | Assumed about 75 KB raw (log lines, spans, LLM spans); `call_id` is metadata, not a label, so it adds no series | about 75 GB raw a month; with 14 days kept, about 35 GB raw, roughly 10 GB on disk compressed | fits the observability nodes' disks; the real cost is their RAM and CPU, already in the server line |
| Database | Assumed about 5 KB per after-call record (disposition, intents, per-turn latencies; no audio) | about 5 GB/month of growth | in the Postgres node; nightly dumps to object storage cost a few dollars |
| Phone numbers | | a handful of numbers at ₹200/month each | under $10 |

### Limits that appear before the money does

- **Deepgram concurrency.** Pay-as-you-go allows 150 streaming speech-to-text connections and Growth allows 225. The 1M tier needs 221 in the busy hour, and more on peak days. So the 1M tier means an enterprise contract or self-hosted speech to text, and list prices stop applying.
- **Groq rate limit.** At 200 erlangs, about 333 LLM calls a minute × 2,500 tokens ≈ **830K tokens per minute**, against the developer plan's 250K. The 100K tier needs about 83K and fits. The 1M tier needs a higher tier or a second provider.
- **This box.** The $40 server (4 vCPU, 8 GB since 2 Dec) has been tested with two calls starting at the same instant, not more. The agent container is capped at 1,408 MiB and peaked at 963 MiB with two warm processes. "A handful of concurrent calls" is a guess until the load test runs.

## 5. Levers and what each one is worth

Figures are monthly savings at 1M calls, starting from profile A ($74.7K).

| Lever | Status | Effect | At 1M/month |
|---|---|---|---|
| Template turns (facts spoken from code) | **built** | 3 LLM calls instead of 5 on the balance path. Already in profile A: without templates it would be about 8 calls a call, not 5 | avoids about +$2.7K, and keeps numbers out of the model |
| Voice-gated speech to text, with pre-roll | planned | billed audio drops from 3.0 to 1.4 min a call; upload bandwidth halves | **−$7.7K** |
| Audio cache for fixed sentences | templates split (2 Dec 2026), cache not measured | The templates are now split into fixed and variable sentences ("Namaste Aarav," + a cached "this is Vaani from Gyaan Bank…"), so the fixed part can be cached. The 20% saving is still an assumption until the fixed share is measured, and holds only if the joins don't sound stitched | **−$8.1K** at 20% |
| Multilingual speech to text (`multi`) for Hindi and Hinglish callers | built (2 Dec 2026), used after verification | $0.0058/min against $0.0048 for English, +$0.0010/min (about 21%). Per call that is +$0.0014 on B (1.4 min) and +$0.0030 on A (3.0 min). Dashboards price `multi` at the English rate, so they under-report speech to text on these calls by the same $0.0010/min | up to **+$1.4K** (B) or **+$3.0K** (A) if every caller is Hindi or Hinglish; scales with their share |
| Provider prompt caching | automatic on Groq for gpt-oss, but probably not hitting yet | half price on the shared prefix. Needs a byte-identical prefix of at least 128–1,024 tokens. Every tool is declared in every state (since 2 Dec), so the tool list no longer splits the prefix by auth state. Verify with `cached_tokens` from the usage field | **−$1.0K** |
| Reply cap (200 tokens) | **built** | caps the worst case at 5 × 200 output tokens = $0.0007 a call. The typical call is already under it | protects against runaway replies, saves little |
| Cancel on barge-in | framework default, not verified on this stack | sentences not yet sent to TTS, and LLM tokens not yet generated, aren't billed | small, not measured |
| FAQ answer cache (text and audio) | planned | if 1 call in 4 asks a policy question and half of those hit: 0.125 LLM calls and about 40 characters saved per call | about −$1.2K |
| Deepgram Growth plan | contract | speech to text −12.5%, text to speech −10% | about −$4.1K on B. Enterprise is negotiated and likely lower |
| gpt-oss-20b instead of 120b | try, keep only if evals hold | about half the LLM line. It failed tool calls at the old 80-token cap and hasn't been retried at 200 | about −$1.7K |
| Piper (CPU) instead of Aura-2 | planned (not in the code yet) | removes the largest line for an assumed 4 more agent nodes ($640). Plainer voice, fewer Indian voices | about **−$31K** |
| Indian TTS (e.g. Sarvam Bulbul) | not tried | $0.016–0.032 per 1,000 characters, unconfirmed; helps with data residency | 0 to −$15K |
| Autoscaling agent nodes overnight | not built | 30–40% of the agent line | about −$0.5K |

Measured 2 Dec 2026 from the eval transcripts (4 runs of the 15 scenarios, the caller turns after the date of birth): fixed sentences are 22.8% of the characters Vaani spoke (3,146 of 13,795). That is the most an audio cache of fixed sentences could save on speech synthesis for this mix.

The planned savings (voice gating, an audio cache, the prompt cache) together take A to B: **−$16.8K a month, −22%**. The FAQ cache and the Growth plan take it to about $52.5K, or ₹4.9 a call.

### Self-hosted speech: where it breaks even

Break-even calls per month = (GPU nodes × monthly price + engineering) ÷ API cost avoided per call. Nobody publishes a streams-per-GPU figure for this exact setup, so it stays a range until benchmarked. GPUs are an L4 at $416/month from an Indian provider (Vultr has no GPU in India). There are always at least 2, for redundancy. Engineering and ops time is assumed at $3,000/month (a quarter of an engineer).

| | API cost avoided per call | Break-even, GPUs only | Break-even, with engineering | At 1M calls |
|---|---|---|---|---|
| **Text to speech on GPU** (an open neural voice) | $0.0324 | 2 × $416 ÷ $0.0324 ≈ **26K calls** | ($832 + $3,000) ÷ $0.0324 ≈ **118K calls** | 2–4 GPUs replace $32K a month. Clearly worth it once a voice passes listening tests in English and Hindi |
| **Text to speech on CPU** (Piper) | $0.0324 | about 20K calls ($640 of extra CPU ÷ $0.0324) | about 110K calls (with the $3,000 of engineering) | the cost is voice quality, not money |
| **Speech to text on GPU** (a streaming open model) | $0.0067 (gated) | 2 × $416 ÷ $0.0067 ≈ **124K calls** | ≈ **570K calls** | (221 ÷ S, rounded up, + 1) GPUs: 13 GPUs ($5.4K) at 20 streams per GPU, 5 ($2.1K) at 60, against $6.7K for the API. So it's marginal on price. Do it for data residency or for Indian-English and Hinglish accuracy, and only after a word-error-rate eval |

The order is clear: self-host text to speech first, speech to text last. Ungated speech to text makes the STT case look twice as good as it is, so gate before comparing.

### Region

Delhi NCR keeps the media server close to Indian callers. But the hosted models (Deepgram, Groq, OpenAI) process audio and text outside India unless a contract says otherwise. For a demo that only costs latency. For a bank it is the residency problem in section 6. Vultr's Indian regions have CPUs but no GPUs, so self-hosted models in India mean an Indian GPU provider or a hyperscaler's Mumbai or Hyderabad region.

## 6. What a real bank deployment adds

| Item | Kind | Rough cost |
|---|---|---|
| **Data residency in India** (customer voice and transcripts stay in-country under the bank's policy and RBI's rules on data localisation and outsourcing) | changes the vendors | Models move to providers' Indian regions under contract, to an Indian provider, or to self-hosted GPUs. List prices stop applying either way. Budget the speech lines at ×1–1.3 until quotes come in |
| **A second zone or region, active-active** | fixed | doubles the servers: +$2.2K/month at 1M, +$0.5K at 100K |
| **Call recording** (with consent; 2 channels of Opus at 16 kbit/s ≈ 0.7 MB a call) | grows with retention | 1M calls is about 0.7 TB a month. After a year that is about 8.6 TB, or $50–170/month at an assumed $0.006–0.02 per GB-month. It grows by the same each year of retention, and the bank sets the retention period |
| **Consent prompt** ("this call is recorded…") | per call | about 100 fixed characters, served from the audio cache: close to $0 |
| **Toll-free number** | per minute | banks usually answer on a toll-free number, which costs more per minute than a local one and is quote-only. Ask for it before signing |
| **On-call, 24×7** | fixed | about 5 people on rotation. At an assumed ₹30–50 lakh a year each, fully loaded, that is about $13–22K a month, often shared with other systems |
| **Security and compliance** (VAPT, audits, a write-once audit trail, vendor due diligence under the RBI outsourcing rules) | fixed | assumed about $5K a month amortised |

**Rough multiplier on profile B**, with about $18K a month of people (the midpoint) and $5K of compliance:

| Calls/month | Raw B | With a bank's fixed costs | Multiplier | Per call |
|---|---|---|---|---|
| 10,000 | $677 | about $24K | **about 35×** | about ₹225 |
| 100,000 | $6.0K | about $30K | **about 5×** | about ₹28 |
| 1,000,000 | $57.9K | about $83K | **about 1.4–1.5×** | about ₹7.8 |

At low volume the people cost is the whole cost. At 1M calls the vendors are, and the multiplier settles around 1.5×. Add ×1.1–1.3 if residency means paying more for the models.

## 7. Numbers to remember

> - **One 3-minute call ≈ ₹5.5–7 ($0.06–0.075), or about ₹2 a minute, phone line included.** Today's demo call is about ₹2 at list price and ₹0 in cash.
> - **Where the money goes:** text to speech about 55%, phone line about 20%, speech to text 10–20%, LLM about 6%, servers under 5%.
> - **The biggest levers are speech, not tokens.** Voice-gated speech to text saves 53% of that line. Caching fixed sentences saves about 20% of text to speech. Self-hosting text to speech removes the largest line, and on a GPU it breaks even at roughly 30K–120K calls a month.
> - **1M calls a month ≈ $58K at list price.** Busy hour about 200 erlangs, 221 channels for 1% blocking, 8 agent nodes of 8 vCPU. Both Deepgram's and Groq's standard limits are exceeded there, so contracts replace list prices.
> - **Templates speak the facts.** On the balance path the greeting and, since 2 Dec, the date of birth skip the LLM. Templates cut LLM calls from 5 to 3 (counted with the date still on the LLM) and keep numbers out of the model.
> - **A bank adds about 1.5× at scale**, and much more at low volume, where on-call people dominate.
> - **Against people:** a human-handled call is about ₹45 in-house. With a bank's fixed costs and 70% of calls finished by Vaani, it breaks even around 83,000 calls a month and saves about 53% at 1M (section 8).

## 8. Against a human call centre (3 Dec 2026)

The human side below is **assumed** from published ranges, mostly vendor and consultancy pages (sources at the end), not from a bank's books. Treat it as a planning range. The Vaani side comes from the sections above.

**One human-handled banking call in India costs about ₹35–55, call it ₹45 ($0.48), in-house.** Here's the arithmetic. A trained agent costs ₹27,500–40,000 a month in salary and statutory costs, and about ₹60,000–75,000 once seat, telephony, supervision (1 lead per 12–15 agents), training and QA are added. An agent works about 176 hours a month at about 80% occupancy, so about 8,400 talking minutes. At a 6-minute average handle time (talk plus after-call notes; banking averages run 5.5–7 minutes) that's about 1,400 calls a month, or ₹43–54 a call. An outsourced seat billed at $8–14 an hour costs roughly two to three times that per call, because the vendor's margin and idle time are in the rate.

### Per call, per call-minute and per caller

| | Human agent (in-house, India) | Vaani |
|---|---|---|
| Cost of one call | ₹35–55 (₹90–150 outsourced) | ₹5.2–7 at scale, phone line included (section 3) |
| Length of a call | 5.5–7 min average handle time, including after-call work | 1.5–3 min, with no after-call work: the handoff note and the call summary are written by code |
| Wait before answer | seconds to minutes; it grows on peak days such as salary day | none until the channel limit; extra nodes take minutes to add |
| Reply within a turn | instant | 0.9 s median for a template turn, 2.75 s for a turn the model writes (production, 3 Dec) |
| Hours | 24×7 needs about 5 FTE per seat, with a night-shift premium | the same cost at 3 a.m. |
| Identity check | a person reads the date of birth and can be talked round | checked in code; three wrong attempts lock phone banking and the model never sees the date |
| Facts spoken | from screen, as read by the agent | only from tools, through fixed templates (decision 0006) |
| Quality checks | 2–5% of calls sampled by QA staff | every call has metrics, a trace and an outcome; evals run before every change |
| What it handles | anything, including judgement, empathy and complaints | five intents plus policy questions; everything else goes to a colleague with a note |
| Languages | whatever the team speaks | English replies; Hindi and Hinglish are understood but not yet as reliably (a Hindi voice test flaked once on 3 Dec) |

### Effort and time to change something

| Change | Human team | Vaani |
|---|---|---|
| Add capacity | hire and train: weeks, with 30–45% yearly attrition to keep replacing (assumed, typical for Indian contact centres) | add an agent node: minutes; nothing to retrain |
| New policy or fee | brief and retrain every agent; drift is common | edit a markdown file under `seed/policies/` and reseed |
| New kind of request | a training module | engineering: a tool, a template, tests and evals, which took a day or two per intent in this build |
| Peak days | overstaff or accept long queues | autoscale the agent nodes |

### What changes as volume grows

The human cost per call stays roughly flat because headcount grows with calls. Workforce tools and economies of scale trim it a little. Vaani's cost per call falls steeply, from about ₹45 at 100 calls a month, where the server is 70% of the bill, to about ₹5.4 at 1M, where the speech vendors set the price (section 4).

The fair comparison carries a bank's fixed costs on Vaani's side too: 24×7 on-call engineers and compliance, about $23K (₹21.6 lakh) a month (section 6). Vaani also won't answer every call. Calls it hands off still need a person, so the table assumes **70% of calls finish with Vaani** (an assumption; the handoff and outcome metrics would measure it).

| Calls/month | Human-only | FTE needed (human-only) | Vaani with a bank's fixed costs, 70% finished | Agents still needed | Saving |
|---|---|---|---|---|---|
| 10,000 | ₹4.5 lakh | about 10 (the 24×7 floor) | ₹22.5 lakh + ₹1.35 lakh = **₹24 lakh** | about 5 (the 24×7 floor) | **5× more expensive** |
| 100,000 | ₹45 lakh | about 70–90 | ₹28 lakh + ₹13.5 lakh = **₹41.5 lakh** | about 25 | about 8%, roughly break-even |
| 1,000,000 | ₹4.5 crore | about 715–900 | ₹78 lakh + ₹1.35 crore = **₹2.1 crore** | about 215–270 | **about 53%** |

FTE figures are 6 minutes × calls ÷ 8,400 talking minutes, plus about 25% for peaks and shrinkage, with a 24×7 floor.

**Break-even.** If Vaani replaced every call, it would pay for its fixed costs at ₹21.6 lakh ÷ (₹45 − ₹5.5) ≈ **55,000 calls a month**. At 70% finished it needs about **83,000**, because each call saves 0.7 × ₹45 − ₹5.5 ≈ ₹26. In a real bank the on-call team and compliance are usually shared with other systems. Vaani then carries only part of that ₹21.6 lakh, and break-even falls to a few thousand calls a month.

**Where humans stay better:** complaints, bereavement and fraud victims, anything that needs judgement or discretion, callers who won't talk to a machine, and languages Vaani doesn't speak yet. The design keeps those callers one sentence from a colleague, with a note so they don't repeat themselves. Handed-off calls should also be shorter for the colleague (identity already checked, reason already written), but that isn't counted above.

**How the limits change with scale.** Human teams hit hiring, training and attrition limits, and peaks show up as queue time. Vaani hits vendor limits before money (section 4): Deepgram's concurrency and Groq's tokens per minute at the 1M tier mean contracts or self-hosted speech, which also lowers the price. Text to speech is the line to self-host first.

## Sources (checked 1 Dec 2026)

- Deepgram pricing: <https://deepgram.com/pricing>
- Groq models and prices: <https://console.groq.com/docs/models>; prompt caching: <https://console.groq.com/docs/prompt-caching>; older aggregator figure ($0.15/$0.60): <https://www.morphllm.com/groq-pricing>
- OpenAI gpt-4.1-mini: <https://developers.openai.com/api/docs/models/gpt-4.1-mini>
- Plivo India voice: <https://www.plivo.com/voice/pricing/in/>; older page: <https://devplivo.plivo.com/voice/pricing>
- Twilio India voice: <https://www.twilio.com/en-us/voice/pricing/in>
- Exotel billing model: <https://developer.exotel.com/docs/billing/pricing-model>; third-party Indian range: <https://www.enablex.io/insights/?p=4266>
- Vultr plans and regions (public API): <https://api.vultr.com/v2/plans>, <https://api.vultr.com/v2/regions>; bandwidth overage: <https://docs.vultr.com/support/platform/billing/what-is-the-bandwidth-overage-rate>
- E2E Networks GPU pricing: <https://www.e2enetworks.com/pricing.md>
- LiveKit agent server sizing (10–25 jobs per 4 cores / 8 GB, as quoted in search results from this page; the page itself was not opened): <https://docs.livekit.io/deploy/custom/deployments/>
- Sarvam Bulbul figures (third-party, unconfirmed; Sarvam's own rate card was not read): <https://invideo.io/blog/sarvam-bulbul-indian-tts/>, <https://www.activepieces.com/blog/sarvam-ai-api-pricing-per-token-rates-2026-guide>
- Rupee rate: <https://hdfcsky.com/news/rupee-rises-27-paise-to-close-at-93-92-against-us-dollar>
- Human call-centre ranges (checked 3 Dec 2026; vendor and consultancy pages, not primary data): seat rates <https://www.rethinkcx.com/resources/bpo-cost-index/india>, <https://www.wisemonk.io/blogs/call-center-india>, <https://www.hivedesk.com/blog/outsourcing/bpo-pricing-guide-2026>; banking handle time <https://www.elisiontec.com/how-leading-indian-banks-are-outperforming-2026-contact-center-benchmarks/>; cost per call and agent pay <https://www.yuverse.ai/resources/posts/cost-voice-bot-vs-human-call-centre-india>, <https://vozzo.ai/ai-vs-human-agents-cost-comparison-banking-call-centers>, <https://frejun.com/call-center-india/>
