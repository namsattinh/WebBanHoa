# Bloom & Garden – Auckland flower shop

A responsive flower storefront with a SQLite catalogue, NZD pricing, flower photography, order enquiries, and a password-protected product administration area.

## Storefront
- Public catalogue with 11 starter products and flower photography
- Prices displayed in NZD
- Required checkout fields: customer name, email, phone number and delivery address (shown with red asterisks)
- Optional SMTP notification email to the store when a customer submits an order enquiry; configure ORDER_NOTIFICATION_EMAIL, SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM_EMAIL in /etc/bloomandgarden.env. Until valid SMTP settings and a recipient inbox are configured, orders are saved in the database but no notification email is sent.
- Shopping bag and order enquiry with server-side price calculation
- Google Maps directions to 28 Morton Avenue, Forrest Hill, Auckland
- /healthz service health endpoint

## Product administration
Open /admin on the live website. The first deployment generates a unique admin password if one has not already been configured, prints it once in the installer output, and stores it in root-owned /etc/bloomandgarden.env (mode 600). The default username is admin.

The admin dashboard supports:
- Add a flower product with name, description, category and NZD price
- Upload or replace a product photo (JPG, PNG or WebP; max 8 MB)
- Automatically validate, resize and convert uploaded images to WebP
- Edit products and prices
- Hide products that are unavailable or out of season

Uploaded photos are stored under /opt/bloomandgarden/uploads, separate from application source files, and survive application updates. Product management endpoints require HTTP Basic authentication. The browser keeps the sign-in in sessionStorage for the current tab only (so a reload does not log the admin out); it is written to localStorage only when "Remember me on this device" is ticked. Logout clears both.

Forgot or cannot use the admin password? On the VM run (the password is typed at a hidden prompt):

    cd /opt/bloomandgarden && sudo BLOOM_DB_PATH=/opt/bloomandgarden/data/store.db venv/bin/python -m app.reset_admin_password

This writes `data/admin_auth.json`, which takes precedence over `ADMIN_PASSWORD` in `/etc/bloomandgarden.env` (editing the env file has no effect once a password was changed in the admin). Passwords may contain spaces, symbols and Vietnamese letters; the username is not case-sensitive.

Payments: customers pay a deposit (default 10% of the invoice total) by bank transfer when they order, using reference `BG<order number>`, and pay the balance in cash or by bank transfer on delivery/pickup. Enter the bank account, deposit % and GST rate in Admin → Settings → Payments; the checkout option appears once a bank account is saved. GST is added on top of product prices and shown on the bag, checkout and confirmation. Orders and their payment status (unpaid / deposit paid / fully paid / refunded) are managed in Admin → Orders. Stripe card payment stays off unless enabled there and keys are configured.

