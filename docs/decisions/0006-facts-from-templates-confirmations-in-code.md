# 6. Facts from templates, confirmations in code

Status: accepted, 2 Dec 2026

This is decision 6 of the banking plan, written up now. Cite it by this title, because ADR numbers don't match the plan's numbers.

## Context
A voice agent for a bank must never say a wrong balance, a wrong date or a wrong card, and must never block a card or raise a dispute because the LLM guessed that the caller agreed. An LLM is good at understanding a caller and bad at being exact. So we split the work.

## Decision
The LLM picks tools. Code says the facts and takes the confirmations.

- **Every fact comes from a template.** The bank's answer (balance, due dates, transactions, ticket numbers) goes into a fixed sentence with the numbers filled in by code. The LLM never phrases a fact. The one place it writes free text is the FAQ answer, and code checks that before it is spoken (see [0007](0007-faq-lexical-retrieval.md)).
- **The LLM only picks a tool.** There are 9 tools, declared in every state, and none of them moves money. A test fails if a tool is added or a tool name suggests moving money.
- **Block, dispute and the locking date wait for a yes in a later turn.** `block_card` and `raise_dispute` only set `Call.pending`. They never act. The same goes for a date of birth read back after the first mismatch (the one that can lock the customer). The write goes to the bank only after the caller says yes in a later turn.
  - Yes and no are judged in code, on the whole turn. It is a yes only if every word is a listed yes word or phrase, a filler, or the action's own echo ("block it"). Any refusal or negation makes it a no. A question or an auxiliary word ("do I", "is that") makes it unclear. (The first rule, a yes word anywhere minus a list of negations, let "I cannot confirm that" block a card; see [decision 8](0008-guardrails-what-the-llm-never-sees.md).)
  - Vaani's own words coming back through the caller's microphone are taken off first, matched against her whole question. A yes said before any of the question was played gets the question again.
  - If the turn is unclear, Vaani asks again once. The second time, the item is cancelled.
  - So a caller who says "yes" while the LLM misheard, or an injected "yes" in the same turn that set the pending item, can't confirm anything.
- **Transaction text never reaches the LLM.** Merchant names and descriptions come from the bank and aren't trusted. They only go into templates. The LLM sees tool results as short phrases built by code, not the bank's own text.
- **Lines are split into fixed and variable sentences.** A fixed sentence has no filled-in values (for example `confirm_again` or `time_warning`). A variable sentence has them (an amount, a last 4, a date). We keep the two apart so a later phase can cache the audio of the fixed ones and only synthesise the variable ones. Nothing is cached yet.

## Consequences
- Wrong facts need a wrong template or a wrong bank answer, both of which are testable. They don't need a bad LLM turn.
- Confirmations cost one extra turn. For a bank that is the right price.
- Replies sound more fixed than an LLM would write them. We accept that.
- Code runs before the LLM (`Call.hear`, then `Call.screen`), so many turns need no LLM call at all. That also saves time and money (`llm_calls_avoided`).
- The LLM can still choose the wrong tool. The tool's own checks, the bank's session and the confirmation step limit what a wrong choice can do.
