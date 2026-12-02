# Auth lock spike

Alert `vba-auth-locks` (warning). Dashboard: [Calls, panel 7](http://localhost:3300/d/vba-calls?viewPanel=7).

## What it means
Three or more customers were locked out during calls in the last 15 minutes. Customers already locked when the call started do not count. It fires with no delay.

## First look
- Locks: `sum(increase(voice_auth_attempts_total{result="locked"}[15m]))`
- Auth mix: `sum by (result) (increase(voice_auth_attempts_total[15m]))`
- Success rate: `sum(increase(voice_auth_attempts_total{result="ok"}[1h])) / clamp_min(sum(increase(voice_auth_attempts_total{result=~"ok|mismatch|locked"}[1h])), 1)`
- One call's attempts: `{service="agent"} | call_id="<id>" | json | msg=~"date heard|verify"`. `date heard` says which parts of a date code found in each caller turn (never the words); `verify` with `outcome="repeat"` is the same date said again, which costs no attempt.
- Calls: `{service="agent"} | json | msg="call ended"` (Calls dashboard, Recent calls), then open a `call_id`.

## Likely causes
1. Genuine mistakes: customers misremember the date of birth (low volume, spread out).
2. Guessing attack: many locks, many different customers, close together.
3. Speech-to-text mishearing dates (mismatches on correct answers; check the call logs).
4. Seed data changed, so real dates no longer match.

## Fix
- A guessing attack: check the web and call logs for one source, and block it at the edge.
- Mishearing: look at the `call_id` logs and trace, report to the speech provider settings owner.
- Data drift: `make seed` rebuilds demo data (wipes the bank tables, demo only).
- Locks do not clear until the customer is reset in the core bank.

## Drill to reproduce
Lock three demo customers within 15 minutes: on a call (browser or text-mode test), give three wrong dates of birth for each. Or lower the lock threshold to 1 for the drill and say so in your notes. Expect Firing at the third lock and the Locks panel to count them. Reset with `make seed`.
