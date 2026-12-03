import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("BLOOM_DB_PATH", "/opt/bloomandgarden/data/store.db"))
CURRENCY = "nzd"

PRODUCTS = [
    ("seasonal-bouquet", "Seasonal Garden Bouquet", "A thoughtfully gathered bouquet of seasonal blooms.", 8900, "Seasonal"),
    ("soft-romance", "Soft Romance", "Elegant roses and delicate seasonal textures.", 12900, "Bouquets"),
    ("garden-colours", "Garden Colours", "A joyful mix inspired by the Auckland garden.", 9900, "Seasonal"),
    ("potted-hydrangea", "Potted Hydrangea", "A beautiful living plant for home or patio.", 4500, "Plants"),
    ("native-flora", "New Zealand Native Florals", "A natural arrangement celebrating Aotearoa.", 11500, "Bouquets"),
    ("floral-gift", "The Little Floral Gift", "A petite arrangement for a thoughtful moment.", 5900, "Gifts"),
]

app = FastAPI(title="Bloom & Garden API", version="0.1.0")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with closing(db()) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT,
            delivery_address TEXT NOT NULL,
            message TEXT,
            items_json TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'"
        ).fetchone() else 0
        conn.execute("""CREATE TABLE IF NOT EXISTS products (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
            price_cents INTEGER NOT NULL, category TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
        )""")
        for p in PRODUCTS:
            conn.execute("INSERT OR IGNORE INTO products(id,name,description,price_cents,category) VALUES(?,?,?,?,?)", p)
        conn.commit()

@app.on_event("startup")
def startup():
    init_db()

@app.get("/")
def home():
    return FileResponse(BASE / "static" / "index.html")

@app.get("/healthz")
def health():
    return {"status": "ok", "service": "bloomandgarden"}

@app.get("/api/products")
def products():
    with closing(db()) as conn:
        rows = conn.execute("SELECT id,name,description,price_cents,category FROM products WHERE active=1 ORDER BY category,name").fetchall()
        return [dict(r) for r in rows]

class OrderItem(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=20)

class OrderRequest(BaseModel):
    customer_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=254)
    phone: Optional[str] = Field(default=None, max_length=40)
    delivery_address: str = Field(min_length=8, max_length=500)
    message: Optional[str] = Field(default=None, max_length=500)
    items: list[OrderItem] = Field(min_length=1, max_length=30)

@app.post("/api/orders")
def create_order(order: OrderRequest):
    import json
    with closing(db()) as conn:
        ids = [item.product_id for item in order.items]
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT id,name,price_cents FROM products WHERE active=1 AND id IN ({placeholders})", ids
        ).fetchall()
        catalog = {r["id"]: dict(r) for r in rows}
        if len(catalog) != len(set(ids)):
            raise HTTPException(400, "One or more products are unavailable.")
        line_items, total = [], 0
        for item in order.items:
            product = catalog[item.product_id]
            line_total = product["price_cents"] * item.quantity
            total += line_total
            line_items.append({"product_id": item.product_id, "name": product["name"],
                               "quantity": item.quantity, "unit_price_cents": product["price_cents"],
                               "line_total_cents": line_total})
        cur = conn.execute("""INSERT INTO orders
            (customer_name,email,phone,delivery_address,message,items_json,total_cents)
            VALUES(?,?,?,?,?,?,?)""",
            (order.customer_name, order.email, order.phone, order.delivery_address,
             order.message, json.dumps(line_items), total))
        conn.commit()
        return {"order_id": cur.lastrowid, "status": "pending",
                "total_cents": total, "currency": CURRENCY,
                "message": "Order received. We will contact you to confirm delivery and payment."}

@app.post("/api/checkout")
def checkout_disabled():
    # Stripe is intentionally not activated until the owner supplies server-side keys.
    if not os.getenv("STRIPE_SECRET_KEY"):
        raise HTTPException(503, "Online card checkout is not configured yet. Please submit an order request.")
    raise HTTPException(501, "Stripe checkout integration is the next implementation step.")
