# 11. The agent ends the call on events, decided in code

Status: accepted, 3 Dec 2026

## Context
Today only three things end a call from our side: the demo cap (five minutes), an unknown caller, and the bank being down at the start. A caller who says goodbye, or walks away from the phone, keeps the call open until the cap or until they hang up. That wastes speech and LLM credit, and it feels wrong: a person on the phone would say goodbye and hang up.

## Decision
Vaani ends a call on three events. Code decides each one. The LLM never ends a call: there is no tool for it, and `TOOLS` and `SYSTEM_PROMPT` do not change.
- **The caller closes.** `auth.closing` judges the whole turn. Every word must be a close phrase ("bye", "that's all", "no thanks", "bas", "shukriya") or a filler ("thanks", "ok", "so much"). A "?" or any other word means the turn is not closing, so "thanks, and what's my balance" never ends the call. A pending yes or no blocks every closer: "bye" while a block awaits an answer goes to the yes or no gate. An offer of a colleague that is pending blocks the soft closers ("no thanks", "that's all") but not a HARD goodbye such as "bye", which leaves and so declines the offer.
- **The caller goes quiet.** The framework's `user_away_timeout` is set to 15 s (`IDLE_AFTER_S` in `main.py`). The first away repeats the open question, or asks "Is there anything else I can help you with?". After the second away, with no caller turn between, Vaani says she will end the call and does. Any caller turn resets the count. livekit-agents 1.9 does not restart the away window after the agent speaks while the user stays away, so after the idle line we call `session.reset_away_timer()`. Tools hold the window off (`_create_away_timer_hold`), so a slow bank call is never taken for silence.
- **Abuse after both offers.** Once Vaani has offered a colleague twice (`MAX_OFFERS`), or the call is already handed off, a frustrated remark gets the handoff line and then the end line.

The end line is played with interruptions off. The job shuts down only after playout, so the caller hears all of it.

The echo of "Is there anything else I can help you with?" is stripped before the answer is judged, with question words allowed for that one line. The yes-gate's echo strip keeps its rule (its run stops at question words), which would have left the "?" in "anything else I can help you with? No." and never ended the call.

## Consequences
- **About 33 s of silence ends a call**: 15 s, the idle line, 15 s.
- **A closing word plus a request never ends a call.** A turn that mixes them goes to the normal path.
- **A goodbye after an offer of a colleague ends the call.** This is accepted: leaving declines the offer.
- A colleague offered in free LLM text cannot be seen by code, so a soft closer after it can still end the call (known limit).
- New metric `voice_call_ends_total{reason}`, reasons `caller_closed`, `idle`, `abuse`, `demo_cap`, `caller_hung_up`, `unknown_caller`, `bank_down`, `other`. It is on the Calls dashboard, and `end_reason` is in "Recent calls".
- The demo cap stays as a cost guard and now shows as `reason="demo_cap"`.
- A language-model hang-up tool was rejected: it is not deterministic, and it would be a lever for prompt injection.
