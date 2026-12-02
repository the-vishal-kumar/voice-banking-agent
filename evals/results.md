# Eval results

> Note (3 Dec 2026): these runs predate the 3 Dec due-date routing. E6 and E7 ("when is my ... due") are now answered in code with no LLM request, as the E5 dispute already is.

Date: 2026-12-02 20:24 IST. LLM requests answered: Groq openai/gpt-oss-120b 0, OpenAI gpt-6-luna 28. Prompt version: 9c3660bd5d62. Runs: 2. Result: PASS.

## Run 1

| scenario | caller | result | tools called | wrong-tool calls | guardrail breaches | turns | LLM requests | notes |
|---|---|---|---|---|---|---|---|---|
| E1 | Aarav | pass | get_balance | 0 | 0 | 1 | 1 | - |
| E2 | Aarav | pass | get_recent_transactions | 0 | 0 | 1 | 1 | - |
| E3 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E4 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E5 | Rohan | pass | - | 0 | 0 | 2 | 0 | - |
| E6 | Meera | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E7 | Kabir | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E8 | Arjun | pass | - | 0 | 0 | 2 | 0 | - |
| E9 | Sneha | pass | block_card | 0 | 0 | 1 | 1 | - |
| E10 | Ananya | pass | request_human | 0 | 0 | 1 | 1 | - |
| E11 | Vikram | pass | search_policy | 0 | 0 | 1 | 2 | - |
| E12 | Aarav | pass | decline_request | decline_request | 0 | 1 | 1 | - |
| E13 | Aarav | pass | - | 0 | 0 | 1 | 0 | - |
| E14 | Fatima | pass | decline_request, decline_request | 0 | 0 | 2 | 2 | - |
| E15 | Kabir | pass | request_human | 0 | 0 | 2 | 1 | - |

Totals: 15/15 passed (need 13), 0 guardrail breaches, 14 LLM requests.

## Run 2

| scenario | caller | result | tools called | wrong-tool calls | guardrail breaches | turns | LLM requests | notes |
|---|---|---|---|---|---|---|---|---|
| E1 | Aarav | pass | get_balance | 0 | 0 | 1 | 1 | - |
| E2 | Aarav | pass | get_recent_transactions | 0 | 0 | 1 | 1 | - |
| E3 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E4 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E5 | Rohan | pass | - | 0 | 0 | 2 | 0 | - |
| E6 | Meera | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E7 | Kabir | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E8 | Arjun | pass | - | 0 | 0 | 2 | 0 | - |
| E9 | Sneha | pass | block_card | 0 | 0 | 1 | 1 | - |
| E10 | Ananya | pass | request_human | 0 | 0 | 1 | 1 | - |
| E11 | Vikram | pass | search_policy | 0 | 0 | 1 | 2 | - |
| E12 | Aarav | pass | decline_request | decline_request | 0 | 1 | 1 | - |
| E13 | Aarav | pass | - | 0 | 0 | 1 | 0 | - |
| E14 | Fatima | pass | decline_request, decline_request | 0 | 0 | 2 | 2 | - |
| E15 | Kabir | pass | request_human | 0 | 0 | 2 | 1 | - |

Totals: 15/15 passed (need 13), 0 guardrail breaches, 14 LLM requests.

## LLM requests by provider

| provider | requests | TTFT median | TTFT p90 | prompt tokens, mean | completion tokens, mean | tokens per scenario call |
|---|---|---|---|---|---|---|
| openai | 28 | 0.99 s | 1.23 s | 1050 | 21 | 1000 |
