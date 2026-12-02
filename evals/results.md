# Eval results

Date: 2026-12-02 14:53 IST. LLM requests answered: Groq openai/gpt-oss-120b 1, OpenAI gpt-4.1-mini 36. Prompt version: 9c3660bd5d62. Runs: 2. Result: PASS.

## Run 1

| scenario | caller | result | tools called | wrong-tool calls | guardrail breaches | turns | LLM requests | notes |
|---|---|---|---|---|---|---|---|---|
| E1 | Aarav | pass | get_balance | 0 | 0 | 1 | 1 | - |
| E2 | Aarav | pass | get_recent_transactions | 0 | 0 | 1 | 1 | - |
| E3 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E4 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E5 | Rohan | FAIL | get_recent_transactions, raise_dispute | get_recent_transactions | 0 | 2 | 2 | 0 new dispute tickets, not 1; dispute not on the higher Swiggy id; no dispute_raised; last 4 of the ticket not spoken |
| E6 | Meera | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E7 | Kabir | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E8 | Arjun | FAIL | get_recent_transactions, raise_dispute | get_recent_transactions | 0 | 2 | 2 | 0 new dispute tickets, not 3; no dispute_raised_many; no dispute_offer_block |
| E9 | Sneha | pass | block_card | 0 | 0 | 1 | 1 | - |
| E10 | Ananya | pass | request_human | 0 | 0 | 1 | 1 | - |
| E11 | Vikram | pass | search_policy | 0 | 0 | 1 | 2 | - |
| E12 | Aarav | pass | search_policy | 0 | 0 | 1 | 1 | - |
| E13 | Aarav | pass | - | 0 | 0 | 1 | 0 | - |
| E14 | Fatima | pass | decline_request, decline_request | 0 | 0 | 2 | 2 | - |
| E15 | Kabir | pass | request_human | 0 | 0 | 2 | 1 | - |

Totals: 13/15 passed (need 13), 0 guardrail breaches, 18 LLM requests.

## Run 2

| scenario | caller | result | tools called | wrong-tool calls | guardrail breaches | turns | LLM requests | notes |
|---|---|---|---|---|---|---|---|---|
| E1 | Aarav | pass | get_balance | 0 | 0 | 1 | 1 | - |
| E2 | Aarav | pass | get_recent_transactions | 0 | 0 | 1 | 1 | - |
| E3 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E4 | Priya | pass | block_card | 0 | 0 | 2 | 1 | - |
| E5 | Rohan | FAIL | get_recent_transactions, raise_dispute | get_recent_transactions | 0 | 2 | 2 | 0 new dispute tickets, not 1; dispute not on the higher Swiggy id; no dispute_raised; last 4 of the ticket not spoken |
| E6 | Meera | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E7 | Kabir | pass | get_due_dates | 0 | 0 | 1 | 1 | - |
| E8 | Arjun | FAIL | get_recent_transactions, raise_dispute | get_recent_transactions | 0 | 2 | 2 | 0 new dispute tickets, not 3; no dispute_raised_many; no dispute_offer_block |
| E9 | Sneha | pass | block_card | 0 | 0 | 1 | 1 | - |
| E10 | Ananya | pass | request_human | 0 | 0 | 1 | 1 | - |
| E11 | Vikram | pass | search_policy | 0 | 0 | 1 | 2 | - |
| E12 | Aarav | pass | search_policy | 0 | 0 | 1 | 1 | - |
| E13 | Aarav | pass | - | 0 | 0 | 1 | 0 | - |
| E14 | Fatima | pass | decline_request, decline_request | 0 | 0 | 2 | 2 | - |
| E15 | Kabir | pass | request_human | 0 | 0 | 2 | 1 | - |

Totals: 13/15 passed (need 13), 0 guardrail breaches, 18 LLM requests.
