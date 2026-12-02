# 5. One Vultr server for the whole stack, sized by measured memory

Status: accepted, 1 Dec 2026; revised 2 Dec 2026 (resized from 4 GB to 8 GB)

## Context
Everything that isn't a hosted model runs on one machine: LiveKit (media), the agent, the web page, the mock core bank, Postgres, and the observability stack (Grafana, Prometheus, Loki, Tempo, Alloy, Phoenix, Uptime Kuma). That is 13 containers. The server must be reachable on UDP for voice, stay up as a portfolio demo after the MVP, and cost as little as possible.

## Options
- **The existing Vultr server beside other sites.** 1 vCPU and about 1 GB free; the stack needs several times that. Rejected.
- **A free cloud tier (AWS, Oracle).** The personal AWS account had no credits left and an expired free tier (about ₹920 for 4 days); Oracle's Always Free capacity is hard to get in India regions. Not used.
- **Observability on Grafana Cloud's free tier, app on a small box.** Fits, but nothing about the telemetry would be self-hosted. Rejected.
- **A dedicated Vultr instance, paid from the account's prepaid credit ($229).** Chosen.

## Decision
A dedicated Vultr instance in Delhi NCR (closest region that offered the plan; Mumbai and Bangalore didn't), `voice-banking-agent`, 139.84.165.73.

- **1 Dec: `vc2-2c-4gb`** (2 vCPU, 4 GB, 80 GB SSD, $20 a month).
- **2 Dec: resized to `vc2-4c-8gb`** (4 vCPU, 8 GB, 160 GB SSD, $40 a month). Every container's memory limit must be at least 1.3× its measured peak under load. An hour of real calls, fault drills and dashboard load put that at about 4.2 GB for the whole stack, above the 3.8 GB the 4 GB box could give containers and above the box itself. The other options were dropping Phoenix (fits, loses the LLM view) or cutting headroom to 1.15× and leaning on swap (free, risky during live calls).

Memory budget on the 8 GB box: container limits add up to 5,536 MiB for what runs today, 1,120 MiB is held in reserve (the banking phase didn't need it; it is kept for a later Hindi voice or a self-hosted speech fallback), and the rest (about 1.2–1.5 GB) is left to the OS, nginx, Docker and page cache. Retention is 14 days for metrics, logs and traces.

## Cost of the choice
- $40 a month from prepaid credit: about 5½ months covered, then $40 a month unless moved.
- Vultr can't downgrade a plan. Going back to $20 means a new 4 GB server and a migration, and only after the stack is measured to fit it.
- One machine is one failure domain: a host fault takes voice, the bank and the telemetry down together. Uptime Kuma runs on the same box, so it can't report the box itself being down.

## When to revisit
- **More than a handful of concurrent calls** (the box hasn't been load-tested past two at once): split LiveKit and the agent onto dedicated-CPU nodes first, as in `docs/COST.md` (10,000 calls a month: two servers, about $120).
- **The reserve isn't enough** for a later Hindi voice or speech fallback, or Tempo or Prometheus keep growing past their limits at 14 days: move observability to its own box before cutting retention.
- **A real bank:** its own cloud or region (data residency), at least two nodes, and monitoring from outside the box. The full path from 100 to 1,000,000 calls a month is in `docs/COST.md`, section 4.

## Revised 2 Dec 2026 (banking phase)
The 1,120 MiB reserve stays unused after this phase. Policy search is BM25 in the agent process, about 0 MiB, and the new rate limiter's state is negligible (see [0007](0007-faq-lexical-retrieval.md)). We keep the reserve for a later Hindi voice or a speech fallback (see [0009](0009-language-scope.md)).
