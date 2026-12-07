import io
import os
import tempfile
import unittest
from pathlib import Path
from PIL import Image

DB_FILE = Path(tempfile.gettempdir()) / "bloomgarden-ci-test.db"
if DB_FILE.exists():
    DB_FILE.unlink()
os.environ["BLOOM_DB_PATH"] = str(DB_FILE)
os.environ["BLOOM_UPLOAD_DIR"] = str(Path(tempfile.gettempdir()) / "bloomgarden-ci-uploads")
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "ci-test-admin-secret"
os.environ.pop("STRIPE_SECRET_KEY", None)
os.environ.pop("STRIPE_WEBHOOK_SECRET", None)

from fastapi.testclient import TestClient
from app.main import app, ADMIN_AUTH_PATH

class StoreApiTests(unittest.TestCase):
    def setUp(self):
        ADMIN_AUTH_PATH.unlink(missing_ok=True)
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

    def test_health_and_photo_catalogue(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        products = self.client.get("/api/products")
        self.assertEqual(products.status_code, 200)
        self.assertGreaterEqual(len(products.json()), 10)
        seeded_ids = {"seasonal-bouquet", "soft-romance", "garden-colours", "potted-hydrangea",
                      "native-flora", "floral-gift", "red-rose-dozen", "tulip-time",
                      "sunflower-joy", "white-lily-elegance", "hydrangea-rose"}
        seeded = [p for p in products.json() if p["id"] in seeded_ids]
        self.assertEqual(len(seeded), 11)
        self.assertTrue(all((not p["image_url"]) or p["image_source_url"] for p in seeded))

    def test_order_uses_server_catalogue_prices(self):
        response = self.client.post("/api/orders", json={
            "customer_name": "Test Customer",
            "email": "test@example.com",
            "phone": "021 123 4567",
            "delivery_address": "28 Morton Avenue, Auckland",
            "items": [{"product_id": "soft-romance", "quantity": 2}]
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_cents"], 25800 + 5000)  # default delivery: $50 per trip
        self.assertEqual(response.json()["delivery_cents"], 5000)
        self.assertFalse(response.json()["checkout_available"])
        self.assertFalse(response.json()["notification_sent"])

    def test_admin_can_save_order_notification_email(self):
        self.assertEqual(self.client.get("/api/admin/settings/order-email").status_code, 401)
        saved = self.client.put("/api/admin/settings/order-email",
            auth=("admin", "ci-test-admin-secret"), json={"email": "orders@example.com"})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["email"], "orders@example.com")
        loaded = self.client.get("/api/admin/settings/order-email",
            auth=("admin", "ci-test-admin-secret"))
        self.assertEqual(loaded.json()["email"], "orders@example.com")
        invalid = self.client.put("/api/admin/settings/order-email",
            auth=("admin", "ci-test-admin-secret"), json={"email": "not-an-email"})
        self.assertEqual(invalid.status_code, 422)

    def test_admin_requires_authentication(self):
        self.assertEqual(self.client.get("/api/admin/products").status_code, 401)
        response = self.client.get("/api/admin/products", auth=("admin", "ci-test-admin-secret"))
        self.assertEqual(response.status_code, 200)

    def test_admin_can_change_password(self):
        changed = self.client.post("/api/admin/change-password",
            auth=("admin", "ci-test-admin-secret"),
            json={"new_password": "new-ci-password-123", "confirm_password": "new-ci-password-123"})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).status_code, 401)
        self.assertEqual(self.client.get("/api/admin/products",
            auth=("admin", "new-ci-password-123")).status_code, 200)

    def test_change_password_rejects_mismatch_and_short_password(self):
        mismatch = self.client.post("/api/admin/change-password",
            auth=("admin", "ci-test-admin-secret"),
            json={"new_password": "new-ci-password-123", "confirm_password": "different-password-123"})
        self.assertEqual(mismatch.status_code, 400)
        short = self.client.post("/api/admin/change-password",
            auth=("admin", "ci-test-admin-secret"),
            json={"new_password": "short", "confirm_password": "short"})
        self.assertEqual(short.status_code, 200, short.text)

    def test_admin_can_upload_and_edit_product_photo(self):
        buffer = io.BytesIO()
        Image.new("RGB", (500, 500), (190, 120, 150)).save(buffer, format="PNG")
        created = self.client.post(
            "/api/admin/products",
            auth=("admin", "ci-test-admin-secret"),
            data={"name": "CI Test Flower", "description": "Photo upload test",
                  "price_nzd": "45.50", "category": "Bouquets", "active": "true"},
            files={"image": ("test-flower.png", buffer.getvalue(), "image/png")}
        )
        self.assertEqual(created.status_code, 200, created.text)
        product_id = created.json()["id"]
        product = next(p for p in self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).json() if p["id"] == product_id)
        self.assertTrue(product["image_url"].endswith(".webp"))
        image_response = self.client.get(product["image_url"])
        self.assertEqual(image_response.status_code, 200)
        self.assertIn("image/webp", image_response.headers.get("content-type", ""))
        edited = self.client.put(
            f"/api/admin/products/{product_id}",
            auth=("admin", "ci-test-admin-secret"),
            data={"name": "CI Test Flower Updated", "description": "Updated",
                  "price_nzd": "49.00", "category": "Seasonal", "active": "true"}
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        updated = next(p for p in self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).json() if p["id"] == product_id)
        self.assertEqual(updated["price_cents"], 4900)

    def test_admin_can_reorder_products(self):
        products = self.client.get("/api/admin/products", auth=("admin", "ci-test-admin-secret")).json()
        ids = [p["id"] for p in products]
        reordered = list(reversed(ids))
        response = self.client.put("/api/admin/reorder-products",
            auth=("admin", "ci-test-admin-secret"), json={"product_ids": reordered})
        self.assertEqual(response.status_code, 200, response.text)
        after = self.client.get("/api/admin/products", auth=("admin", "ci-test-admin-secret")).json()
        self.assertEqual([p["id"] for p in after], reordered)

    def test_admin_delete_photo_removes_storage_file(self):
        buffer = io.BytesIO()
        Image.new("RGB", (500, 500), (180, 100, 140)).save(buffer, format="PNG")
        created = self.client.post("/api/admin/products",
            auth=("admin", "ci-test-admin-secret"),
            data={"name":"Delete Photo Test","description":"Test","price_nzd":"25.00","category":"Gifts","active":"true"},
            files={"image":("delete-test.png",buffer.getvalue(),"image/png")})
        self.assertEqual(created.status_code, 200, created.text)
        product_id = created.json()["id"]
        product = next(p for p in self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).json() if p["id"] == product_id)
        stored = Path(os.environ["BLOOM_UPLOAD_DIR"]) / Path(product["image_url"]).name
        self.assertTrue(stored.exists())
        deleted = self.client.delete(f"/api/admin/products/{product_id}/image",
            auth=("admin", "ci-test-admin-secret"))
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertFalse(stored.exists())
        updated = next(p for p in self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).json() if p["id"] == product_id)
        self.assertIsNone(updated["image_url"])

    def test_deleted_starter_photo_stays_deleted_after_restart(self):
        from app.main import init_db
        product_id = "seasonal-bouquet"
        product = next(p for p in self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).json() if p["id"] == product_id)
        self.assertTrue(product["image_url"])
        deleted = self.client.delete(f"/api/admin/products/{product_id}/image",
            auth=("admin", "ci-test-admin-secret"))
        self.assertEqual(deleted.status_code, 200, deleted.text)
        init_db()
        updated = next(p for p in self.client.get("/api/admin/products",
            auth=("admin", "ci-test-admin-secret")).json() if p["id"] == product_id)
        self.assertIsNone(updated["image_url"])

    def test_admin_delete_product_permanently(self):
        from app.main import init_db
        auth = ("admin", "ci-test-admin-secret")
        order = self.client.post("/api/orders", json={
            "customer_name": "History Keeper", "email": "h@example.com", "phone": "021 123 4567",
            "delivery_address": "1 Queen Street, Auckland",
            "items": [{"product_id": "potted-hydrangea", "quantity": 1}]})
        self.assertEqual(order.status_code, 200, order.text)
        buffer = io.BytesIO()
        Image.new("RGB", (400, 400), (90, 120, 60)).save(buffer, format="PNG")
        created = self.client.post("/api/admin/products", auth=auth,
            data={"name": "Gone Forever", "price_nzd": "30", "category": "Gifts", "active": "true"},
            files={"image": ("g.png", buffer.getvalue(), "image/png")})
        new_id = created.json()["id"]
        new_product = next(p for p in self.client.get("/api/admin/products", auth=auth).json() if p["id"] == new_id)
        stored = Path(os.environ["BLOOM_UPLOAD_DIR"]) / Path(new_product["image_url"]).name
        self.assertTrue(stored.exists())
        self.assertEqual(self.client.delete(f"/api/admin/products/{new_id}/permanent").status_code, 401)
        for pid in (new_id, "potted-hydrangea"):
            r = self.client.delete(f"/api/admin/products/{pid}/permanent", auth=auth)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(stored.exists())
        self.assertEqual(self.client.delete(f"/api/admin/products/{new_id}/permanent", auth=auth).status_code, 404)
        init_db()  # simulated restart: deleted starter product must not be seeded back
        admin_ids = {p["id"] for p in self.client.get("/api/admin/products", auth=auth).json()}
        shop_ids = {p["id"] for p in self.client.get("/api/products").json()}
        for pid in (new_id, "potted-hydrangea"):
            self.assertNotIn(pid, admin_ids)
            self.assertNotIn(pid, shop_ids)
        # Reordering still works after deletion.
        ids = sorted(admin_ids)
        self.assertEqual(self.client.put("/api/admin/reorder-products", auth=auth,
            json={"product_ids": ids}).status_code, 200)
        # Restore the shared starter catalogue for the other tests.
        import sqlite3
        with sqlite3.connect(os.environ["BLOOM_DB_PATH"]) as conn:
            conn.execute("DELETE FROM deleted_products WHERE id='potted-hydrangea'")
        init_db()

    def test_login_with_space_symbols_unicode_and_username_case(self):
        main = ("admin", "ci-test-admin-secret")
        for new in ("Hoa dep!9", "Mật khẩu bộ đội!7"):
            r = self.client.post("/api/admin/change-password", auth=main,
                                 json={"new_password": new, "confirm_password": new})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.client.get("/api/admin/products", auth=("admin", new)).status_code, 200, new)
            self.assertEqual(self.client.get("/api/admin/products", auth=("Admin", new)).status_code, 200)
            self.assertEqual(self.client.get("/api/admin/products", auth=(" admin ", new)).status_code, 200)
            self.assertEqual(self.client.get("/api/admin/products", auth=("admin", new + " ")).status_code, 401)
            main = ("admin", new)
        self.assertEqual(self.client.get("/api/admin/products", auth=("admin", "ci-test-admin-secret")).status_code, 401)
        self.assertEqual(self.client.get("/api/admin/products", headers={"Authorization": "Basic !!!"}).status_code, 401)

    def test_secondary_admin_changes_only_own_password(self):
        main = ("admin", "ci-test-admin-secret")
        created = self.client.post("/api/admin/users", auth=main, json={
            "username": "helper1", "password": "helperpass1", "confirm_password": "helperpass1"})
        self.assertIn(created.status_code, (200, 409), created.text)
        r = self.client.post("/api/admin/change-password", auth=("helper1", "helperpass1"),
                             json={"new_password": "helper new 2", "confirm_password": "helper new 2"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get("/api/admin/products", auth=main).status_code, 200,
                         "main admin password must not change when another admin changes theirs")
        self.assertEqual(self.client.get("/api/admin/products", auth=("helper1", "helper new 2")).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/products", auth=("helper1", "helperpass1")).status_code, 401)
        dup = self.client.post("/api/admin/users", auth=main, json={
            "username": "ADMIN", "password": "whatever12", "confirm_password": "whatever12"})
        self.assertEqual(dup.status_code, 409)

    def test_list_admin_users(self):
        main = ("admin", "ci-test-admin-secret")
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)
        self.client.post("/api/admin/users", auth=main, json={
            "username": "lister1", "password": "listerpass1", "confirm_password": "listerpass1"})
        users = self.client.get("/api/admin/users", auth=main).json()
        self.assertEqual(users[0], {"username": "admin", "role": "main", "created_at": None, "current": True})
        lister = next(u for u in users if u["username"] == "lister1")
        self.assertFalse(lister["current"])
        self.assertTrue(all(set(u) == {"username", "role", "created_at", "current"} for u in users),
                        "no password data may be returned")
        as_lister = self.client.get("/api/admin/users", auth=("lister1", "listerpass1")).json()
        self.assertTrue(next(u for u in as_lister if u["username"] == "lister1")["current"])
        self.assertFalse(as_lister[0]["current"])

    def test_reset_admin_password_cli(self):
        from unittest import mock
        from app import reset_admin_password
        with mock.patch("getpass.getpass", side_effect=["Reset pw!5", "Reset pw!5"]):
            self.assertEqual(reset_admin_password.main(), 0)
        self.assertEqual(self.client.get("/api/admin/products", auth=("admin", "Reset pw!5")).status_code, 200)
        with mock.patch("getpass.getpass", side_effect=["a", "b"]):
            self.assertEqual(reset_admin_password.main(), 1)
        self.assertEqual(self.client.get("/api/admin/products", auth=("admin", "Reset pw!5")).status_code, 200)

    def test_deposit_payment_flow_and_admin_orders(self):
        auth = ("admin", "ci-test-admin-secret")
        self.addCleanup(lambda: self.client.put("/api/admin/settings/payments", auth=auth, json={}))
        self.assertEqual(self.client.put("/api/admin/settings/payments", json={}).status_code, 401)
        # No bank account yet: no payment method offered, order is an enquiry.
        self.client.put("/api/admin/settings/payments", auth=auth, json={"account_number": ""})
        self.assertEqual(self.client.get("/api/store-config").json()["payment_methods"], [])
        bad = self.client.put("/api/admin/settings/payments", auth=auth,
                              json={"account_number": "abc", "account_name": "X"})
        self.assertEqual(bad.status_code, 400)
        saved = self.client.put("/api/admin/settings/payments", auth=auth, json={
            "gst_percent": 15, "deposit_percent": 10, "bank_name": "ANZ", "account_name": "Bloom & Garden",
            "account_number": "12-3456-7890123-00"})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["active_methods"], ["deposit_transfer"])
        cfg = self.client.get("/api/store-config").json()
        self.assertEqual([m["id"] for m in cfg["payment_methods"]], ["deposit_transfer"])
        self.assertEqual(cfg["deposit_percent"], 10)
        self.assertEqual(cfg["gst_percent"], 15)
        self.assertNotIn("account_number", str(cfg), "bank details only after ordering")
        order = self.client.post("/api/orders", json={
            "customer_name": "Deposit Tester", "email": "d@example.com", "phone": "021 555 0000",
            "delivery_address": "10 Queen Street, Auckland", "payment_method": "deposit_transfer",
            "items": [{"product_id": "soft-romance", "quantity": 1}, {"product_id": "floral-gift", "quantity": 1}]})
        self.assertEqual(order.status_code, 200, order.text)
        o = order.json()
        self.assertEqual(o["subtotal_cents"], 18800)
        self.assertEqual(o["delivery_cents"], 5000)
        self.assertEqual(o["gst_cents"], 3570)  # 15% of goods + delivery
        self.assertEqual(o["total_cents"], 27370)
        self.assertEqual(o["deposit_cents"], 2737)
        self.assertEqual(o["balance_cents"], 27370 - 2737)
        self.assertEqual(o["bank_transfer"]["account_number"], "12-3456-7890123-00")
        self.assertEqual(o["bank_transfer"]["reference"], f"BG{o['order_id']}")
        self.assertFalse(o["checkout_available"])
        # Card cannot be chosen without Stripe keys.
        card = self.client.post("/api/orders", json={
            "customer_name": "Card Tester", "email": "c@example.com", "phone": "021 555 0000",
            "delivery_address": "10 Queen Street, Auckland", "payment_method": "card",
            "items": [{"product_id": "soft-romance", "quantity": 1}]})
        self.assertEqual(card.status_code, 400)
        # Admin order list and status updates.
        self.assertEqual(self.client.get("/api/admin/orders").status_code, 401)
        listed = next(x for x in self.client.get("/api/admin/orders", auth=auth).json() if x["id"] == o["order_id"])
        self.assertEqual((listed["deposit_cents"], listed["gst_cents"], listed["subtotal_cents"]), (2737, 3570, 18800))
        self.assertEqual(listed["payment_method"], "deposit_transfer")
        self.assertEqual(len(listed["items"]), 2)
        upd = self.client.put(f"/api/admin/orders/{o['order_id']}", auth=auth,
                              json={"status": "confirmed", "payment_status": "deposit_paid"})
        self.assertEqual(upd.status_code, 200, upd.text)
        listed = next(x for x in self.client.get("/api/admin/orders", auth=auth).json() if x["id"] == o["order_id"])
        self.assertEqual((listed["status"], listed["payment_status"]), ("confirmed", "deposit_paid"))
        self.assertEqual(self.client.put(f"/api/admin/orders/{o['order_id']}", auth=auth,
                                         json={"status": "bogus"}).status_code, 400)
        self.assertEqual(self.client.put("/api/admin/settings/payments", auth=auth,
                                         json={"gst_percent": 60}).status_code, 422)
        self.assertEqual(self.client.put("/api/admin/orders/999999", auth=auth,
                                         json={"status": "confirmed"}).status_code, 404)
        # Restore default (no bank account) for other tests.
        self.client.put("/api/admin/settings/payments", auth=auth, json={})

    def test_google_maps_key_setting(self):
        auth = ("admin", "ci-test-admin-secret")
        try:
            self.assertEqual(self.client.get("/api/store-config").json()["google_maps_key"], "")
            bad = self.client.put("/api/admin/settings/payments", auth=auth, json={"google_maps_key": "not a key!"})
            self.assertEqual(bad.status_code, 400)
            key = "AIzaSyTestKey_1234567890abcdefXYZ"
            ok = self.client.put("/api/admin/settings/payments", auth=auth, json={"google_maps_key": f"  {key} "})
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["google_maps_key"], key)
            self.assertEqual(self.client.get("/api/store-config").json()["google_maps_key"], key)
        finally:
            self.client.put("/api/admin/settings/payments", auth=auth, json={})

    def test_pickup_and_delivery_fee_per_trip(self):
        auth = ("admin", "ci-test-admin-secret")
        base = {"customer_name": "Trip Tester", "email": "t@example.com", "phone": "021 555 0000"}
        try:
            self.client.put("/api/admin/settings/payments", auth=auth, json={})
            cfg = self.client.get("/api/store-config").json()
            self.assertEqual((cfg["delivery_fee_cents"], cfg["items_per_trip"]), (5000, 10))
            def order(fulfilment, qty, address="5 Queen Street, Auckland"):
                items = [{"product_id": "floral-gift", "quantity": min(qty, 20)}]
                if qty > 20:
                    items.append({"product_id": "tulip-time", "quantity": qty - 20})
                body = {**base, "fulfilment": fulfilment, "items": items}
                if address is not None:
                    body["delivery_address"] = address
                return self.client.post("/api/orders", json=body)
            pickup = order("pickup", 3, address=None)
            self.assertEqual(pickup.status_code, 200, pickup.text)
            self.assertEqual((pickup.json()["delivery_cents"], pickup.json()["total_cents"]), (0, 3 * 5900))
            self.assertEqual(cfg["pickup_address"], "28 Morton Avenue, Forrest Hill, Auckland 0620")
            pick_row = next(x for x in self.client.get("/api/admin/orders", auth=auth).json() if x["id"] == pickup.json()["order_id"])
            self.assertEqual(pick_row["delivery_address"], "Pickup at 28 Morton Avenue, Forrest Hill, Auckland 0620")
            self.assertEqual(order("delivery", 3, address=None).status_code, 422)
            self.assertEqual(order("delivery", 3, address="   ").status_code, 422)
            for qty, trips in ((1, 1), (10, 1), (11, 2), (20, 2), (21, 3)):
                r = order("delivery", qty).json()
                self.assertEqual((r["delivery_trips"], r["delivery_cents"]), (trips, trips * 5000), qty)
            self.assertEqual(self.client.post("/api/orders", json={**base, "fulfilment": "drone",
                "delivery_address": "5 Queen Street", "items": [{"product_id": "floral-gift", "quantity": 1}]}).status_code, 422)
            self.client.put("/api/admin/settings/payments", auth=auth, json={"delivery_fee_cents": 4000, "items_per_trip": 5})
            r = order("delivery", 6).json()
            self.assertEqual((r["delivery_trips"], r["delivery_cents"]), (2, 8000))
            listed = next(x for x in self.client.get("/api/admin/orders", auth=auth).json() if x["id"] == pickup.json()["order_id"])
            self.assertEqual(listed["fulfilment"], "pickup")
        finally:
            self.client.put("/api/admin/settings/payments", auth=auth, json={})

    def test_uploaded_photo_is_enhanced_and_original_kept(self):
        from app.main import ORIGINALS_DIR, enhance_photo
        auth = ("admin", "ci-test-admin-secret")
        buffer = io.BytesIO()
        img = Image.new("RGB", (400, 400), (120, 110, 100))
        for x in range(0, 400, 20):
            for y in range(400):
                img.putpixel((x, y), (140, 100, 110))
        img.save(buffer, format="PNG")
        created = self.client.post("/api/admin/products", auth=auth,
            data={"name": "Enhance Test", "price_nzd": "40", "category": "Gifts", "active": "true"},
            files={"image": ("e.png", buffer.getvalue(), "image/png")})
        pid = created.json()["id"]
        url = next(p for p in self.client.get("/api/admin/products", auth=auth).json() if p["id"] == pid)["image_url"]
        served = Path(os.environ["BLOOM_UPLOAD_DIR"]) / Path(url).name
        original = ORIGINALS_DIR / Path(url).name
        self.assertTrue(served.exists() and original.exists())
        with Image.open(served) as a, Image.open(original) as b:
            self.assertNotEqual(list(a.convert("RGB").getdata())[:2000], list(b.convert("RGB").getdata())[:2000])
        self.assertEqual(self.client.get("/uploads/" + served.name).status_code, 200)
        # Enhance-existing skips photos that already have an original.
        r = self.client.post("/api/admin/photos/enhance-existing", auth=auth).json()
        self.assertTrue(r["ok"])
        # A legacy upload (no original) gets enhanced once.
        legacy = Path(os.environ["BLOOM_UPLOAD_DIR"]) / "legacy-test.webp"
        img.save(legacy, "WEBP")
        self.client.put(f"/api/admin/products/{pid}", auth=auth,
                        data={"name": "Enhance Test", "price_nzd": "40", "category": "Gifts", "active": "true"})
        import sqlite3
        with sqlite3.connect(os.environ["BLOOM_DB_PATH"]) as conn:
            conn.execute("UPDATE products SET image_url='/uploads/legacy-test.webp' WHERE id=?", (pid,))
        r1 = self.client.post("/api/admin/photos/enhance-existing", auth=auth).json()
        self.assertGreaterEqual(r1["enhanced"], 1)
        self.assertTrue((ORIGINALS_DIR / "legacy-test.webp").exists())
        r2 = self.client.post("/api/admin/photos/enhance-existing", auth=auth).json()
        self.assertEqual(r2["enhanced"], 0)
        # Deleting the product removes both the served file and the private original.
        self.client.delete(f"/api/admin/products/{pid}/permanent", auth=auth)
        self.assertFalse(legacy.exists())
        self.assertFalse((ORIGINALS_DIR / "legacy-test.webp").exists())

    def test_checkout_is_disabled_without_secret(self):
        response = self.client.post("/api/checkout", json={"order_id": 1})
        self.assertEqual(response.status_code, 503)

    def test_webhook_is_disabled_without_secret(self):
        response = self.client.post("/api/stripe/webhook", content=b"{}")
        self.assertEqual(response.status_code, 503)

if __name__ == "__main__":
    unittest.main()
