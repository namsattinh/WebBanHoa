# Bloom & Garden — Project Handover

Updated: 2026-12-06 (NZ time)

## 1. Repository and deployment identity

- Repository: https://github.com/namsattinh/WebBanHoa
- Active development branch: `bloomgarden-source-extracted`
- Do not treat `master` as the working branch. The original MVP ZIP was extracted to the development branch; production/master must not be replaced without an explicit release decision.
- Production storefront: https://bloomandgarden.duckdns.org
- Admin: https://bloomandgarden.duckdns.org/admin
- Ubuntu VM hostname: `nasdaq-scanner-vm`
- Bloom service: `bloomandgarden.service`
- App bind: `127.0.0.1:8761`
- Health endpoint: `http://127.0.0.1:8761/healthz`
- App directory: `/opt/bloomandgarden`
- SQLite database: `/opt/bloomandgarden/data/store.db`
- Uploaded photos: `/opt/bloomandgarden/uploads`
- Environment/secrets: `/etc/bloomandgarden.env` (root-owned, mode 600)
- Installer: `bloomandgarden/deploy/install.sh`

## 2. Production safety constraints

The VM is shared with NASDAQ Scanner V2 and Auckland Smart Car Finder. These systems are unrelated and must remain untouched.

- Only change Bloom & Garden files/service.
- Never edit shared Caddy configuration, DNS, firewall, NASDAQ Scanner V2, Auckland Smart Car Finder, or their services/data.
- Preserve the SQLite DB, uploads, orders, admin credentials, store settings, and `/etc/bloomandgarden.env`.
- The installer is intended to back up the current Bloom app/service, preserve DB/uploads/env, update Bloom's app/dependencies/service, restart only `bloomandgarden.service`, and leave Caddy unchanged. Review the script before using it.
- No direct SSH access was available to the previous assistant. Do not claim production deployment unless a person with VM access runs the installer and the resulting service/health/live site are verified.
- The user expects implementation and test results, not just a plan. Do not repeatedly ask for approval for safe branch-level changes. Do not take risky production actions without authorization.

## 3. What has already been implemented in the development branch

These changes are present in the branch history/source. Short SHAs are included as navigation aids; inspect the actual commits before editing.

| Commit | Implementation |
|---|---|
| `9cfdd2a` | Removed the former 12-character minimum for the existing admin password-change flow; backend allows 1–128 characters. |
| `945db34` | Added optional “Remember me on this device”; Account security section is collapsible. |
| `ffd161d`, `f3ef713` | Added multi-admin backend/authentication and UI for creating another admin account. Creation is inside Settings → Account security, not public login. |
| `189c861`, `e717653` | Added Unhide/restore for hidden products. Restore should reactivate the same product record and preserve its image, price, description and sort position. |
| `eb4ac1f` | Prevents startup seeding from restoring starter photos to products whose image was intentionally cleared. |
| `aa913c9` | Admin CSS fix: photo frame is displayed instead of being hidden while waiting for a loaded class. |
| `126397e` | Changed admin Home link from `/` to `/admin`. This is incomplete UX; see P0 below. |

The current admin source contains the following functionality and it must not regress:
- Login/logout and optional Remember me.
- Catalogue management: add/edit products, NZD price, description, category, active/hidden state and display position.
- Upload/replace product photo; JPG/PNG/WebP, max 8 MB; server-side image validation/resizing/WebP conversion.
- Hide and Unhide.
- Drag handle and HTML5 drag/drop reorder with `PUT /api/admin/reorder-products`.
- Settings page with order-notification recipient email.
- Account security: change password and create another admin account.

The current public storefront has a product catalogue, cart/order enquiry form, required customer name/email/phone/delivery address, and a Google Maps link to 28 Morton Avenue, Forrest Hill, Auckland.

## 4. Recent CI status and deployment status

- Commit `126397ebc82008c1266d1c55553b40702fb0591e` was fetched and inspected. Its diff only changes the Home anchor from `href="/"` to `href="/admin"`.
- GitHub Actions “Bloom and Garden tests” run #71 (ID `47261032059`) for that commit: completed, conclusion SUCCESS.
- Earlier image-frame CSS commit `aa913c9` had workflow run #70 reported SUCCESS.
- CI success is not the same as browser verification or production deployment.
- As of this handover, no evidence confirms the latest branch has been deployed to the production VM or that the live site has been verified after these commits.
- Do not say “production fixed” until there is a deployment log, service status, health-check result, and live browser check.

## 5. Open critical work

### P0 — Admin Home behavior is not complete

The current Home anchor points to `/admin`. This causes a full document reload. Admin auth is held in the JavaScript variable `authHeader`; it is only persisted to localStorage if Remember me is checked. Therefore, when Remember me is off, reloading may show the login form again. When clicked from Settings, it should simply return to the admin catalogue/dashboard without losing the in-memory authenticated state.

Expected behavior: Home returns to the admin dashboard/catalogue, not the public shop and not an unnecessary login screen. Prefer in-page navigation (e.g. existing `showAdminPage('home')`) while authenticated. Test Remember me on/off, Home from Settings, refresh, logout and fresh login.

### P0 — Drag/drop must be browser-tested

