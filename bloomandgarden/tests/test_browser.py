"""Real-browser regression tests for the admin Home button, drag-and-drop reordering and
complete photo-frame removal (admin + storefront).

They start the real app with uvicorn on a temporary database/upload folder and drive
Chromium through Playwright. Skipped automatically when Playwright or a browser is missing.
Set BLOOM_CHROME_PATH to use a specific Chrome/Chromium binary.
"""
import io
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from PIL import Image

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - CI installs playwright
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "browser-test-secret"


def _png_bytes(color=(200, 80, 120), size=(400, 300), fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


REQUIRE_BROWSER = os.getenv("BLOOM_REQUIRE_BROWSER_TESTS") == "1"  # set in CI: never skip silently


@unittest.skipIf(sync_playwright is None and not REQUIRE_BROWSER, "playwright is not installed")
class AdminBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "store.db"
        cls.upload_dir = Path(cls.tmp.name) / "uploads"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.server = None
        cls._start_server()
        cls.pw = sync_playwright().start()
        launch = {"headless": True}
        if os.getenv("BLOOM_CHROME_PATH"):
            launch["executable_path"] = os.environ["BLOOM_CHROME_PATH"]
        try:
            cls.browser = cls.pw.chromium.launch(**launch)
        except Exception as exc:  # pragma: no cover
            cls.pw.stop()
            cls._stop_server()
            if REQUIRE_BROWSER:
                raise
            raise unittest.SkipTest(f"Chromium not available: {exc}")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls._stop_server()
        cls.tmp.cleanup()

    @classmethod
    def _start_server(cls):
        env = dict(os.environ, BLOOM_DB_PATH=str(cls.db_path), BLOOM_UPLOAD_DIR=str(cls.upload_dir),
                   ADMIN_USERNAME="admin", ADMIN_PASSWORD=PASSWORD, PYTHONPATH=str(ROOT))
        for key in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "SMTP_HOST"):
            env.pop(key, None)
        cls.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + "/healthz", timeout=1)
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    @classmethod
    def _stop_server(cls):
        if cls.server:
            cls.server.terminate()
            cls.server.wait(10)
            cls.server = None

    # ---------- helpers ----------
    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        # Starter products use external Pexels photos; serve a local stand-in so tests are
        # deterministic and offline.
        self.context.route("**/images.pexels.com/**", lambda route: route.fulfill(
            status=200, content_type="image/png", body=_png_bytes()))
        self.context.route("https://fonts.googleapis.com/**", lambda route: route.abort())
        self.page = self.context.new_page()
        self.page.on("dialog", lambda d: d.accept())

    def tearDown(self):
        self.context.close()

    def sql(self, query, params=()):
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(query, params).fetchall()
            conn.commit()
            return rows

    def api_order(self):
        return [r[0] for r in self.sql("SELECT id FROM products ORDER BY sort_order,category,name")]

    def login(self, remember=False, page=None):
        page = page or self.page
        page.goto(self.base + "/admin")
        page.fill("#password", PASSWORD)
        if remember:
            page.check("#rememberMe")
        page.click("#loginForm button[type=submit]")
        page.wait_for_selector("#workspace:not(.hidden) #products .item")

    def dom_order(self):
        return self.page.eval_on_selector_all("#products .item", "els => els.map(e => e.dataset.productId)")

    def drag(self, source_id, target_id, side):
        handle = self.page.locator(f'.item[data-product-id="{source_id}"] .drag-handle')
        target = self.page.locator(f'.item[data-product-id="{target_id}"]')
        handle.scroll_into_view_if_needed()
        hb = handle.bounding_box()
        self.page.mouse.move(hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2)
        self.page.mouse.down()
        self.page.mouse.move(hb["x"] + hb["width"] / 2 + 10, hb["y"] + hb["height"] / 2 + 10)
        # Hold the pointer at the viewport edge so the page auto-scrolls to the target.
        viewport_h = self.page.viewport_size["height"]
        for _ in range(100):
            tb = target.bounding_box()
            if tb["y"] + tb["height"] / 2 < 90:
                self.page.mouse.move(hb["x"], 2)
            elif tb["y"] + tb["height"] / 2 > viewport_h - 90:
                self.page.mouse.move(hb["x"], viewport_h - 2)
            else:
                break
            self.page.wait_for_timeout(50)
        hb = {"x": hb["x"], "y": 2 if tb["y"] < 0 else hb["y"], "width": 0, "height": 0}
        tb = target.bounding_box()
        x = tb["x"] + tb["width"] * (0.8 if side == "after" else 0.2)
        y = tb["y"] + tb["height"] / 2
        for i in range(1, 11):
            self.page.mouse.move(hb["x"] + (x - hb["x"]) * i / 10, hb["y"] + (y - hb["y"]) * i / 10)
        self.page.mouse.up()

    # ---------- Home ----------
    def test_home_returns_to_catalogue_without_losing_session(self):
        self.login(remember=False)
        self.page.evaluate("window.__noReload = 1")
        self.page.click("#settingsBtn")
        self.assertTrue(self.page.is_visible("#settingsPage"))
        self.assertFalse(self.page.is_visible("#adminHome"))
        self.page.click("#homeBtn")
        self.page.wait_for_selector("#adminHome:not(.hidden)")
        self.assertFalse(self.page.is_visible("#settingsPage"))
        self.assertFalse(self.page.is_visible("#login"))
        self.assertTrue(self.page.is_visible("#settingsBtn"))
        self.assertEqual(self.page.evaluate("window.__noReload"), 1, "Home must not reload the page")
        self.assertTrue(self.page.url.endswith("/admin"))
        # Home from the catalogue itself keeps the dashboard.
        self.page.click("#homeBtn")
        self.assertTrue(self.page.is_visible("#adminHome"))
        self.assertEqual(self.page.evaluate("window.__noReload"), 1)
        # Remember me OFF: a reload in the same tab keeps the session, not persisted to localStorage.
        self.assertIsNone(self.page.evaluate("localStorage.getItem('bg_admin_auth')"))
        self.page.reload()
        self.page.wait_for_selector("#workspace:not(.hidden) #products .item")
        self.assertFalse(self.page.is_visible("#login"))
        # A new tab/browser session with Remember me OFF must sign in again.
        other = self.context.new_page()
        other.goto(self.base + "/admin")
        other.wait_for_selector("#login:not(.hidden)")
        other.close()
        # Logout then reload: login form, no session left.
        self.page.click("#logoutBtn")
        self.assertTrue(self.page.is_visible("#login"))
        self.page.click("#homeBtn")  # Home on the login screen stays on the login screen
        self.assertTrue(self.page.is_visible("#login"))
        self.assertFalse(self.page.is_visible("#workspace"))
        self.page.reload()
        self.page.wait_for_selector("#login:not(.hidden)")
        self.assertFalse(self.page.is_visible("#workspace"))

    def test_login_and_change_password_with_spaces_symbols_and_vietnamese(self):
        self.login()
        new = "Mật khẩu bộ đội!1"
        self.page.click("#settingsBtn")
        self.page.click("summary:has-text('Account security')")
        self.page.fill("#newPassword", new)
        self.page.fill("#confirmPassword", new)
        self.page.click("#passwordForm button[type=submit]")
        self.page.wait_for_function("document.querySelector('#passwordStatus').textContent.includes('changed successfully')")
        # Still signed in with the new header: Settings data and catalogue load.
        self.page.click("#homeBtn")
        self.page.click("#adminHome button:has-text('Refresh')")
        self.page.wait_for_selector("#products .item")
        self.page.click("#logoutBtn")
        # Typed like a phone keyboard would: capitalised username with a trailing space.
        self.page.fill("#username", "Admin ")
        self.page.fill("#password", new)
        self.page.click("#loginForm button[type=submit]")
        self.page.wait_for_selector("#workspace:not(.hidden) #products .item")
        self.assertFalse(self.page.is_visible("#login"))
        # Restore the original password for the other tests.
        self.page.evaluate("""p => fetch('/api/admin/change-password',{method:'POST',headers:{Authorization:authHeader,'Content-Type':'application/json'},
            body:JSON.stringify({new_password:p,confirm_password:p})}).then(r=>r.status)""", PASSWORD)
        (self.db_path.parent / "admin_auth.json").unlink(missing_ok=True)

    def test_show_password_checkbox_reveals_for_10_seconds(self):
        self.page.clock.install()
        self.page.goto(self.base + "/admin")
        self.assertEqual(self.page.locator("input[type=password]").count(), 5)
        self.assertEqual(self.page.locator(".show-pw input[type=checkbox]").count(), 5)
        self.page.fill("#password", "secret value")
        self.page.check("#passwordShow")
        self.assertEqual(self.page.get_attribute("#password", "type"), "text")
        self.assertIn("10s", self.page.text_content("label:has(#passwordShow)"))
        self.page.clock.run_for(9000)
        self.assertEqual(self.page.get_attribute("#password", "type"), "text")
        self.page.clock.run_for(1100)
        self.assertEqual(self.page.get_attribute("#password", "type"), "password")
        self.assertFalse(self.page.is_checked("#passwordShow"))
        self.assertEqual(self.page.input_value("#password"), "secret value")
        # Unchecking early masks at once.
        self.page.check("#passwordShow")
        self.page.uncheck("#passwordShow")
        self.assertEqual(self.page.get_attribute("#password", "type"), "password")
        # Settings password fields have their own toggles; form reset masks them.
        self.page.fill("#password", PASSWORD)
        self.page.click("#loginForm button[type=submit]")
        self.page.wait_for_selector("#workspace:not(.hidden) #products .item")
        self.page.click("#settingsBtn")
        self.page.click("summary:has-text('Account security')")
        for pid in ("newPassword", "confirmPassword", "registerPassword", "registerConfirmPassword"):
            self.page.check(f"#{pid}Show")
            self.assertEqual(self.page.get_attribute(f"#{pid}", "type"), "text")
        self.page.evaluate("document.getElementById('registerAdminForm').reset()")
        self.assertEqual(self.page.get_attribute("#registerPassword", "type"), "password")
        self.page.clock.run_for(10100)
        for pid in ("newPassword", "confirmPassword"):
            self.assertEqual(self.page.get_attribute(f"#{pid}", "type"), "password")
            self.assertFalse(self.page.is_checked(f"#{pid}Show"))

    def test_account_security_lists_admin_accounts(self):
        self.login()
        self.page.click("#settingsBtn")
        self.page.click("summary:has-text('Account security')")
        self.page.wait_for_selector("#adminUsers li b")
        self.assertIn("admin", self.page.text_content("#adminUsers"))
        self.assertIn("Main admin", self.page.text_content("#adminUsers"))
        self.page.fill("#registerUsername", "florist2")
        self.page.fill("#registerPassword", "florist pass 22")
        self.page.fill("#registerConfirmPassword", "florist pass 22")
        self.page.click("#registerAdminForm button[type=submit]")
        self.page.wait_for_function("document.querySelector('#adminUsers').textContent.includes('florist2')")
        names = self.page.eval_on_selector_all("#adminUsers li b", "els => els.map(e => e.textContent)")
        self.assertEqual(names[0], "admin")
        self.assertIn("florist2", names)

    def test_admin_shows_signed_in_user(self):
        self.login()
        self.assertTrue(self.page.is_visible("#whoami"))
        self.assertIn("Signed in as admin", self.page.text_content("#whoami"))
        self.page.click("#logoutBtn")
        self.assertFalse(self.page.is_visible("#whoami"))

    def test_photo_zoom_with_slider(self):
        self.page.goto(self.base + "/")
        self.page.wait_for_function("document.querySelectorAll('#products .product-art.loaded').length >= 3")
        art = self.page.locator("#products .product-art.loaded").first
        name = art.locator("xpath=ancestor::article").locator("h3").text_content()
        art.click()
        self.page.wait_for_selector("#lightbox.open")
        self.assertEqual(self.page.text_content("#lbTitle"), name)
        self.assertEqual(self.page.input_value("#zoomSlider"), "1")
        self.page.fill("#zoomSlider", "2.5")
        self.page.dispatch_event("#zoomSlider", "input")
        self.assertEqual(self.page.text_content("#zoomVal"), "250%")
        self.assertIn("scale(2.5)", self.page.get_attribute("#lbImg", "style"))
        self.page.click("[aria-label='Zoom in']")
        self.assertEqual(self.page.text_content("#zoomVal"), "275%")
        # Drag to pan when zoomed.
        before = self.page.get_attribute("#lbImg", "style")
        box = self.page.locator("#lbStage").bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.mouse.move(cx, cy); self.page.mouse.down(); self.page.mouse.move(cx - 80, cy - 40, steps=5); self.page.mouse.up()
        self.assertNotEqual(before, self.page.get_attribute("#lbImg", "style"))
        self.page.click("text=Reset")
        self.assertEqual(self.page.text_content("#zoomVal"), "100%")
        self.page.keyboard.press("Escape")
        self.assertFalse(self.page.is_visible("#lightbox"))

    def _mock_photon(self):
        import json as _json
        body = _json.dumps({"features": [
            {"properties": {"countrycode": "NZ", "housenumber": "28", "street": "Morton Avenue", "district": "Forrest Hill",
                            "city": "Devonport-Takapuna", "postcode": "0620"}},
            {"properties": {"countrycode": "NZ", "housenumber": "28", "street": "Morton Street", "district": "Remuera",
                            "city": "Auckland", "postcode": "1050"}},
            {"properties": {"countrycode": "AU", "housenumber": "28", "street": "Morton Road", "city": "Sydney"}}]})
        self.context.route("https://photon.komoot.io/**", lambda route: route.fulfill(
            status=200, content_type="application/json", body=body, headers={"Access-Control-Allow-Origin": "*"}))

    def _start_checkout(self):
        self.page.goto(self.base + "/")
        self.page.wait_for_selector("#products .product .add")
        self.page.locator("#products .add").first.click()
        self.page.click(".bag-btn")
        self.page.click("#fulfilSeg label:has-text('Delivery')")
        self.page.click("#nextBtn")

    def test_partial_street_with_house_number_suggests_full_address(self):
        import json as _json
        from urllib.parse import urlparse, parse_qs
        streets = _json.dumps({"features": [
            {"properties": {"countrycode": "NZ", "osm_key": "highway", "name": "Morton Avenue", "district": "Forrest Hill",
                            "city": "Devonport-Takapuna", "postcode": "0620"}},
            {"properties": {"countrycode": "NZ", "osm_key": "highway", "name": "Mortimer Pass", "district": "Newmarket",
                            "city": "Auckland", "postcode": "1023"}}]})
        seen = []
        def handler(route):
            qs = parse_qs(urlparse(route.request.url).query)
            seen.append((qs.get("q", [""])[0], qs.get("osm_tag", [""])[0]))
            body = streets if qs.get("osm_tag") == ["highway"] else '{"features": []}'
            route.fulfill(status=200, content_type="application/json", body=body,
                          headers={"Access-Control-Allow-Origin": "*"})
        self.context.route("https://photon.komoot.io/**", handler)
        self._start_checkout()
        self.page.type("#addr", "30 mort", delay=25)
        self.page.wait_for_selector("#addrList:not([hidden]) li[role=option]")
        options = self.page.eval_on_selector_all("#addrList li[role=option]", "els => els.map(e => e.firstChild.textContent)")
        self.assertEqual(options[0], "30 Morton Avenue")
        self.assertIn(("mort", "highway"), seen)
        self.assertIn("OpenStreetMap", self.page.text_content("#addrList"))
        self.page.locator("#addrList li[role=option]").first.dispatch_event("mousedown")
        self.assertEqual(self.page.input_value("#addr"), "30 Morton Avenue, Forrest Hill, Devonport-Takapuna, 0620")

    def test_real_case_30_mort_ranks_morton_avenue_first(self):
        """Fixture mirrors what Photon returned live for '30 mort' (house points with number 30
        on other streets filled every slot and pushed Morton Avenue out)."""
        import json as _json
        from urllib.parse import urlparse, parse_qs
        def feat(props, lon, lat):
            return {"properties": {"countrycode": "NZ", **props}, "geometry": {"type": "Point", "coordinates": [lon, lat]}}
        houses = [feat({"housenumber": "30", "street": st, "city": city, "state": state}, lon, lat) for st, city, state, lon, lat in (
            ("Mont Le Grand Road", "Mount Eden", "Auckland", 174.75, -36.88),
            ("Mortlake Heights", "Hamilton", "Waikato", 175.28, -37.78),
            ("Moreton Road", "Carterton", "Wellington", 175.53, -41.02),
            ("Moerangi Street", "Hamilton", "Waikato", 175.24, -37.80),
            ("Mortimer Terrace", "Wellington", "Wellington", 174.77, -41.30),
            ("Moeraki Road", "Waitaki", "Otago", 170.80, -45.36),
            ("Mortlake Street", "Christchurch", "Canterbury", 172.60, -43.53),
            ("Morris Road", "Rotorua", "Bay of Plenty", 176.25, -38.14))]
        streets = [feat({"osm_key": "highway", "name": "Morton Avenue", "district": "Sunnynook", "city": "Devonport-Takapuna",
                         "state": "Auckland", "postcode": "0632"}, 174.7489, -36.7580),
                   feat({"osm_key": "highway", "name": "Mortimer Pass", "district": "Newmarket", "city": "Auckland",
                         "state": "Auckland", "postcode": "1023"}, 174.78, -36.87)]
        def handler(route):
            qs = parse_qs(urlparse(route.request.url).query)
            feats = streets if qs.get("osm_tag") == ["highway"] else houses
            route.fulfill(status=200, content_type="application/json", body=_json.dumps({"features": feats}),
                          headers={"Access-Control-Allow-Origin": "*"})
        self.context.route("https://photon.komoot.io/**", handler)
        self._start_checkout()
        self.page.type("#addr", "30 mort", delay=25)
        self.page.wait_for_selector("#addrList:not([hidden]) li[role=option]")
        options = self.page.eval_on_selector_all("#addrList li[role=option]", "els => els.map(e => e.firstChild.textContent)")
        self.assertEqual(options[0], "30 Morton Avenue")
        for unrelated in ("30 Mont Le Grand Road", "30 Moreton Road", "30 Moerangi Street", "30 Moeraki Road", "30 Morris Road"):
            self.assertNotIn(unrelated, options)
        self.assertLessEqual(len(options), 6)

    def _set_maps_key(self, key):
        self.page.evaluate("""([p,k]) => fetch('/api/admin/settings/payments',{method:'PUT',headers:{'Content-Type':'application/json',
            Authorization:'Basic '+btoa('admin:'+p)},body:JSON.stringify({google_maps_key:k})}).then(r=>r.status)""", [PASSWORD, key])

    def test_google_places_used_when_key_is_set_and_falls_back(self):
        fake_maps = """(function(){window.google={maps:{importLibrary:async function(n){return {
            AutocompleteSessionToken:function(){},
            AutocompleteSuggestion:{fetchAutocompleteSuggestions:async function(req){window.__gReq=req;return {suggestions:[
              {placePrediction:{mainText:{text:'30 Morton Avenue'},secondaryText:{text:'Forrest Hill, Auckland, New Zealand'},
                text:{text:'30 Morton Avenue, Forrest Hill, Auckland, New Zealand',toString(){return this.text}}}}]}}}}}}};
            var u=new URL(document.currentScript.src);window[u.searchParams.get('callback')]();})();"""
        self.context.route("https://maps.googleapis.com/**", lambda route: route.fulfill(
            status=200, content_type="application/javascript", body=fake_maps))
        self.page.goto(self.base + "/")
        self._set_maps_key("AIzaSyTestKey_1234567890abcdefXYZ")
        try:
            self._start_checkout()
            self.page.type("#addr", "30 mort", delay=25)
            self.page.wait_for_selector("#addrList:not([hidden]) li[role=option]")
            self.assertIn("powered by Google", self.page.text_content("#addrList"))
            self.assertEqual(self.page.evaluate("window.__gReq.includedRegionCodes"), ["nz"])
            self.page.locator("#addrList li[role=option]").first.dispatch_event("mousedown")
            self.assertEqual(self.page.input_value("#addr"), "30 Morton Avenue, Forrest Hill, Auckland")
            # Broken key / Google unreachable: falls back to OpenStreetMap suggestions.
            self.context.unroute("https://maps.googleapis.com/**")
            self.context.route("https://maps.googleapis.com/**", lambda route: route.fulfill(status=403, body=""))
            self._mock_photon()
            self.page.reload()
            self.page.wait_for_selector("#products .product .add")
            self.page.click(".bag-btn")
            self.page.click("#fulfilSeg label:has-text('Delivery')")
            self.page.click("#nextBtn")
            self.page.type("#addr", "28 Morton", delay=25)
            self.page.wait_for_selector("#addrList:not([hidden]) li[role=option]", timeout=15000)
            self.assertIn("OpenStreetMap", self.page.text_content("#addrList"))
        finally:
            self._set_maps_key("")

    def test_pickup_needs_no_address_and_has_no_fee(self):
        self.page.goto(self.base + "/")
        self.page.wait_for_selector("#products .product")
        for i in range(12):
            self.page.locator("#products .product", has=self.page.locator("h3", has_text="The Little Floral Gift")).locator(".add").click()
        self.page.click(".bag-btn")
        # The bag itself shows the choice: "Pickup or Delivery", Pickup listed first and selected.
        self.assertTrue(self.page.is_visible("#fulfilSeg"))
        self.assertEqual(self.page.text_content("#fulfilBox .box-title"), "Pickup or Delivery")
        self.assertEqual(self.page.eval_on_selector_all("#fulfilSeg input", "els => els.map(e => e.value)"), ["pickup", "delivery"])
        self.assertTrue(self.page.is_checked("#fulfilSeg input[value=pickup]"))
        self.assertEqual(self.page.text_content("#deliveryFee"), "Free")
        self.assertIn("28 Morton Avenue, Forrest Hill, Auckland 0620", self.page.text_content("#fulfilSeg"))
        self.page.click("#fulfilSeg label:has-text('Delivery')")
        self.assertEqual(self.page.text_content("#deliveryLabel"), "Delivery (2 trips)")
        self.assertEqual(self.page.text_content("#deliveryFee"), "$100.00")
        self.assertIn("12 items = 2 trips × $50.00 = $100.00", self.page.text_content("#deliveryNote"))
        self.assertIn("up to 10 items", self.page.text_content("#deliveryNote"))
        self.page.click("#fulfilSeg label:has-text('Pickup')")
        self.page.click("#nextBtn")
        # Checkout is a full-screen page, not a narrow scrolling panel.
        self.assertGreaterEqual(self.page.locator("#drawer").bounding_box()["width"], 1270)
        self.assertIn("Pickup", self.page.text_content("#chosenFulfil"))
        self.assertTrue(self.page.is_hidden("#addr"))
        self.assertEqual(self.page.text_content("#deliveryFee"), "Free")
        self.assertEqual(self.page.text_content("#total"), "$708.00")
        self.page.fill("[name=customer_name]", "Pickup Person")
        self.page.fill("[name=email]", "p@example.com")
        self.page.fill("[name=phone]", "021 555 9999")
        self.page.click("#nextBtn")
        self.page.wait_for_selector("#viewDone:not([hidden])")
        oid = self.sql("SELECT MAX(id) FROM orders")[0][0]
        self.assertEqual(self.sql("SELECT fulfilment,delivery_cents,total_cents FROM orders WHERE id=?", (oid,))[0],
                         ("pickup", 0, 70800))
        self.assertIn("Pickup", self.page.text_content("#result"))

    def test_checkout_with_10_percent_deposit(self):
        self._mock_photon()
        self.page.goto(self.base + "/")
        self.page.evaluate("""p => fetch('/api/admin/settings/payments',{method:'PUT',headers:{'Content-Type':'application/json',
            Authorization:'Basic '+btoa('admin:'+p)},body:JSON.stringify({gst_percent:15,deposit_percent:10,bank_name:'ANZ',
            account_name:'Bloom Test',account_number:'12-3456-7890123-00'})}).then(r=>r.status)""", PASSWORD)
        self.page.reload()
        self.page.wait_for_selector("#products .product")
        self.page.locator("#products .product", has=self.page.locator("h3", has_text="Soft Romance")).locator(".add").click()
        self.assertEqual(self.page.text_content("#count"), "1")
        self.page.click(".bag-btn")
        self.page.wait_for_selector("#drawer.open .cart-line")
        self.page.click("#fulfilSeg label:has-text('Delivery')")
        self.page.click(".qty button[aria-label='Increase']")
        self.assertEqual(self.page.text_content("#subtotal"), "$258.00")
        self.assertEqual(self.page.text_content("#gstLabel"), "GST (15%)")
        self.assertEqual(self.page.text_content("#deliveryFee"), "$50.00")
        self.assertEqual(self.page.text_content("#gst"), "$46.20")  # 15% of goods + delivery
        self.assertEqual(self.page.text_content("#total"), "$354.20")
        self.page.click("#nextBtn")
        self.page.wait_for_selector("#payOptions input[value=deposit_transfer]")
        self.assertIn("10% deposit ($35.42)", self.page.text_content("#payOptions"))
        self.page.click("#nextBtn")  # empty form -> validation message, no order
        self.assertTrue(self.page.is_visible("#formError"))
        self.page.fill("[name=customer_name]", "Browser Buyer")
        self.page.fill("[name=email]", "buyer@example.com")
        self.page.fill("[name=phone]", "021 555 1234")
        # Address suggestions (Photon mocked): typing shows NZ suggestions, picking fills the field.
        self.page.type("#addr", "28 Morton", delay=20)
        self.page.wait_for_selector("#addrList:not([hidden]) li[role=option]")
        self.assertIn("Forrest Hill", self.page.text_content("#addrList"))
        self.assertNotIn("Sydney", self.page.text_content("#addrList"))
        self.page.keyboard.press("ArrowDown")
        self.page.keyboard.press("Enter")
        self.assertEqual(self.page.input_value("#addr"), "28 Morton Avenue, Forrest Hill, Devonport-Takapuna, 0620")
        self.assertTrue(self.page.is_hidden("#addrList"))
        self.page.click("#nextBtn")
        self.page.wait_for_selector("#viewDone:not([hidden]) .bank")
        done = self.page.text_content("#result")
        self.assertIn("GST (15%)", done)
        self.assertIn("$354.20", done)
        self.assertIn("$35.42", done)
        self.assertIn("$318.78", done)
        self.assertIn("12-3456-7890123-00", done)
        oid = self.sql("SELECT MAX(id) FROM orders")[0][0]
        self.assertIn(f"BG{oid}", done)
        self.assertEqual(self.sql("SELECT payment_method,deposit_cents,total_cents FROM orders WHERE id=?", (oid,))[0],
                         ("deposit_transfer", 3542, 35420))
        self.assertEqual(self.sql("SELECT delivery_address,fulfilment,delivery_cents FROM orders WHERE id=?", (oid,))[0],
                         ("28 Morton Avenue, Forrest Hill, Devonport-Takapuna, 0620", "delivery", 5000))
        self.assertEqual(self.page.text_content("#count"), "0")
        # Admin sees the order on the Orders page and can mark the deposit paid.
        self.login()
        self.page.click("#ordersBtn")
        card = self.page.locator(f'.order[data-order-id="{oid}"]')
        card.wait_for()
        self.assertIn("Browser Buyer", card.text_content())
        self.assertIn("ref BG", card.text_content())
        card.locator("select").nth(1).select_option("deposit_paid")
        self.page.wait_for_function("document.querySelector('#ordersStatus').textContent.includes('updated')")
        self.assertEqual(self.sql("SELECT payment_status FROM orders WHERE id=?", (oid,))[0][0], "deposit_paid")
        self.page.evaluate("""fetch('/api/admin/settings/payments',{method:'PUT',headers:{'Content-Type':'application/json',
            Authorization:authHeader},body:'{}'})""")

    def test_remember_me_keeps_admin_signed_in_in_new_tab(self):
        self.login(remember=True)
        self.assertIsNotNone(self.page.evaluate("localStorage.getItem('bg_admin_auth')"))
        other = self.context.new_page()
        other.goto(self.base + "/admin")
        other.wait_for_selector("#workspace:not(.hidden) #products .item")
        other.click("#settingsBtn")
        other.click("#homeBtn")
        other.wait_for_selector("#adminHome:not(.hidden)")
        other.click("#logoutBtn")
        self.assertIsNone(other.evaluate("localStorage.getItem('bg_admin_auth')"))
        other.close()

    def test_admin_html_is_not_cached(self):
        with urllib.request.urlopen(self.base + "/admin") as r:
            self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn("no-store", r.headers.get("Cache-Control", ""))

    # ---------- Drag & drop ----------
    def test_drag_and_drop_reorders_and_persists(self):
        self.login()
        start = self.dom_order()
        self.assertEqual(start, self.api_order())
        a, c = start[0], start[2]
        self.drag(a, c, "after")
        self.page.wait_for_function("document.querySelector('#reorderStatus').textContent.includes('saved')")
        expected = start[1:3] + [a] + start[3:]
        self.assertEqual(self.dom_order(), expected)
        self.assertEqual(self.api_order(), expected)
        # Drag upwards, drop before the first card.
        last = expected[-1]
        self.drag(last, expected[0], "before")
        self.page.wait_for_function(
            f"document.querySelector('#products .item').dataset.productId === '{last}' && !reorderInProgress")
        self.assertEqual(self.page.text_content("#reorderStatus"), "New display order saved.")
        expected = [last] + expected[:-1]
        self.assertEqual(self.api_order(), expected)
        self.page.reload()
        self.page.wait_for_selector("#workspace:not(.hidden) #products .item")
        self.assertEqual(self.dom_order(), expected)
        # Storefront uses the same order for visible products.
        visible = [p for p in expected if self.sql("SELECT active FROM products WHERE id=?", (p,))[0][0]]
        self.page.goto(self.base + "/")
        self.page.wait_for_selector("#products .product")
        names = self.page.eval_on_selector_all("#products .product h3", "els => els.map(e => e.textContent)")
        db_names = [self.sql("SELECT name FROM products WHERE id=?", (p,))[0][0] for p in visible]
        self.assertEqual(names, db_names)

    def test_drag_only_starts_from_handle_and_keyboard_works(self):
        self.login()
        start = self.dom_order()
        # Dragging from the product title does nothing.
        title = self.page.locator(f'.item[data-product-id="{start[0]}"] h3').bounding_box()
        target = self.page.locator(f'.item[data-product-id="{start[2]}"]').bounding_box()
        self.page.mouse.move(title["x"] + 5, title["y"] + 5)
        self.page.mouse.down()
        self.page.mouse.move(target["x"] + target["width"] * 0.8, target["y"] + 40, steps=10)
        self.page.mouse.up()
        self.page.wait_for_timeout(300)
        self.assertEqual(self.dom_order(), start)
        self.assertEqual(self.api_order(), start)
        # Keyboard: focus handle, ArrowDown moves one position later.
        self.page.focus(f'.item[data-product-id="{start[0]}"] .drag-handle')
        self.page.keyboard.press("ArrowDown")
        self.page.wait_for_function("document.querySelector('#reorderStatus').textContent.includes('saved')")
        expected = [start[1], start[0]] + start[2:]
        self.assertEqual(self.dom_order(), expected)
        self.assertEqual(self.api_order(), expected)
        # Focus stays on the moved handle so the user can keep pressing arrows.
        self.assertEqual(self.page.evaluate(
            "document.activeElement.closest('.item').dataset.productId"), start[0])
        # Every admin control is still on every card.
        for card in self.page.locator("#products .item").all():
            self.assertEqual(card.locator(".drag-handle").count(), 1)
            self.assertEqual(card.locator("button", has_text="Edit").count(), 1)
            self.assertEqual(card.locator("button", has_text="Hide").count()
                             + card.locator("button", has_text="Unhide").count(), 1)

    def test_touch_drag_on_phone_layout(self):
        self.context.close()
        self.context = self.browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        self.context.route("**/images.pexels.com/**", lambda route: route.fulfill(
            status=200, content_type="image/png", body=_png_bytes()))
        self.page = self.context.new_page()
        self.login()
        self.assertTrue(self.page.evaluate("document.querySelector('#products').classList.contains('one-col')"))
        start = self.dom_order()
        handle = self.page.locator(f'.item[data-product-id="{start[0]}"] .drag-handle')
        handle.scroll_into_view_if_needed()
        hb = handle.bounding_box()
        target = self.page.locator(f'.item[data-product-id="{start[1]}"]')
        cdp = self.context.new_cdp_session(self.page)
        x, y = hb["x"] + 20, hb["y"] + hb["height"] / 2

        def touch(kind, ty):
            cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [] if kind == "touchEnd" else [{"x": x, "y": ty}]})

        touch("touchStart", y)
        ty = y
        for _ in range(200):
            tb = target.bounding_box()
            goal = tb["y"] + tb["height"] * 0.8
            if abs(goal - ty) < 15:
                break
            ty = max(5, min(ty + max(-15, min(15, goal - ty)), 839))
            touch("touchMove", ty)
            self.page.wait_for_timeout(16)
        touch("touchMove", target.bounding_box()["y"] + target.bounding_box()["height"] * 0.8)
        touch("touchEnd", 0)
        self.page.wait_for_function("!reorderInProgress && document.querySelector('#reorderStatus').textContent.includes('saved')")
        expected = [start[1], start[0]] + start[2:]
        self.assertEqual(self.dom_order(), expected)
        self.assertEqual(self.api_order(), expected)

    def test_drag_failure_restores_previous_order(self):
        self.login()
        start = self.dom_order()
        self.page.route("**/api/admin/reorder-products", lambda route: route.fulfill(
            status=500, content_type="application/json", body='{"detail":"Simulated failure"}'))
        self.drag(start[0], start[1], "after")
        self.page.wait_for_function("document.querySelector('#reorderStatus').textContent.includes('Could not save order')")
        self.assertIn("Simulated failure", self.page.text_content("#reorderStatus"))
        self.assertEqual(self.dom_order(), start)
        self.assertEqual(self.api_order(), start)
        self.page.unroute("**/api/admin/reorder-products")
        # Not stuck in a "saving" state: next drag works.
        self.drag(start[0], start[1], "after")
        self.page.wait_for_function("document.querySelector('#reorderStatus').textContent.includes('saved')")
        self.assertEqual(self.api_order()[:2], [start[1], start[0]])

    # ---------- Photo frame deletion ----------
    def _upload_product(self, name):
        self.login()
        self.page.fill("#name", name)
        self.page.fill("#price", "88")
        self.page.set_input_files("#image", files=[{"name": "p.png", "mimeType": "image/png", "buffer": _png_bytes((10, 150, 60))}])
        self.page.click("#productForm button[type=submit]")
        self.page.wait_for_function("document.querySelector('#formStatus').textContent.includes('Photo updated')")
        pid, url = self.sql("SELECT id,image_url FROM products WHERE name=?", (name,))[0]
        self.assertTrue(url.startswith("/uploads/"))
        return pid, url

    def _assert_product_gone(self, pid, name):
        self.assertEqual(self.page.locator(f'.item[data-product-id="{pid}"]').count(), 0)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM products WHERE id=?", (pid,))[0][0], 0)
        self.page.goto(self.base + "/")
        self.page.wait_for_selector("#products .product")
        titles = self.page.eval_on_selector_all("#products .product h3", "els => els.map(e => e.textContent)")
        self.assertNotIn(name, titles)
        self.page.goto(self.base + "/admin")
        self.page.wait_for_selector("#workspace:not(.hidden) #products .item")
        self.assertEqual(self.page.locator(f'.item[data-product-id="{pid}"]').count(), 0)

    def test_delete_product_removes_photo_name_and_price_everywhere(self):
        pid, url = self._upload_product("Delete Me Fully")
        card = self.page.locator(f'.item[data-product-id="{pid}"]')
        self.assertEqual(card.locator("button", has_text="Delete photo").count(), 0)
        before = len(self.dom_order())
        card.locator("button", has_text="Delete product").click()
        self.page.wait_for_function(f"!document.querySelector('.item[data-product-id=\"{pid}\"]')")
        self.assertEqual(len(self.dom_order()), before - 1)
        self.assertIn("deleted", self.page.text_content("#reorderStatus"))
        self.assertFalse((self.upload_dir / Path(url).name).exists())
        self._assert_product_gone(pid, "Delete Me Fully")
        # Every remaining card still has its controls.
        for c in self.page.locator("#products .item").all():
            self.assertEqual(c.locator("button", has_text="Delete product").count(), 1)

    def test_cancel_delete_keeps_product(self):
        self.context.close()
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.page = self.context.new_page()
        self.page.on("dialog", lambda d: d.dismiss())
        self.login()
        pid = self.dom_order()[0]
        self.page.locator(f'.item[data-product-id="{pid}"] button', has_text="Delete product").click()
        self.page.wait_for_timeout(300)
        self.assertEqual(self.page.locator(f'.item[data-product-id="{pid}"]').count(), 1)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM products WHERE id=?", (pid,))[0][0], 1)

    def test_delete_starter_product_from_edit_form_survives_restart(self):
        self.login()
        pid, name = "red-rose-dozen", "One Dozen Red Roses"
        self.page.locator(f'.item[data-product-id="{pid}"] button', has_text="Edit").click()
        self.assertEqual(self.page.text_content("#deleteImage"), "Delete product")
        self.page.click("#deleteImage")
        self.page.wait_for_function("document.querySelector('#formStatus').textContent.includes('deleted')")
        self.assertEqual(self.page.text_content("#formTitle"), "Add a flower")
        type(self)._stop_server()
        type(self)._start_server()
        self._assert_product_gone(pid, name)

    def test_shared_upload_file_kept_while_still_referenced(self):
        pid, url = self._upload_product("Shared Photo A")
        self.sql("UPDATE products SET image_url=? WHERE id='tulip-time'", (url,))
        self.page.reload()
        self.page.wait_for_selector("#workspace:not(.hidden) #products .item")
        self.page.locator(f'.item[data-product-id="{pid}"] button', has_text="Delete product").click()
        self.page.wait_for_function(f"!document.querySelector('.item[data-product-id=\"{pid}\"]')")
        self.assertTrue((self.upload_dir / Path(url).name).exists(), "file still used by tulip-time")
        self.assertEqual(self.page.locator('.item[data-product-id="tulip-time"] .item-photo-frame').count(), 1)

    def test_broken_image_leaves_no_empty_frame(self):
        self.sql("UPDATE products SET image_url='/uploads/does-not-exist.webp' WHERE id='sunflower-joy'")
        self.sql("UPDATE products SET image_url='https://images.pexels.com/broken.jpg' WHERE id='floral-gift'")
        self.context.route("**/images.pexels.com/broken.jpg", lambda route: route.fulfill(status=404, body=""))
        self.login()
        for pid in ("sunflower-joy", "floral-gift"):
            self.page.wait_for_function(
                f"!document.querySelector('.item[data-product-id=\"{pid}\"] .item-photo-frame')")
        self.page.goto(self.base + "/")
        self.page.wait_for_selector("#products .product")
        for name in self.sql("SELECT name FROM products WHERE id IN ('sunflower-joy','floral-gift')"):
            prod = self.page.locator("#products .product", has=self.page.locator("h3", has_text=name[0]))
            prod.locator("h3").wait_for()
            self.page.wait_for_timeout(200)
            self.assertEqual(prod.locator(".product-art").count(), 0)
            self.assertEqual(prod.locator(".credit").count(), 0, "no photo credit for a photo that is not shown")


if __name__ == "__main__":
    unittest.main()
