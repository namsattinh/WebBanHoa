# Bloom & Garden – MVP starter

A lightweight Auckland flower-store starter: FastAPI, SQLite and a responsive static storefront.

## Included
- Product catalogue seeded into SQLite (NZD)
- Shopping bag in browser
- Order enquiry endpoint with server-side price calculation
- Health endpoint at `/healthz`
- Store address and Google Maps directions link
- Single-worker service bound to `127.0.0.1:8761`
- Installer creates a dedicated Linux user and systemd service

## Important scope and limitations
This is an initial MVP, **not yet a production-ready ecommerce checkout**.
- Order submissions are stored as pending enquiries. No card is charged.
- Stripe Checkout and verified webhook handling are not implemented yet.
- No admin dashboard, stock management, delivery pricing, email notifications or customer accounts yet.
- Product artwork is placeholder botanical styling/emoji; replace with licensed product photography.
- Before public launch, add rate limiting, spam protection, privacy/terms, backups and operational monitoring.

## Install on the Oracle VM
Upload/extract this folder on the VM, then run from its root:
```bash
sudo bash deploy/install.sh
```
The installer does not edit Caddy, firewall rules, DNS, NASDAQ or ACF. It creates `/opt/bloomandgarden` and `bloomandgarden.service`. It backs up an existing `/opt/bloomandgarden` directory before replacing application files.

## Verify locally
```bash
curl -i http://127.0.0.1:8761/healthz
curl -i http://127.0.0.1:8761/api/products
```

## Next deployment step
After local verification, back up `/etc/nsv2-caddy/Caddyfile`, add a separate site block for `bloomandgarden.duckdns.org` proxying to `127.0.0.1:8761`, validate the candidate config, and arrange a controlled Caddy restart with rollback. Do not expose port 8761 publicly.

## Configuration
Database defaults to `/opt/bloomandgarden/data/store.db`. Keep database files out of source updates and back them up separately.
