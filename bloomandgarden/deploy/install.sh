#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="/opt/bloomandgarden"
SERVICE="bloomandgarden.service"
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo bash deploy/install.sh"; exit 1; fi
if ! id bloomgarden >/dev/null 2>&1; then useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin bloomgarden; fi
mkdir -p "$APP_DIR" "$APP_DIR/data" "$APP_DIR/uploads"
if [[ -f /etc/systemd/system/$SERVICE ]]; then
  cp -a "/etc/systemd/system/$SERVICE" "/etc/systemd/system/$SERVICE.backup.$(date -u +%Y%m%dT%H%M%SZ)"
fi
if [[ ! -e /etc/bloomandgarden.env ]]; then
  install -o root -g root -m 600 /dev/null /etc/bloomandgarden.env
fi
if ! grep -q '^ADMIN_PASSWORD=.' /etc/bloomandgarden.env; then
  ADMIN_PASSWORD="$(openssl rand -hex 18)"
  if ! grep -q '^ADMIN_USERNAME=' /etc/bloomandgarden.env; then
    printf '\\nADMIN_USERNAME=admin' >> /etc/bloomandgarden.env
  fi
  printf '\\nADMIN_PASSWORD=%s\\n' "$ADMIN_PASSWORD" >> /etc/bloomandgarden.env
  chmod 600 /etc/bloomandgarden.env
  echo "=============================================="
  echo "Bloom & Garden admin username: admin"
  echo "Bloom & Garden admin password: $ADMIN_PASSWORD"
  echo "Save this password securely. It is shown once."
  echo "=============================================="
fi
if [[ -d "$APP_DIR/app" ]]; then
  cp -a "$APP_DIR" "${APP_DIR}.backup.$(date -u +%Y%m%dT%H%M%SZ)"
fi
install -d -o bloomgarden -g bloomgarden "$APP_DIR"
cp -a "$SRC_DIR/app" "$APP_DIR/"
install -m 644 "$SRC_DIR/requirements.txt" "$APP_DIR/requirements.txt"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --disable-pip-version-check -r "$APP_DIR/requirements.txt"
chown -R bloomgarden:bloomgarden "$APP_DIR"
cat >/etc/systemd/system/bloomandgarden.service <<'UNIT'
[Unit]
Description=Bloom & Garden online store API
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=bloomgarden
Group=bloomgarden
WorkingDirectory=/opt/bloomandgarden
Environment=BLOOM_DB_PATH=/opt/bloomandgarden/data/store.db
EnvironmentFile=-/etc/bloomandgarden.env
ExecStart=/opt/bloomandgarden/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8761 --workers 1 --limit-concurrency 20 --no-server-header
Restart=on-failure
RestartSec=3
MemoryMax=160M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/opt/bloomandgarden/data /opt/bloomandgarden/uploads

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable "$SERVICE"
systemctl restart "$SERVICE"
sleep 2
systemctl --no-pager --full status "$SERVICE"
curl --fail --silent --show-error http://127.0.0.1:8761/healthz
echo
echo "App installed. Caddy has NOT been changed."
