# 4. A separate mock core-banking API, with fault injection

Status: accepted, 1 Dec 2026

## Context
The agent needs bank data. It could read Postgres directly, or call a service that behaves like a bank's core system.

## Decision
A separate HTTP service (FastAPI) in front of the database, because that's how a voice agent meets a real bank:
- **Two layers of auth.** A service token on every call proves the caller is our agent; the API isn't exposed publicly. Missing or short secrets stop the service at boot, so an empty token can never match.
- **A session per verified customer.** `/verify` returns a session signed by the API, bound to that customer id and that call id, valid 30 minutes. Every route that reads or changes a customer's data requires it, and re-checks that the customer is still active. So a hallucinated or injected customer id fails even though the agent holds the service token: the agent can only touch the customer who passed the second factor on this call. The one exception is a plain handoff ticket, because a locked-out caller is exactly who needs a human.
- **Ownership checks in SQL** under the session (`/v1/customers/{id}/accounts/{account_id}/...`), so a wrong account, card or transaction id returns 404, never another customer's data.
- **No full numbers leave it**: accounts and loans return the last 4 digits; cards only ever exist as the last 4.
- **The bank owns lockout**: three wrong answers lock the customer, as a real core system would, independent of the agent.
- **Phone lookup is a POST**, so phone numbers never appear in URLs, access logs or traces.
- **Fault injection** (`/admin/faults`): latency, error rate or timeouts per endpoint at runtime, for failover tests and debugging drills.

## Data
Generated, never copied: a fixed seed and date always build the same bank (200 customers, about 43,000 transactions over 6 months, cards, loans, tickets). Phone numbers use +91 5…, which isn't a mobile range in India. Ten demo callers each exercise one scenario; they're listed in the README.

## Revised 2 Dec 2026
- **A duplicate dispute returns `due_by`.** The second request for the same transaction now gets the existing ticket's due date, so the agent can say when to expect a reply.
- **A dispute on a credit gets 422.** The detail is `only a debit can be disputed`.
- **The seed is relative to the seed day.** Dates are set from the day of seeding, for example Kabir's statement date is the due date minus 20 days. A fixed seed on a fixed day still builds the same bank. Every seeded complaint uses a 7-day SLA.
- **A daily reseed at 04:00 IST**, run by a cron job on the host, so the relative dates never go stale.
