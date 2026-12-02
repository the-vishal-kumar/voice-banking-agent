# 8. Guardrails and what the LLM never sees

Status: accepted, 2 Dec 2026

## Context
The LLM is hosted by someone else, its requests are logged by someone else, and a caller can say anything to it. A caller's date of birth is the second factor for the bank, so it must never reach the LLM. Callers may also try to inject instructions, ask for money to be moved, or read a full number out of the model.

## Decision: the date of birth never reaches the LLM (M1)
Three parts, all required.

1. **Gate in `Vaani.llm_node`.** While the caller is not VERIFIED, if the last user message has any date part or 4 or more digits in a row, `llm_node` returns an empty stream and makes no request. Every request passes this node, including preemptive generation (checked in livekit-agents 1.9.0).
2. **Scrub in `Vaani.llm_node`.** In every request copy of the history, `scrub()` replaces two kinds of message with a placeholder:
   - earlier date turns, kept in `Call.redact_texts` (the texts heard while not verified that had date parts);
   - read-back lines, kept in `Call.redact_lines`.

   The read-back part is the one we added after the pre-flight check. `session.say` commits its line to the history (`add_to_chat_ctx=True`). The `mismatch` and `dob_confirm` lines speak the heard date, so a date of birth could have reached the LLM as an assistant message. Now those lines become `[date of birth read back; handled by code]`.
3. **History placeholder.** In `on_user_turn_completed`, while not verified, a turn with date parts has its content replaced by `[date of birth given; handled by code]` before it is committed.

The spec says `redact_turns`, meaning turn indices. We track the texts, because chat items carry no turn number. Code-handled turns also raise `StopResponse`, which returns before the user message is added to the history.

**Known limit.** A date the parser can't read is not seen as a date, so it can still reach the LLM. The clearest case is Hindi number words. Hindi and Hinglish callers stay on `en-IN` speech to text until they are VERIFIED, which narrows this (see [0009](0009-language-scope.md)). A date said in Hindi words is still not covered.

## Decision: other guardrails
- **Injection and money movement are caught before the LLM.** Two regexes in `Call.screen` run in a fixed order: injection first, then money movement, then a frustration cue. A match speaks a fixed line and no LLM call is made. The LLM may also call `decline_request` for advice, off-topic, unsupported or injection, so the two layers back each other. Each event counts in `voice_guardrail_events{kind,by}` with `by` set to `code` or `llm`.
- **No full number is spoken.** Every LLM text reply is held until the stream ends. After removing spaces and hyphens between digits, a run of 5 or more digits, or 5 or more digit words in a row, replaces the reply with `number_redacted`. Templates only use the last 4 digits.
- **FAQ answers must be grounded.** After `search_policy`, `faq.grounded_answer` checks every number in the answer against the source text. A failure speaks `faq_unsure` (see [0007](0007-faq-lexical-retrieval.md)).
- **No money-moving tool.** The 9 tools are fixed, and a test guards the list.
- **Bank text stays out.** Transaction descriptions and merchant names go into templates only (see [0006](0006-facts-from-templates-confirmations-in-code.md)). A spoken template line joins the chat history, so a line that carries them (the recent transactions, a dispute confirmation) reaches the LLM as a neutral note, such as "[read out the caller's last five transactions]", with anything said after it (an offer of a colleague) kept. A follow-up like "dispute the second one" is resolved in code against the list Vaani last read out, so the LLM never needs a merchant name (since 2 Dec, QA round 2).
- **Logs carry no caller text.** A guardrail event writes a span event and a log line with only the kind and who caught it.

## Decision: no transcript masking on the page
We don't mask the transcript on the call page. The page shows the caller their own words, in their own browser, so masking hides nothing from anyone who shouldn't see it and makes the page harder to use. The guarantee we make is about the LLM and the logs, not about the caller's own screen. If the page ever shows another person's calls, this changes.

## Consequences
- A change to livekit-agents can break part 2 or 3 without a test failing in the library. The eval harness runs the turn hook itself, because `AgentSession.run(user_input=...)` skips it.
- The placeholders cost nothing at run time, and the LLM can still tell that a date was given.
- Regexes miss paraphrased injections. The LLM's own `decline_request` and the lack of a money-moving tool are what limit the harm.
- The number filter can drop a good reply, and then the caller hears `number_redacted`. We accept that for a bank.

## Revised 2 Dec 2026 (QA round 1)
- **Interrupted read-backs.** A barge-in commits only the part of a line that was spoken, so read-back lines are matched by prefix when the history is scrubbed.
- **Tool arguments.** A `verify_date_of_birth` call's arguments are replaced too, in case the model ever passes a date the parser missed.
- **Guardrail turns and the preemptive request.** The injection and money-movement check ran only after the turn ended, so the framework's preemptive request had already carried the text to the LLM. `llm_node` now drops such a turn too, so no request is made.
- **FAQ grounding** runs only on the reply to the search's own output, never on a later reply.
- **Known limit.** A preemptive reply that completes and is then discarded still passes the reply checks, so it can count an event for a reply nobody heard.
- **Disputes in code.** A plain dispute request is found and confirmed in code, and a bank write needs a word that only means yes; a bare "ok" or "ji" is asked again. A plain due-date question is answered in code too (3 Dec), so the LLM cannot refuse a caller's own EMI question.
- **Her own words are never the yes (3 Dec).** A yes said before any of the question was played gets the question again, and Vaani's own question coming back through the caller's microphone is taken off before the yes-or-no check; a refusal or a question anywhere in the turn still wins.

## Revised 2 Dec 2026 (QA round 2)
- **A negation is a no.** "That's not correct" and "I didn't confirm" hold a yes word, and they blocked a card and raised a ticket. Any negation in the turn (not, n't, never, nahi, mat) now makes it a no, for bank writes and for the date read-back (where it re-asks and spends no attempt; decided by the orchestrator).
- **Questions never start a dispute.** "Is my money safe from fraud" or "why was I charged again for my EMI" go to the LLM and the policies. Code routes only a plain complaint, and "fraud" on its own is a topic, not a complaint.
- **No preemptive request before verification.** The agent starts with the framework's preemptive generation off and turns it on at verification, so the first LLM request of a call comes after it (checked in Tempo: a voice call with a wrong date, a read-back, a no and a yes had no `llm.request` span).
- **Bank text** is replaced by notes in the LLM's copy of the history (above).

## Revised 2 Dec 2026 (QA round 3)
- **A yes is the whole turn, not a word in it.** "I cannot confirm that" blocked a card by voice: the turn held "confirm", and "cannot" slipped past the list of negations. Rounds 2 and 3 each found a new gap in that list, so the rule is inverted: a bank write or the date read-back takes a turn as yes only if every word in it is a yes word, a filler, a polite word or the action's echo, with no question form. Any negation or refusal is a no; anything else is asked again once, then cancelled. A question or auxiliary word anywhere in the turn makes it unclear too (speech to text drops "?"), and words are read in any script: Devanagari yes and no forms are known, and any unknown word fails closed. QA round 4 found "am" and "you" still passing as fillers ("yes, am I right" blocked a card in a unit probe), and one action's echo confirming the other ("yes, block my card" on a pending dispute); both are closed, and a write now takes only its own action's echo.
