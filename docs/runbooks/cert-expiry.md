# Certificate expires soon

Alert `vba-cert-expiry` (warning). Dashboard: [Infra, panel 10](http://localhost:3300/d/vba-infra?viewPanel=10).

## What it means
One of the public TLS certificates (`cert-site`, `cert-lk`, `cert-grafana`, `cert-status`) expires in under 14 days, for 1 hour. One alert per probe job.

## First look
- Days left per job: `min by (job) ((probe_ssl_earliest_cert_expiry - time()) / 86400)`
- Probe working: `probe_success{job=~"cert-.*"}`
- On the server: `certbot certificates`
- Renewal log: `journalctl -u certbot --since "7 days ago"` (or the cron log)

## Likely causes
1. The renewal timer or cron did not run.
2. Renewal failed: port 80 blocked, DNS changed, or rate limit.
3. Renewed but nginx still serves the old certificate (no reload).
4. One host was left out of the certificate.

## Fix
- `certbot renew` (add `--dry-run` first to test).
- Reload the proxy: `nginx -t && systemctl reload nginx`.
- Re-check: the query above should jump back to about 90 days within a probe interval.
- Never print private keys or copy them into chat or tickets.

## Drill to reproduce
Run `min by (job) ((probe_ssl_earliest_cert_expiry - time()) / 86400)` in Explore. It returns four values of about 30 to 90 days. Copy `vba-cert-expiry` to a temporary rule (or use rule preview) with the threshold raised to `< 365`: it evaluates Firing. Delete the copy afterwards.
