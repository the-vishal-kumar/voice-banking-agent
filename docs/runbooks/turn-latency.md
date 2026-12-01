# Turn latency p95 high

Alert `vba-turn-latency` (warning). Dashboard: [Voice latency, panel 5](http://localhost:3300/d/vba-latency?viewPanel=5).

## What it means
The 95th percentile of end-to-end turn time (caller stops speaking to first audio back) is above **4.5 s**, over a 10 minute window, for 5 minutes, and at least 5 turns finished in that window. Fewer turns, or none, is not an alert (a single slow call at low volume does not page).

The **target** is p95 under 1.8 s, and the Latency dashboard draws that line (red). The alert does not use it: measured locally, ordinary traffic already sits above it (about 2.8 s p95 for template turns, 3.9 s for LLM turns), so paging at 1.8 s would fire all day. 4.5 s is about 0.6 s above the slowest ordinary stage (LLM turns), and the 5-turn floor keeps one slow call from paging. It fires on real degradation, such as a core-bank tool taking 2.5 s on top of the LLM (p95 about 4.8 s in QA's drill). It can't sit higher: the agent gives up on the core bank after 3 s, so a slower bank shows as "bank down", not as a slow turn, and a 5 s line would almost never be crossed. The gap between target and baseline is a tuning job (STT, endpointing, LLM first token), not an incident.

## First look
Open the panel, then narrow by stage and by tool.
- Which stage is slow: `histogram_quantile(0.95, sum by (le) (rate(voice_turn_llm_ttft_seconds_bucket[10m])))` (repeat for `stt_final`, `end_of_turn`, `tts_ttfb`)
- Core bank per tool: `histogram_quantile(0.95, sum by (le, tool) (rate(voice_tool_seconds_bucket[10m])))`
- LLM by provider: `histogram_quantile(0.95, sum by (le, provider) (rate(voice_llm_request_seconds_bucket[10m])))`
- Slow turns in Tempo: `{name="voice.turn" && span.e2e_ms > 1800}`

## Likely causes
1. Core bank slow: `voice_tool_seconds` high for one tool, slow corebank span in the trace.
2. LLM slow, or it fell back to OpenAI (see provider-fallback.md).
3. TTS first byte slow (`voice_turn_tts_ttfb_seconds`).
4. Host CPU saturated (Infra dashboard, Host CPU).
5. Injected fault left on (`/admin/faults`).

## Fix
- Clear injected faults: `make fault-clear`
- Slow core bank: `docker compose restart corebank`
- Slow agent after a long uptime: `docker compose restart agent`
- Provider slow: wait it out, or follow provider-fallback.md.

## Drill to reproduce
```
make fault-slow t=accounts ms=2500
make e2e          # three calls within 10 minutes: at least 5 turns, three of them balance turns
```
Expect the alert to fire after about 5 minutes above 4.5 s, and `voice_tool_seconds{tool="accounts"}` p95 above 2 s. Don't go above about 2800 ms: past the agent's 3 s core-bank timeout the call says the bank is down instead. Clear with `make fault-clear`.
