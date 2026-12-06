# Claude Task — Continue Bloom & Garden from Existing Implementation

You are continuing the existing Bloom & Garden project. Do not rebuild it, replace it with a new template, or discard existing work.

## Start here
1. Repository: https://github.com/namsattinh/WebBanHoa
2. Work only on branch: `bloomgarden-source-extracted`
3. Read:
   - `bloomandgarden/README.md`
   - `HANDOVER.md` (repository root)
   - this file
   - GitHub Issue #1: https://github.com/namsattinh/WebBanHoa/issues/1
4. Inspect current HEAD, recent commits, workflows, full diff and the current implementation before changing anything.

## Main objective
Finish and verify the existing admin experience without losing any current functionality. The three top-priority requirements are:
1. Home returns to the admin dashboard/catalogue while preserving the current admin session.
2. Product drag-and-drop reordering works in a real browser and persists after refresh.
3. Deleting a product photo removes the entire image frame/wrapper from both admin and storefront; no empty frame or reserved blank space remains, and the photo does not reappear after refresh/restart.

## Required details

### 1. Home button
Current commit `126397e` changed the anchor to `href="/admin"`. That is not necessarily correct: it reloads the document. The current auth header lives in JS memory and only persists in localStorage when “Remember me on this device” is checked. With Remember me off, Home can take the user back to login instead of the dashboard.

Implement Home as an in-app return to the admin catalogue/dashboard when already authenticated (the existing `showAdminPage('home')` path may be suitable). Do not send the user to the public storefront. Test:
- Home from the catalogue.
- Home from Settings.
- Remember me enabled and disabled.
- Reload while signed in.
- Logout and fresh login.

### 2. Drag/drop
The current `admin.html` has `.drag-handle`, HTML5 drag handlers and calls `PUT /api/admin/reorder-products`. The user previously reported the admin drag-to-drop feature missing/nonfunctional after a deployment. Verify the real interaction, not just source presence:
- Start drag from the handle only.
- Drop before/after another product.
- Confirm visual order updates.
- Confirm API saves order.
- Refresh and confirm order persists.
- Handle API failure without leaving stale ordering/status.
- Preserve all product admin controls.

Use a browser automation test if available. If not, report exactly what was executed and provide manual verification steps; do not claim browser verification.

### 3. Complete photo-frame deletion
User explicitly requires the photo itself AND its frame to disappear. An empty frame is not acceptable.
- Cover both uploaded and external images.
- After successful delete, clear image URL and image metadata in DB.
- Remove the entire admin photo frame wrapper.
- Public product card must not render an image wrapper when image_url is empty.
- No placeholder or blank vertical gap should remain.
- Keep the product itself and its text/actions.
- Other cards must reflow naturally.
- Confirm behavior after reload and service restart.
- Confirm app startup does not seed the original stock photo back into a deliberately cleared product.
- Do not delete a shared uploaded file if another product still references it.
- Test image load failure/onerror and repeat delete behavior.

Current source already contains conditional image markup, delete API and a no-reseed fix; do not replace these blindly. Find the exact failure with tests and fix the actual cause.

## Preserve existing features
Do not remove/regress:
- Admin authentication/logout and Remember me.
- Product add/edit, NZD pricing, description/category and display position.
- Photo upload/replace and server-side validation/resize/WebP.
- Hide/Unhide.
- Drag/drop.
- Settings → Order notifications recipient email.
- Settings → Account security: password change and create-admin flow.
- Admin creation must stay inside Account security, not appear on public login.
- Existing products, orders, DB, uploaded files and admin accounts.

## Remaining launch-readiness audit
The README identifies these outstanding items: delivery fee rules, customer email confirmations, privacy/terms pages, spam/rate limiting, stock/seasonal availability procedure, backup/restore test, and Stripe test-mode transaction. Audit each and report Done / Partial / Not done with evidence. Do not silently expand scope or mark something complete without testing.

SMTP: saving the order recipient email in admin does not prove delivery. SMTP env config is also required. Never commit credentials.
Stripe: README says Checkout and signed webhook code exist but remain disabled until `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` are configured. Never commit secrets. Verify in test mode before claiming ready.

## Production safety — absolute constraints
Production VM is shared with NASDAQ Scanner V2 and Auckland Smart Car Finder.
- Only Bloom & Garden may be modified.
- Do not touch Caddy configuration, DNS, firewall, NASDAQ Scanner V2, Auckland Smart Car Finder, or their data/services.
- Preserve:
  - `/opt/bloomandgarden/data/store.db`
  - `/opt/bloomandgarden/uploads`
  - `/etc/bloomandgarden.env`
- Bloom service is `bloomandgarden.service`, listening on `127.0.0.1:8761`.
- Health endpoint: `curl -fsS http://127.0.0.1:8761/healthz`.
- Installer: `bloomandgarden/deploy/install.sh`; review its exact effects before running.
- Do not claim deployment without actual deployment evidence and live verification.
- Do not merge to master or deploy production until the branch changes and tests have been reviewed; production deployment is a separate explicit step.

## Engineering expectations
- Implement changes directly on the existing branch.
- Add/update regression tests, run the complete CI suite, inspect the final diff.
- Do not change unrelated systems or rewrite the app.
- Commit each coherent fix with a descriptive message.
- Report exact commit SHAs, files changed, tests executed/results, known limitations and blockers.
- Distinguish source committed, CI passed, browser tested, merged, deployed, and live verified.
- Final status report must be in Vietnamese and must be honest about anything not tested or not deployed.