Delivery: at checkout the customer chooses **Delivery** or free **Pickup** (28 Morton Avenue; no address needed). Delivery costs a flat fee per trip (default NZ$50, up to 10 items per trip, so 11–20 items = 2 trips); both values are set in Admin → Settings → Payments. GST is calculated on goods plus delivery. The delivery address field suggests New Zealand addresses as the customer types, using OpenStreetMap data from the free Photon service (photon.komoot.io, no key; the typed text is sent to that service). A typed house number is kept and the street name is matched by prefix, so "30 mort" suggests "30 Morton Avenue". For Google-quality suggestions, enter a Google Maps browser API key in Admin → Settings → Payments (enable Maps JavaScript API and Places API (New), restrict the key to the site's domain); checkout then uses Google Places Autocomplete and falls back to OpenStreetMap if Google fails.

Photos: new uploads are automatically finished (levels, colour, sharpening); the unedited original is kept privately in `data/photo-originals/`. Admin → Settings → Photo quality → "Enhance existing photos" applies the finish once to older uploads. Storefront photos open in a zoom viewer with a slider (1×–4×), +/− buttons, mouse wheel, drag to pan and double-click.

Admin usage notes:
- **Home** returns to the admin catalogue inside the page (no reload, session kept). It never opens the public shop.
- **Reorder**: drag a product by its ⋮⋮ handle (mouse, touch or pen) and drop it on the left/right (or top/bottom on phones) half of another product. Keyboard: focus the handle and use the arrow keys. Escape cancels a drag. The new order is saved via `PUT /api/admin/reorder-products`; if saving fails the previous order is restored.
- **Delete product** (on each card and in the edit form) asks for confirmation, then permanently deletes the product with its photo, name and price from the admin and the shop. The uploaded photo file is removed unless another product still uses it. Deleted starter products are not re-created on restart. Past orders keep their own copy of the name and price. Use **Hide** to take a product off the shop temporarily.

Tests: `PYTHONPATH=. python -m unittest discover -s tests -v`. Browser tests (`tests/test_browser.py`) need `pip install playwright` and `python -m playwright install chromium` (or `BLOOM_CHROME_PATH=/path/to/chrome`).

## Starter catalogue and price positioning

The 11 launch products are curated starter examples, not a claim that every flower is currently in stock. Initial suggested retail prices range from NZ$59 to NZ$160. They are indicative shop prices, not wholesale costs or supplier quotes. Before accepting orders, confirm stem availability, seasonal substitutions, packaging, GST treatment, delivery cost and gross margin.

The suggested prices were benchmarked against publicly listed Auckland florist ranges:
- Market Flowers lists mixed bouquets around NZ$55–$160, including tulips from NZ$75–$110 and premium red roses at NZ$160: https://marketflowers.co.nz/collections/flowers-by-price
- Belle Bouquet lists smaller bouquets around NZ$49–$59 and larger seasonal arrangements around NZ$109: https://bellebouquet.co.nz/collections/bouquets
- The Flower Hub lists bouquets from around NZ$60 through premium arrangements around NZ$150: https://theflowerhub.co.nz/

## Photography and licensing

Initial catalogue images are sourced from Pexels pages that identify the photographs as free under the Pexels licence. Photographer/source credits are displayed with the product image. Review the current Pexels licence and each source page before commercial launch; do not use photographs copied from competing florist shops.

Photo source pages:
- Seasonal pink/white bouquet: https://www.pexels.com/photo/elegant-pink-and-white-flower-bouquet-on-white-background-28882160/
- Pink roses: https://www.pexels.com/photo/delicate-pink-roses-on-white-background-36507068/
- Bright mixed bouquet: https://www.pexels.com/photo/vibrant-floral-bouquet-with-sunflower-and-roses-37020762/
- Potted hydrangea: https://www.pexels.com/photo/vibrant-hydrangea-in-rustic-terracotta-pot-40479129/
- Protea and wildflowers: https://www.pexels.com/photo/vibrant-bouquet-featuring-protea-and-wildflowers-37520876/
- Pastel gift bouquet: https://www.pexels.com/photo/close-up-of-a-bouquet-15868193/
- Red roses: https://www.pexels.com/photo/a-bouquet-of-red-roses-6414329/
- Tulips: https://www.pexels.com/photo/tulips-bouquet-in-vase-20242459/
- Sunflowers: https://www.pexels.com/photo/a-sunflower-bouquet-14338854/
- White flowers: https://www.pexels.com/photo/a-bouquet-of-white-flowers-and-greenery-27898541/
- Hydrangea and rose: https://www.pexels.com/photo/bouquet-of-blooming-hydrangea-and-rose-6912850/

These are illustrative product photos. The actual arrangement, flower varieties and colours should match the item supplied, or the product description should clearly explain seasonal substitutions. For best brand consistency, replace stock images with your own photos as new arrangements are made.

## Install on the Oracle VM

Upload/extract this folder on the VM, then run from its root:

    sudo bash deploy/install.sh

The installer backs up an existing application directory and service unit, installs dependencies, preserves the SQLite database and uploaded image directory, and restarts only bloomandgarden.service. It does not edit Caddy, firewall rules, DNS, NASDAQ Scanner V2 or Auckland Smart Car Finder. The app listens only on 127.0.0.1:8761.

## Verify locally

    curl -i http://127.0.0.1:8761/healthz
    curl -i http://127.0.0.1:8761/api/products

## Stripe configuration

Stripe-hosted card checkout and signed webhook verification are implemented but remain disabled until credentials are configured in /etc/bloomandgarden.env:

    STRIPE_SECRET_KEY=sk_live_REPLACE_WITH_SECRET
    STRIPE_WEBHOOK_SECRET=whsec_REPLACE_WITH_SIGNING_SECRET

Register https://bloomandgarden.duckdns.org/api/stripe/webhook as a Stripe webhook endpoint and subscribe to checkout.session.completed. Never commit real credentials to GitHub. After configuration, restart only bloomandgarden.service.

## Before accepting public orders

Still required: real delivery fee rules, email confirmations, privacy/terms pages, spam/rate limiting, product stock and seasonal availability procedures, backup/restore testing, and a successful Stripe test-mode transaction. The website should not be described as fully production-ready until these are complete.


## Development handover

For continuation of the existing implementation, read the repository-root documents before changing code:

- [Project handover](../HANDOVER.md)
- [Claude continuation task](../CLAUDE_TASK.md)
- [GitHub task / acceptance criteria](https://github.com/namsattinh/WebBanHoa/issues/1)

These documents describe implemented changes, outstanding bugs, production safety constraints and release verification requirements.
