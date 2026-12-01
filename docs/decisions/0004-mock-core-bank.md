# 4. A separate mock core-banking API, with fault injection

Status: accepted, 1 Dec 2026

## Context
The agent needs bank data. It could read Postgres directly, or call a service that behaves like a bank's core system.

## Decision
A separate HTTP service (FastAPI) in front of the database, because that's how a voice agent meets a real bank:
- **Service token** on every call; the API isn't exposed publicly.
- **Customer-scoped routes** (`/v1/customers/{id}/...`) that check ownership in SQL, so a wrong id from the LLM returns 404, never another customer's data.
- **No full numbers leave it**: accounts and loans return the last 4 digits; cards only ever exist as the last 4.
- **The bank owns lockout**: three wrong answers lock the customer, as a real core system would, independent of the agent.
- **Phone lookup is a POST**, so phone numbers never appear in URLs, access logs or traces.
- **Fault injection** (`/admin/faults`): latency, error rate or timeouts per endpoint at runtime, for failover tests and debugging drills.

## Data
Generated, never copied: a fixed seed and date always build the same bank (200 customers, about 43,000 transactions over 6 months, cards, loans, tickets). Phone numbers use +91 5…, which isn't a mobile range in India. Ten demo callers each exercise one scenario; they're listed in the README.
