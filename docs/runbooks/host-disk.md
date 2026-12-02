# Host disk low

Alert `vba-host-disk` (warning). Dashboard: [Infra, panel 3](http://localhost:3300/d/vba-infra?viewPanel=3).

## What it means
Free space on `/` is under 15 percent for 10 minutes. No data also fires. Loki, Tempo, Prometheus and Docker images are the usual growth.

## First look
- Free ratio: `node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"}`
- Free bytes: `node_filesystem_avail_bytes{mountpoint="/"}`
- Size of the three stores on the host: `docker system df -v`
- Compare with the host: `df -h /` (the two should agree within 5 percent; if not, the exporter sees the container disk)

## Likely causes
1. Docker images and build cache from deploys.
2. Logs or traces above their retention (14 days) because of volume.
3. Metrics database growth (14 days or 1 GB).
4. Core dumps or large files outside Docker.

## Fix
- `make prune` (removes this project's unused images and the build cache, never volumes).
- Check container log sizes: `docker system df`.
- Lower retention in the Loki or Tempo config, then `docker compose restart loki tempo`.
- Grow the disk if the above is not enough.

## Drill to reproduce
Use a preview: in Grafana, Alerting, copy `vba-host-disk` to a temporary rule and set the threshold to `< 0.99`. It evaluates Firing. Delete the copy afterwards. Record the real value alongside `df -h /`.
