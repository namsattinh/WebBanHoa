import os
import tempfile
import unittest
from pathlib import Path

DB_FILE = Path(tempfile.gettempdir()) / "bloomgarden-ci-test.db"
if DB_FILE.exists():
    DB_FILE.unlink()
os.environ["BLOOM_DB_PATH"] = str(DB_FILE)
os.environ.pop("STRIPE_SECRET_KEY", None)
os.environ.pop("STRIPE_WEBHOOK_SECRET", None)

from fastapi.testclient import TestClient
from app.main import app

class StoreApiTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

    def test_health_and_seeded_catalogue(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        products = self.client.get("/api/products")
        self.assertEqual(products.status_code, 200)
        self.assertEqual(len(products.json()), 6)

    def test_order_uses_server_catalogue_prices(self):
        response = self.client.post("/api/orders", json={
            "customer_name": "Test Customer",
            "email": "test@example.com",
            "delivery_address": "28 Morton Avenue, Auckland",
            "items": [{"product_id": "soft-romance", "quantity": 2}]
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_cents"], 25800)
        self.assertFalse(response.json()["checkout_available"])

    def test_checkout_is_disabled_without_secret(self):
        response = self.client.post("/api/checkout", json={"order_id": 1})
        self.assertEqual(response.status_code, 503)

    def test_webhook_is_disabled_without_secret(self):
        response = self.client.post("/api/stripe/webhook", content=b"{}")
        self.assertEqual(response.status_code, 503)

if __name__ == "__main__":
    unittest.main()
