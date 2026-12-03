# Run and deploy

Three paths, each step by step: a fresh local start, a new server (Vultr or EC2), and the routine redeploy. Every variable in `.env` is in [the table at the end](#env-reference).

## 1. Local, fresh start

Needs Docker (Docker Desktop on a Mac), [uv](https://docs.astral.sh/uv/), git and make.

1. Clone and start:

   ```bash
   git clone https://github.com/the-vishal-kumar/voice-banking-agent.git
   ```

   ```bash
   cd voice-banking-agent && make up
   ```

   `make up` copies `.env.example` to `.env` (only if `.env` is missing), builds the one image, starts the stack as project `voice-banking-agent-dev`, seeds the bank on first run and creates Phoenix's ingest key. The local defaults in `.env` work as they are, except for the three provider keys.

2. Add the provider keys to `.env`. Without them the stack runs, but a call can't hear or speak:

   | Variable | Where to get it |
   |---|---|
   | `DEEPGRAM_API_KEY` | console.deepgram.com, API Keys (speech to text and the voice) |
   | `GROQ_API_KEY` | console.groq.com/keys (the main LLM; the free tier works) |
   | `OPENAI_API_KEY` | platform.openai.com/api-keys, with a balance (the fallback LLM, used only when Groq refuses) |

3. Run `make up` again. Compose recreates the containers whose environment changed.

4. Open http://localhost:8200, pick a demo caller, press call and speak. The caller's date of birth is on the page. Grafana is at http://localhost:3300 (`admin`, `GRAFANA_ADMIN_PASSWORD` from `.env`), and the other URLs are in the README under [Run it](../README.md#run-it).

5. Check it: `make test` (lint, unit tests, API tests on a throwaway database). `make e2e` makes a real voice call as Aarav and uses provider credits.

Day to day: `make down` stops and keeps the data, `make up` starts again, `make seed` rebuilds the bank, `make logs s=agent` follows one service, `make help` lists the rest.

## 2. New server

Production runs on one Vultr `vc2-4c-8gb` (4 vCPU, 8 GB, Ubuntu 26.04 LTS; [decision 5](decisions/0005-hosting-and-capacity.md)). EC2 works the same way; its differences are in step 1.

### 1. Create the server

- **Vultr:** a 4 vCPU / 8 GB instance, Ubuntu 26.04 LTS, your SSH key added at creation. You log in as `root`.
- **EC2:** a 4 vCPU / 8 GB instance (`c7i.xlarge` is the closest), the Ubuntu 26.04 LTS AMI, 50 GB or more of gp3 disk, and an **Elastic IP**: LiveKit advertises a fixed public address to callers, so it must not change on a stop and start. You log in as `ubuntu`; run `sudo -i` first and use `/root` as on Vultr. Open the same ports in the **security group** that the bootstrap opens in `ufw` (both must allow them):

  | Port | Protocol | What |
  |---|---|---|
  | 22 | tcp | SSH (your address only is better) |
  | 80, 443 | tcp | nginx |
  | 7881 | tcp | LiveKit media over TCP |
  | 3478 | udp | TURN |
  | 5349 | tcp | TURN over TLS |
  | 50000-60000 | udp | WebRTC media |
  | 30000-40000 | udp | TURN relay |

### 2. Point DNS at it

Six A records, all to the server's public address: the site name and `lk.`, `turn.`, `grafana.`, `traces.` and `status.` in front of it. This repo uses `phone-banking-agent.gyaan.fun`.

**Another domain or address?** They are written in these files; change them before step 4:

| File | What to change |
|---|---|
| `Makefile` | `DOMAIN` (the certificate's six names come from it) |
| `ops/nginx/voice-banking-agent.conf` | the six `server_name` lines |
| `ops/livekit/livekit.prod.yaml` | `node_ip` (the public address) and `turn.domain` |
| `compose.prod.yaml` | the agent's `LIVEKIT_URL` |
| `ops/alloy/config.alloy` | the four public URLs probed for the certificate-expiry alert |
| `.env` | the URL variables in step 4 |

### 3. Base setup (once)

From your machine:

```bash
scp ops/server/bootstrap.sh root@<server>:/root/ && ssh root@<server> bash /root/bootstrap.sh
```

It installs Docker, nginx, certbot, ufw, git and make; turns SSH to keys only; opens the firewall ports above; adds 2 GB of swap; and prepares the disk-probe directory and the sysctl LiveKit's metrics bridge needs. It is safe to run again.

### 4. Clone and write `.env`

```bash
cd /root && git clone https://github.com/the-vishal-kumar/voice-banking-agent.git && cd voice-banking-agent
```

```bash
cp .env.example .env && chmod 600 .env
```

Then edit `.env`:

1. Uncomment the production block at the top: `COMPOSE_PROJECT_NAME`, `ENV=production`, `COMPOSE_FILE`, `GRAFANA_ROOT_URL`, `LIVEKIT_PUBLIC_URL` and the telemetry and uptime lines. Change the host names if your domain differs.
2. Replace all eight secrets with fresh values, one `openssl rand -hex 24` each: `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `CORE_BANK_TOKEN`, `ADMIN_TOKEN`, `POSTGRES_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, `PHOENIX_SECRET`, `PHOENIX_ADMIN_SECRET`. `make up` refuses to run while any of them still has its `.env.example` value, and so does every service.
3. Add the three provider keys (as in local step 2).
4. Optional: `SMTP_*` and `ALERT_EMAIL` for alert email, `DEMO_*` to change the public-demo limits.

Keep a copy of `.env` somewhere safe and private. It is the only place these secrets live.

### 5. Start it

```bash
make up && make uptime-provision
```

`make up` builds and starts all 13 containers, seeds the bank and creates Phoenix's ingest key (appended to `.env`). `make uptime-provision` writes the monitors and the public status page into Uptime Kuma.

### 6. nginx and the certificate

```bash
make prod-nginx && make prod-cert && make prod-cert-hook
```

- `prod-nginx` installs the site, creates the ops login for `traces.` and `status.` (user `admin`, password in `/root/.voice-banking-agent-ops-login`) and reloads nginx.
- `prod-cert` gets one Let's Encrypt certificate for all six names and turns on the HTTPS redirect. DNS must already point at the server.
- `prod-cert-hook` restarts LiveKit after each renewal, because TURN reads the certificate only at start.

Then restart LiveKit once so TURN picks up the new certificate: `docker restart voice-banking-agent-livekit-1`.

### 7. Daily reseed

The demo dates are relative to the seed day, so a host cron job reseeds every morning at 04:00 IST. Add it with `crontab -e` (the server's clock is UTC):

```
30 22 * * * cd /root/voice-banking-agent && make seed >> /var/log/voice-banking-agent-seed.log 2>&1
```

### 8. Check it

- The call page loads at `https://<domain>` and a call as Aarav reads his balance.
- `make ps`: every container up and healthy.
- `make uptime-check url=https://status.<domain>`: five monitors, all up.
- Grafana at `https://grafana.<domain>` shows the call on the Calls dashboard.

## 3. Redeploy

On the server, after pushing to `main`:

```bash
cd /root/voice-banking-agent && git pull --ff-only && make up && make prune && make seed
```

`make up` rebuilds the image and recreates only what changed. `make prune` removes this project's old images and the build cache, never volumes. `make seed` resets the demo bank. Run `make prod-nginx` too when `ops/nginx/` changed.

## Env reference

Every variable `.env.example` lists. "Local" is the value it ships with; "Production" is what the server needs.

| Variable | Local | Production | What it's for |
|---|---|---|---|
| `COMPOSE_PROJECT_NAME` | unset (Compose uses the dev name from `compose.yaml`) | `voice-banking-agent` | Compose project name |
| `ENV` | unset | `production` | Turns on the production checks (no example secrets) |
| `COMPOSE_FILE` | unset | `compose.yaml:compose.prod.yaml` | Adds the production overrides |
| `GRAFANA_ROOT_URL` | unset | `https://grafana.<domain>` | Grafana's public address, for links in alerts |
| `LIVEKIT_PUBLIC_URL` | unset | `wss://lk.<domain>` | Where the call page connects |
| `AGENT_METRICS_ADDR`, `LIVEKIT_METRICS_ADDR` | unset | `agent:9464`, `172.30.0.1:6789` | Where Alloy scrapes metrics |
| `LIVEKIT_PROBE_URL`, `HOST_DISK_MOUNTPOINT` | unset | `https://lk.<domain>/`, `/` | LiveKit-down alert, disk alert |
| `UPTIME_URL_CALL_PAGE`, `UPTIME_URL_LIVEKIT`, `UPTIME_URL_GRAFANA` | unset | public URLs | What Uptime Kuma checks |
| `POSTGRES_PASSWORD` | example value | `openssl rand -hex 24` | Database password |
| `CORE_BANK_TOKEN` | example value | `openssl rand -hex 24` | The agent's secret for the core-bank API |
| `ADMIN_TOKEN` | example value | `openssl rand -hex 24` | Protects `/admin/*` (fault injection) |
| `GRAFANA_ADMIN_PASSWORD` | example value | `openssl rand -hex 24` | Grafana's `admin` user |
| `PHOENIX_SECRET`, `PHOENIX_ADMIN_SECRET` | example values | `openssl rand -hex 24` each, different | Phoenix sessions; the admin secret creates the ingest key once |
| `PHOENIX_INGEST_API_KEY` | added by `make up` | added by `make up` | Alloy's key for sending LLM spans to Phoenix; never shown |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | example values | `openssl rand -hex 24` each | Shared by LiveKit, the agent and the call page |
| `SEED`, `SEED_AS_OF` | `42`, empty | same | Same seed and date build the same bank; empty date is today |
| `DEEPGRAM_API_KEY` | your key | your key | Speech to text and the voice |
| `GROQ_API_KEY` | your key | your key | Main LLM |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | your key, `gpt-6-luna` | same | Fallback LLM |
| `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `ALERT_EMAIL` | empty | optional | Alert email; empty means alerts show only in Grafana |
| `DEMO_TOKENS_PER_MIN_PER_IP` | `6` | same | Calls one address may start a minute |
| `DEMO_CALLS_PER_DAY` | `100` | same | Calls a day, all callers together |
| `DEMO_CALL_MAX_S` | `300` | same | Longest call in seconds; `0` is no limit |
| `DEMO_ACCESS_CODE` | empty | optional | When set, the call page asks for it |
