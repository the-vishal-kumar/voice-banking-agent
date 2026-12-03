#!/usr/bin/env bash
# One-time base setup of the voice-banking-agent server (Ubuntu 26.04 LTS), run as root:
#   scp ops/server/bootstrap.sh root@<server>:/root/ && ssh root@<server> bash /root/bootstrap.sh
# Then: clone the repo to /root/voice-banking-agent, create .env (fresh secrets, ENV=production,
# COMPOSE_FILE=compose.yaml:compose.prod.yaml), make up, make prod-nginx, make prod-cert, make prod-cert-hook.
# Every step, EC2 included: docs/DEPLOY.md.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

echo "== packages"
apt-get update -qq
apt-get upgrade -y -qq
apt-get install -y -qq docker.io docker-compose-v2 nginx certbot python3-certbot-nginx ufw git make unattended-upgrades >/dev/null
systemctl enable --now docker >/dev/null

echo "== ssh: keys only"
mkdir -p /etc/ssh/sshd_config.d
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin prohibit-password\n' > /etc/ssh/sshd_config.d/10-keys-only.conf
sshd -t && systemctl reload ssh

echo "== telemetry: disk probe directory and nginx's metrics bridge"
# Alloy mounts only this empty directory (on the root disk) to read disk free; never the host root.
install -d -m 755 /var/lib/voice-banking-agent/diskprobe
# nginx listens on the project network's gateway (172.30.0.1) for LiveKit's metrics; that address exists only
# once Docker has created the network, so let nginx bind it before then (nginx starts first at boot).
printf 'net.ipv4.ip_nonlocal_bind = 1\n' > /etc/sysctl.d/60-voice-banking-agent.conf
sysctl -q --system

echo "== firewall (rules added in place, never a reset: no window with the firewall off; safe to re-run)"
ufw allow 22/tcp comment 'ssh' >/dev/null # first, so enabling can't lock us out
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow 80/tcp comment 'http (certbot, redirect)' >/dev/null
ufw allow 443/tcp comment 'https' >/dev/null
ufw allow 7881/tcp comment 'livekit webrtc tcp fallback' >/dev/null
ufw allow 3478/udp comment 'livekit turn udp' >/dev/null
ufw allow 5349/tcp comment 'livekit turn tls' >/dev/null
ufw allow 50000:60000/udp comment 'livekit webrtc media' >/dev/null
ufw allow 30000:40000/udp comment 'livekit turn relay' >/dev/null
ufw allow from 172.30.0.10 to 172.30.0.1 port 6789 proto tcp comment 'livekit metrics to alloy' >/dev/null # Alloy's fixed address (compose.prod.yaml)
ufw --force enable >/dev/null
ufw status numbered

echo "== swap (2 GB, safety net only)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=10 >/dev/null && echo 'vm.swappiness=10' > /etc/sysctl.d/99-swappiness.conf
fi

echo "== versions"
docker --version; docker compose version; nginx -v 2>&1; certbot --version
free -m | head -2
