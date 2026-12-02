# 9. Language scope: English replies, Hinglish understood

Status: accepted, 2 Dec 2026

## Context
Some demo callers speak Hindi or a Hindi-English mix. We checked what the speech provider supports on 2 Dec 2026, from Deepgram's documentation: the "Models and languages overview" page for speech to text, and the "Aura-2 voices" list for text to speech.

- **Nova-3, speech to text.** Streams Hindi (`hi`) and code-switched Hindi and English (`language=multi`, recommended for Hinglish, with endpointing at 100 ms). It costs $0.0058 a minute with `multi`, against $0.0048 for English.
- **Aura-2, text to speech.** No Hindi voice. It has English, Spanish, German, French, Dutch, Italian and Japanese.
- **Flux.** Has `-hi` voices, but we haven't measured its first-byte latency. It would be a new speech path to build and test.

## Decision
- **Replies stay in English.** The prompt says so, and `service-hours.md` says voice support is "in English". We don't reply in Hindi.
- **Hinglish is understood, only after VERIFIED.** When a caller whose language is `hi` or `hinglish` becomes VERIFIED, speech to text switches to `language="multi"` and logs `stt language`. The model id is the same, so only the rate changes. The higher rate goes in `docs/COST.md`.
- **Dates stay on `en-IN`.** Until the caller is VERIFIED, speech to text stays on `en-IN`, so dates of birth keep going through the English parser and the guarantee in [0008](0008-guardrails-what-the-llm-never-sees.md) holds.
- **Hindi date parsing: no.** We won't build it.
- **Gate V14 needs a human caller (2 Dec).** Rohan verifies with an English date, then says "Swiggy ne do baar paise kaat liye"; that must lead to the dispute in 3 of 3 voice tries. The automated voice test can't run it: its English test voice reads the sentence so that Vaani heard "Swiggy and Dew Bar pays cut lie". The switch itself works by voice: Meera (profile `hi`) verifies, speech to text moves to `multi`, and her English EMI question is answered (8 of 9 runs, ours and QA's; the miss was the LLM fallback picking the wrong tool). Code routes the Hinglish phrasing ("do baar ... kaat") to the dispute without the LLM. If a human Hinglish caller fails V14, we cut the switch and record it in `docs/JOURNEY.md`.

## Consequences
- A Hindi caller hears English. For the demo that is clear and honest, and it avoids a voice we can't test.
- The switch to `multi` costs about 21% more per minute of listening, for Hinglish callers after they verify. English callers pay nothing extra.
- Hindi number words for a date of birth are not read, so a Hindi caller must say the date in English. This is also the known limit in 0008.
- The Flux `-hi` voices and the self-hosted speech fallback are the way to Hindi replies. We'd measure latency first. The memory reserve in [0005](0005-hosting-and-capacity.md) is kept for that.