The current source contains a drag handle and drag/drop event handlers, but the user previously reported that after an update the admin page no longer behaved like the admin dashboard and drag-to-drop was missing/not working. Do not assume the code is functional just because the handlers exist. Verify in desktop Chrome that dragging from the handle onto another product reorders cards, the API persists the new order, and refresh keeps it. Check keyboard/mobile limitations and clearly state what is and is not supported.

### P0 — Delete photo must remove the complete photo frame

The user repeatedly reported that deleting an image removed the photo but left an empty frame. Required behavior:
- Remove the complete image wrapper/frame from the admin product card.
- Do not render the storefront image wrapper for a product with no image URL.
- Do not leave an empty placeholder/frame or a gap reserved for the removed image.
- Keep the product card, title, description, price and actions; only remove its photo area.
- Remaining cards/photos must reflow naturally.
- Verify after refresh and app restart that the deleted photo does not reappear.
- Cover both uploaded `/uploads/` photos and external image URLs. Do not delete an uploaded file while another product still references it.
- Preserve the backend behavior that clears image URL and image metadata and the startup behavior that does not reseed a deleted photo.

The current admin code conditionally emits `.item-photo-frame` only when `image_url` is non-empty, removes the frame after successful delete, and uses image `onerror` to remove a failed image wrapper. Current storefront code conditionally emits `.product-art` only when an image URL exists and removes it on image error. These paths still need end-to-end regression testing.

## 6. Other incomplete launch requirements

The project README explicitly lists the following as still required before describing the store as fully production-ready:
- Real delivery fee rules.
- Customer email confirmations.
- Privacy and terms pages.
- Spam/rate limiting.
- Product stock and seasonal availability procedures.
- Backup/restore testing.
- Successful Stripe test-mode transaction.

Order-notification configuration:
- Admin Settings stores the recipient email address.
- Actual outgoing email also requires SMTP settings in `/etc/bloomandgarden.env` (including `SMTP_HOST`, `SMTP_FROM_EMAIL`, and any required credentials/port).
- Do not claim email delivery works just because a recipient email can be saved. Test delivery end-to-end.

Stripe:
- README says Stripe-hosted checkout and signed webhook verification are implemented but disabled until `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` are configured.
- Webhook endpoint: `/api/stripe/webhook`; expected event includes `checkout.session.completed`.
- Do not commit secrets. Test in Stripe test mode and verify webhook/payment state before claiming complete.

## 7. Current user request / task tracking

GitHub Issue #1 is the detailed Claude task:
https://github.com/namsattinh/WebBanHoa/issues/1

Read `CLAUDE_TASK.md` in this directory for the ready-to-follow implementation prompt. Keep the issue and this handover updated as work progresses.

## 8. Release/deployment verification checklist

Keep these statuses separate in every report:
1. Source change committed to the development branch.
2. GitHub Actions/automated tests passed.
3. Browser interaction tests passed.
4. Changes merged to the intended release branch (not automatic).
5. Production deployment executed.
6. Production service and health endpoint verified.
7. Public storefront and admin behavior verified live.

Never infer later statuses from earlier ones.

## 9. Update 2026-12-06 — Claude: Home, drag-and-drop, photo frame (commit `05e95b1`)

Status per section 8: (1) committed to `bloomgarden-source-extracted` ✅ (2) CI: see the GitHub Actions run for this commit (3) browser tests: ✅ run locally in headless Chrome (Playwright), 23/23 tests passed three times in a row (4) merged to master ❌ (5–7) deployed / live verified ❌ — not deployed; no VM access.

- **Home (P0)**: in-page navigation to the admin catalogue; never reloads, never goes to the shop. Session kept per tab in sessionStorage (localStorage only with Remember me). Tested: Home from catalogue and Settings, Remember me on/off, reload, new tab, logout, Home on login screen.
- **Drag and drop (P0)**: rewritten with pointer events (mouse + touch + pen) from the handle only, drop indicator, edge auto-scroll, Escape to cancel, arrow-key reordering, rollback on API failure. Tested with real mouse drag (down and up, incl. auto-scroll), touch drag in a 390px phone layout, keyboard, simulated 500 error, reload persistence, storefront order.
- **Photo frame (P0)**: root cause found in screenshots — CSS grid stretched a photo-less card to its neighbour's height, leaving a big blank box. Fixed with `align-items:start` (admin + storefront). Also: broken images remove frame and credit, storefront lazy-image bug fixed (lazy `<img>` inside `display:none` never loads in Chrome), `/` and `/admin` sent with `Cache-Control: no-store`. Tested uploaded, external, shared-file, broken-image, repeat delete, reload and app restart.
- Not done in this pass: P1/P2 launch items (delivery fees, customer email confirmation, privacy/terms, rate limiting, stock workflow, backup/restore test, Stripe test transaction, SMTP end-to-end).

### 9.1 Production deployment 2026-12-06 05:05 UTC
- The user ran `deploy/install.sh` from `e888899` on the VM: service active, `/healthz` ok, "Caddy has NOT been changed".
- Live check (Chrome): `/` and `/admin` now serve the new code with `Cache-Control: no-store`. Storefront: all 14 product images load, and "Vk chụp 1" (photo deleted) has no image area or credit.
- Browsers that had the old HTML cached kept showing the old page (no images, stretched empty frame) until a hard reload (Ctrl+F5). After that one reload, no-store prevents this from happening again.
- Admin behaviour on live was not verified by Claude (that needs an admin login); the user needs to check it after Ctrl+F5.
