import io
import os
import re
import json
import uuid
import hmac
import hashlib
import secrets
import sqlite3
import logging
import smtplib
import ssl
from email.message import EmailMessage
from decimal import Decimal, InvalidOperation
from contextlib import closing
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request, Depends, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBasicCredentials
import base64
import binascii
from PIL import Image, ImageEnhance, ImageFilter, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("BLOOM_DB_PATH", "/opt/bloomandgarden/data/store.db"))
ADMIN_AUTH_PATH = DB_PATH.parent / "admin_auth.json"
UPLOAD_DIR = Path(os.getenv("BLOOM_UPLOAD_DIR", "/opt/bloomandgarden/uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
# Unedited copies of uploaded photos (private, not web-served) so enhancement never destroys originals.
ORIGINALS_DIR = DB_PATH.parent / "photo-originals"
CURRENCY = "nzd"
logger = logging.getLogger("bloomandgarden.orders")


def send_order_notification(order_id: int, customer_name: str, email: str, phone: str, address: str, message: Optional[str], items: list, total_cents: int, payment_method: str = "enquiry", delivery_cents: int = 0, fulfilment: str = "delivery") -> bool:
    """Send the store an order email when SMTP settings are configured."""
    recipient = get_store_setting("order_notification_email") or os.getenv("ORDER_NOTIFICATION_EMAIL", "")
    required = ("SMTP_HOST", "SMTP_FROM_EMAIL")
    if not recipient or not all(os.getenv(key) for key in required):
        logger.warning("Order #%s saved, but email notification is not configured.", order_id)
        return False
    mail = EmailMessage()
    mail["Subject"] = f"New Bloom & Garden order enquiry #{order_id}"
    mail["From"] = os.environ["SMTP_FROM_EMAIL"]
    mail["To"] = recipient
    mail["Reply-To"] = email
    lines = [f"New order enquiry #{order_id}", "", f"Customer: {customer_name}", f"Email: {email}", f"Phone: {phone}", f"Delivery address: {address}", f"Customer message: {message or '—'}", "", "Order items:"]
    for item in items:
        lines.append(f"- {item['name']} x {item['quantity']} — NZ${item['line_total_cents'] / 100:.2f}")
    lines.append(f"Fulfilment: {'Pickup from the shop' if fulfilment == 'pickup' else 'Delivery'}")
    if delivery_cents:
        lines.append(f"Delivery fee: NZ${delivery_cents / 100:.2f}")
    gst = gst_for(sum(i["line_total_cents"] for i in items) + delivery_cents)
    if gst:
        lines.append(f"GST ({payment_settings()['gst_percent']:g}%): NZ${gst / 100:.2f}")
    lines.extend(["", f"Payment: {PAYMENT_LABELS.get(payment_method, payment_method)}"])
    if payment_method == "deposit_transfer":
        dep = deposit_for(total_cents)
        lines.append(f"Deposit due by bank transfer (reference BG{order_id}): NZ${dep / 100:.2f}; balance on delivery: NZ${(total_cents - dep) / 100:.2f}")
    lines.extend(["", f"Order total: NZ${total_cents / 100:.2f}", "", "This is an order enquiry. Please contact the customer to confirm availability, delivery and payment."])
    mail.set_content("\n".join(lines))
    host = os.environ["SMTP_HOST"]
    port = int(os.getenv("SMTP_PORT", "587"))
    username, password = os.getenv("SMTP_USERNAME"), os.getenv("SMTP_PASSWORD")
    context = ssl.create_default_context()
    try:
        if os.getenv("SMTP_USE_SSL", "false").lower() in ("1", "true", "yes"):
            with smtplib.SMTP_SSL(host, port, timeout=20, context=context) as server:
                if username:
                    server.login(username, password or "")
                server.send_message(mail)
        else:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                if username:
                    server.login(username, password or "")
                server.send_message(mail)
        return True
    except Exception:
        logger.exception("Failed to email notification for order #%s", order_id)
        return False

def pexels(photo_id):
    return f"https://images.pexels.com/photos/{photo_id}/pexels-photo-{photo_id}.jpeg?auto=compress&cs=tinysrgb&w=1000"

PRODUCTS = [
    ("seasonal-bouquet", "Seasonal Garden Bouquet", "A fresh, joyful mix of seasonal blooms in a garden-inspired palette.", 8900, "Seasonal", pexels(28882160), "Studio Naae", "https://www.pexels.com/photo/elegant-pink-and-white-flower-bouquet-on-white-background-28882160/"),
    ("soft-romance", "Soft Romance", "Blush roses and delicate textures, gathered for a graceful romantic gesture.", 12900, "Bouquets", pexels(36507068), "Irene Ästhetik", "https://www.pexels.com/photo/delicate-pink-roses-on-white-background-36507068/"),
    ("garden-colours", "Garden Colours", "A bright, abundant bouquet of mixed flowers for a little everyday happiness.", 9900, "Seasonal", pexels(37020762), "Anastasiia Vy", "https://www.pexels.com/photo/vibrant-floral-bouquet-with-sunflower-and-roses-37020762/"),
    ("potted-hydrangea", "Potted Hydrangea", "A generous white hydrangea plant in a pot, ready to brighten a home or patio.", 6500, "Plants", pexels(40479129), "Catherine Dempsey", "https://www.pexels.com/photo/vibrant-hydrangea-in-rustic-terracotta-pot-40479129/"),
    ("native-flora", "Protea & Wildflower Bouquet", "Sculptural protea and seasonal wildflowers with natural, textural foliage.", 11500, "Bouquets", pexels(37520876), "Celia Ferreira", "https://www.pexels.com/photo/vibrant-bouquet-featuring-protea-and-wildflowers-37520876/"),
    ("floral-gift", "The Little Floral Gift", "A petite pastel bouquet for a thoughtful thank-you or just-because moment.", 5900, "Gifts", pexels(15868193), "Hai Phan", "https://www.pexels.com/photo/close-up-of-a-bouquet-15868193/"),
    ("red-rose-dozen", "One Dozen Red Roses", "Twelve classic red roses, beautifully presented for a timeless romantic gift.", 16000, "Roses", pexels(6414329), "Ella Wei", "https://www.pexels.com/photo/a-bouquet-of-red-roses-6414329/"),
    ("tulip-time", "Premium Market Tulips", "A colourful bunch of fresh tulips, full of spring energy and natural movement.", 9000, "Seasonal", pexels(20242459), "Anh Nguyen", "https://www.pexels.com/photo/tulips-bouquet-in-vase-20242459/"),
    ("sunflower-joy", "Sunflower Joy", "Golden sunflowers with a warm, cheerful presence for brightening any room.", 7900, "Seasonal", pexels(14338854), "Fatma DELİASLAN", "https://www.pexels.com/photo/a-sunflower-bouquet-14338854/"),
    ("white-lily-elegance", "White Lily Elegance", "Elegant white lilies and fresh greenery in a refined, light arrangement.", 9500, "Bouquets", pexels(27898541), "juliane Monari", "https://www.pexels.com/photo/a-bouquet-of-white-flowers-and-greenery-27898541/"),
    ("hydrangea-rose", "Hydrangea & Rose", "Lush hydrangeas and roses in a romantic arrangement with garden greenery.", 11900, "Bouquets", pexels(6912850), "Teona Swift", "https://www.pexels.com/photo/bouquet-of-blooming-hydrangea-and-rose-6912850/"),
]

app = FastAPI(title="Bloom & Garden API", version="0.2.0")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
def security(request: Request) -> Optional[HTTPBasicCredentials]:
    """HTTP Basic credentials decoded as UTF-8.

    FastAPI's HTTPBasic decodes the header as ASCII only, so any password containing a
    non-ASCII character (for example Vietnamese letters such as "ộ") was always rejected.
    """
    header = request.headers.get("Authorization", "")
    scheme, _, param = header.partition(" ")
    if scheme.lower() != "basic" or not param:
        return None
    try:
        raw = base64.b64decode(param.strip(), validate=True)
    except (binascii.Error, ValueError):
        return None
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        decoded = raw.decode("latin-1")
    username, sep, password = decoded.partition(":")
    if not sep:
        return None
    return HTTPBasicCredentials(username=username.strip(), password=password)

def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with closing(db()) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS admin_users (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            salt TEXT NOT NULL, password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS store_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT,
            delivery_address TEXT NOT NULL, message TEXT, items_json TEXT NOT NULL,
            total_cents INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            payment_status TEXT NOT NULL DEFAULT 'unpaid',
            stripe_session_id TEXT, stripe_payment_intent_id TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS products (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
            price_cents INTEGER NOT NULL, category TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            image_url TEXT, image_credit TEXT, image_source_url TEXT
        )""")
        product_columns = {r["name"] for r in conn.execute("PRAGMA table_info(products)")}
        if "sort_order" not in product_columns:
            conn.execute("ALTER TABLE products ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
        for col, definition in (("image_url", "TEXT"), ("image_credit", "TEXT"), ("image_source_url", "TEXT")):
            if col not in product_columns:
                conn.execute(f"ALTER TABLE products ADD COLUMN {col} {definition}")
        order_columns = {r["name"] for r in conn.execute("PRAGMA table_info(orders)")}
        for col, definition in (("payment_status", "TEXT NOT NULL DEFAULT 'unpaid'"),
                                ("stripe_session_id", "TEXT"), ("stripe_payment_intent_id", "TEXT"),
                                ("payment_method", "TEXT NOT NULL DEFAULT 'enquiry'"),
                                ("deposit_cents", "INTEGER NOT NULL DEFAULT 0"),
                                ("subtotal_cents", "INTEGER"), ("gst_cents", "INTEGER NOT NULL DEFAULT 0"),
                                ("gst_percent", "REAL NOT NULL DEFAULT 0"),
                                ("fulfilment", "TEXT NOT NULL DEFAULT 'delivery'"),
                                ("delivery_cents", "INTEGER NOT NULL DEFAULT 0"),
                                ("delivery_trips", "INTEGER NOT NULL DEFAULT 0")):
            if col not in order_columns:
                conn.execute(f"ALTER TABLE orders ADD COLUMN {col} {definition}")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_stripe_session ON orders(stripe_session_id) WHERE stripe_session_id IS NOT NULL")
        conn.execute("""CREATE TABLE IF NOT EXISTS deleted_products (
            id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        deleted_ids = {r[0] for r in conn.execute("SELECT id FROM deleted_products")}
        for p in PRODUCTS:
            # A starter product the admin deleted must never be seeded back on restart.
            if p[0] in deleted_ids:
                continue
            conn.execute("""INSERT OR IGNORE INTO products
                (id,name,description,price_cents,category,image_url,image_credit,image_source_url)
                VALUES(?,?,?,?,?,?,?,?)""", p)
            # Seed starter products only on first insert. Never repopulate a deliberately
            # removed photo during startup; NULL image_url is an intentional admin choice.
        conn.commit()

@app.on_event("startup")
def startup():
    init_db()

# HTML pages must never be served from a stale browser/proxy cache, otherwise a browser can
# keep running an outdated admin.html (old drag-and-drop / photo-frame code) after a deploy.
NO_CACHE_HEADERS = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}

@app.get("/")
def home():
    return FileResponse(BASE / "static" / "index.html", headers=NO_CACHE_HEADERS)

@app.get("/admin")
def admin_home():
    return FileResponse(BASE / "static" / "admin.html", headers=NO_CACHE_HEADERS)

@app.get("/healthz")
def health():
    return {"status": "ok", "service": "bloomandgarden"}

@app.get("/api/products")
def products():
    with closing(db()) as conn:
        rows = conn.execute("""SELECT id,name,description,price_cents,category,image_url,image_credit,image_source_url
            FROM products WHERE active=1 ORDER BY sort_order,category,name""").fetchall()
        return [dict(r) for r in rows]

def _admin_password_matches(candidate: str) -> bool:
    if ADMIN_AUTH_PATH.exists():
        try:
            stored = json.loads(ADMIN_AUTH_PATH.read_text(encoding="utf-8"))
            salt = bytes.fromhex(stored["salt"])
            expected = bytes.fromhex(stored["password_hash"])
            actual = hashlib.pbkdf2_hmac("sha256", candidate.encode("utf-8"), salt, 310000)
            return hmac.compare_digest(actual, expected)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            raise HTTPException(503, "Admin authentication storage is unavailable.")
    expected_password = os.getenv("ADMIN_PASSWORD", "")
    return bool(expected_password) and hmac.compare_digest(candidate, expected_password)

def require_admin(credentials: HTTPBasicCredentials = Depends(security)):
    if not credentials:
        raise HTTPException(401, "Admin sign-in required.", headers={"WWW-Authenticate": "Basic"})
    username, password = credentials.username, credentials.password
    expected_user = os.getenv("ADMIN_USERNAME", "admin").strip()
    if hmac.compare_digest(username.casefold().encode("utf-8"), expected_user.casefold().encode("utf-8")) and _admin_password_matches(password):
        return expected_user
    with closing(db()) as conn:
        row = conn.execute("SELECT username,salt,password_hash FROM admin_users WHERE username=? COLLATE NOCASE", (username,)).fetchone()
    if row:
        row_username = row["username"]
        salt = bytes.fromhex(row["salt"])
        expected = bytes.fromhex(row["password_hash"])
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
        if hmac.compare_digest(actual, expected):
            return "db:" + row_username
    raise HTTPException(401, "Admin sign-in required.", headers={"WWW-Authenticate": "Basic"})

def get_store_setting(key: str) -> Optional[str]:
    with closing(db()) as conn:
        row = conn.execute("SELECT value FROM store_settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

class OrderNotificationSettings(BaseModel):
    email: str = Field(min_length=5, max_length=254)

@app.get("/api/admin/settings/order-email")
def get_order_email_setting(_: str = Depends(require_admin)):
    return {"email": get_store_setting("order_notification_email") or os.getenv("ORDER_NOTIFICATION_EMAIL", "")}

@app.put("/api/admin/settings/order-email")
def save_order_email_setting(payload: OrderNotificationSettings, _: str = Depends(require_admin)):
    email = payload.email.strip()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(422, "Enter a valid order notification email address.")
    with closing(db()) as conn:
        conn.execute("INSERT INTO store_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     ("order_notification_email", email))
        conn.commit()
    return {"ok": True, "email": email}

class CreateAdminRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=10, max_length=128)
    confirm_password: str = Field(min_length=10, max_length=128)

@app.get("/api/admin/users")
def list_admin_users(identity: str = Depends(require_admin)):
    """List admin accounts (usernames only; never password data)."""
    main_user = os.getenv("ADMIN_USERNAME", "admin").strip()
    current = identity[3:] if identity.startswith("db:") else main_user
    users = [{"username": main_user, "role": "main", "created_at": None,
              "current": not identity.startswith("db:")}]
    with closing(db()) as conn:
        for row in conn.execute("SELECT username,created_at FROM admin_users ORDER BY created_at,username COLLATE NOCASE"):
            users.append({"username": row["username"], "role": "admin", "created_at": row["created_at"],
                          "current": identity.startswith("db:") and row["username"].casefold() == current.casefold()})
    return users

@app.post("/api/admin/users")
def create_admin_user(payload: CreateAdminRequest, _: str = Depends(require_admin)):
    username = payload.username.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,31}", username):
        raise HTTPException(400, "Username must be 3–32 characters and use only letters, numbers, dot, underscore or hyphen.")
    if username.casefold() == os.getenv("ADMIN_USERNAME", "admin").strip().casefold():
        raise HTTPException(409, "That admin username already exists.")
    if payload.password != payload.confirm_password:
        raise HTTPException(400, "The passwords do not match.")
    if not re.search(r"[A-Za-z]", payload.password) or not re.search(r"[0-9]", payload.password):
        raise HTTPException(400, "Password must contain at least one letter and one number.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", payload.password.encode("utf-8"), salt, 310000)
    try:
        with closing(db()) as conn:
            conn.execute("INSERT INTO admin_users(username,salt,password_hash) VALUES(?,?,?)",
                         (username, salt.hex(), digest.hex()))
            conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(409, "That admin username already exists.")
    return {"ok": True, "username": username}

class ChangePasswordRequest(BaseModel):
    new_password: str = Field(min_length=1, max_length=128)
    confirm_password: str = Field(min_length=1, max_length=128)

def write_main_admin_password(new_password: str):
    """Store the main admin password hash in data/admin_auth.json (takes precedence over ADMIN_PASSWORD)."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", new_password.encode("utf-8"), salt, 310000)
    record = {"algorithm": "pbkdf2_sha256", "iterations": 310000,
              "salt": salt.hex(), "password_hash": digest.hex()}
    ADMIN_AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = ADMIN_AUTH_PATH.with_suffix(".tmp")
    try:
        fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, ADMIN_AUTH_PATH)
    except OSError:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(500, "Unable to save the new admin password.")

@app.post("/api/admin/change-password")
def change_admin_password(payload: ChangePasswordRequest, identity: str = Depends(require_admin)):
    if payload.new_password != payload.confirm_password:
        raise HTTPException(400, "New passwords do not match.")
    if identity.startswith("db:"):
        # A secondary admin changes only its own password (previously this overwrote the
        # main "admin" password instead, locking the main admin out).
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", payload.new_password.encode("utf-8"), salt, 310000)
        with closing(db()) as conn:
            conn.execute("UPDATE admin_users SET salt=?,password_hash=? WHERE username=? COLLATE NOCASE",
                         (salt.hex(), digest.hex(), identity[3:]))
            conn.commit()
    else:
        write_main_admin_password(payload.new_password)
    return {"ok": True, "message": "Admin password changed."}

def enhance_photo(image: Image.Image) -> Image.Image:
    """Gentle 'photographer' finish: balanced levels, a touch more colour and crisp detail."""
    image = ImageOps.autocontrast(image, cutoff=0.5, preserve_tone=True)
    image = ImageEnhance.Color(image).enhance(1.08)
    image = ImageEnhance.Contrast(image).enhance(1.04)
    return image.filter(ImageFilter.UnsharpMask(radius=1.6, percent=60, threshold=3))

def _save_original(image: Image.Image, name: str):
    ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
    image.save(ORIGINALS_DIR / name, "WEBP", quality=95, method=4)

def save_product_image(upload: UploadFile):
    raw = upload.file.read(8 * 1024 * 1024 + 1)
    if not raw or len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "Image must be smaller than 8 MB.")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in ("JPEG", "PNG", "WEBP"):
                raise HTTPException(415, "Please upload a JPG, PNG or WebP image.")
            if probe.width < 200 or probe.height < 200 or probe.width > 10000 or probe.height > 10000 or probe.width * probe.height > 12_000_000:
                raise HTTPException(400, "Image must be at least 200px and no larger than 12 megapixels.")
            probe.verify()
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1800, 1800))
            name = uuid.uuid4().hex + ".webp"
            _save_original(image, name)
            enhance_photo(image).save(UPLOAD_DIR / name, "WEBP", quality=86, method=6)
        return "/uploads/" + name
    except (UnidentifiedImageError, OSError):
        raise HTTPException(400, "The uploaded image could not be read.")

def set_product_position(conn, product_id: str, position: Optional[int] = None):
    rows = conn.execute("SELECT id FROM products ORDER BY sort_order,category,name").fetchall()
    ids = [row["id"] for row in rows if row["id"] != product_id]
    if position is None:
        ids.append(product_id)
    else:
        if position < 1 or position > 500:
            raise HTTPException(400, "Display position must be between 1 and 500.")
        ids.insert(min(position - 1, len(ids)), product_id)
    conn.executemany("UPDATE products SET sort_order=? WHERE id=?",
                     [(index, item_id) for index, item_id in enumerate(ids)])

def price_to_cents(value: str):
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise HTTPException(400, "Enter a valid NZD price.")
    if not amount.is_finite() or amount <= 0 or amount > 5000:
        raise HTTPException(400, "Price must be between NZ$0.01 and NZ$5,000.")
    return int((amount * 100).quantize(Decimal("1")))

@app.get("/api/admin/products")
def admin_products(_: str = Depends(require_admin)):
    with closing(db()) as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM products ORDER BY sort_order,category,name"
        ).fetchall()]

@app.post("/api/admin/products")
def admin_create_product(
    name: str = Form(...), description: str = Form(""),
    price_nzd: str = Form(...), category: str = Form("Bouquets"),
    active: bool = Form(True), image: Optional[UploadFile] = File(None),
    position: Optional[int] = Form(None, ge=1, le=500),
    _: str = Depends(require_admin)
):
    name = name.strip()
    if len(name) < 2 or len(name) > 120:
        raise HTTPException(400, "Product name must be 2–120 characters.")
    image_url = save_product_image(image) if image and image.filename else None
    product_id = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:45] or uuid.uuid4().hex[:12]
    product_id = product_id + "-" + uuid.uuid4().hex[:6]
    with closing(db()) as conn:
        conn.execute("""INSERT INTO products
            (id,name,description,price_cents,category,active,image_url,image_credit,image_source_url)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (product_id, name, description.strip()[:1000], price_to_cents(price_nzd),
             category.strip()[:60] or "Bouquets", int(active), image_url,
             "Uploaded by Bloom & Garden" if image_url else None, None))
        set_product_position(conn, product_id, position)
        conn.commit()
    return {"id": product_id, "ok": True}

@app.put("/api/admin/products/{product_id}")
def admin_update_product(
    product_id: str, name: str = Form(...), description: str = Form(""),
    price_nzd: str = Form(...), category: str = Form("Bouquets"),
    active: bool = Form(True), image: Optional[UploadFile] = File(None),
    position: Optional[int] = Form(None, ge=1, le=500),
    _: str = Depends(require_admin)
):
    with closing(db()) as conn:
        old = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not old:
            raise HTTPException(404, "Product not found.")
        image_url = old["image_url"]
        previous_image_url = image_url
        credit, source = old["image_credit"], old["image_source_url"]
        if image and image.filename:
            image_url = save_product_image(image)
            credit, source = "Uploaded by Bloom & Garden", None
        conn.execute("""UPDATE products SET name=?,description=?,price_cents=?,category=?,
            active=?,image_url=?,image_credit=?,image_source_url=? WHERE id=?""",
            (name.strip()[:120], description.strip()[:1000], price_to_cents(price_nzd),
             category.strip()[:60] or "Bouquets", int(active), image_url, credit, source, product_id))
        if position is not None:
            set_product_position(conn, product_id, position)
        conn.commit()
        if image and image.filename and previous_image_url and previous_image_url.startswith("/uploads/"):
            old_path = (UPLOAD_DIR / Path(previous_image_url).name).resolve()
            if old_path.parent == UPLOAD_DIR.resolve() and old_path.is_file():
                if not conn.execute("SELECT 1 FROM products WHERE image_url=? LIMIT 1", (previous_image_url,)).fetchone():
                    old_path.unlink(missing_ok=True)
                    (ORIGINALS_DIR / old_path.name).unlink(missing_ok=True)
    return {"id": product_id, "ok": True}

@app.post("/api/admin/products/{product_id}/restore")
def admin_restore_product(product_id: str, _: str = Depends(require_admin)):
    """Make a previously hidden product visible in the public shop again."""
    with closing(db()) as conn:
        cur = conn.execute("UPDATE products SET active=1 WHERE id=?", (product_id,))
        conn.commit()
        if not cur.rowcount:
            raise HTTPException(404, "Product not found.")
    return {"ok": True, "active": True}

@app.delete("/api/admin/products/{product_id}")
def admin_deactivate_product(product_id: str, _: str = Depends(require_admin)):
    with closing(db()) as conn:
        cur = conn.execute("UPDATE products SET active=0 WHERE id=?", (product_id,))
        conn.commit()
        if not cur.rowcount:
            raise HTTPException(404, "Product not found.")
    return {"ok": True}

def _delete_upload_if_unreferenced(conn, image_url: Optional[str]):
    """Delete an uploaded file only when no product references it any more."""
    if not image_url or not image_url.startswith("/uploads/"):
        return
    image_path = (UPLOAD_DIR / Path(image_url).name).resolve()
    if image_path.parent != UPLOAD_DIR.resolve() or not image_path.is_file():
        return
    if conn.execute("SELECT 1 FROM products WHERE image_url=? LIMIT 1", (image_url,)).fetchone():
        return
    try:
        image_path.unlink()
        (ORIGINALS_DIR / image_path.name).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not delete unused upload %s", image_path)

@app.delete("/api/admin/products/{product_id}/permanent")
def admin_delete_product_permanently(product_id: str, _: str = Depends(require_admin)):
    """Permanently delete a product together with its photo. Existing orders keep their own
    copy of the product name and price, so order history is not affected."""
    with closing(db()) as conn:
        product = conn.execute("SELECT image_url FROM products WHERE id=?", (product_id,)).fetchone()
        if not product:
            raise HTTPException(404, "Product not found.")
        conn.execute("DELETE FROM products WHERE id=?", (product_id,))
        conn.execute("INSERT OR IGNORE INTO deleted_products (id) VALUES (?)", (product_id,))
        conn.commit()
        _delete_upload_if_unreferenced(conn, product["image_url"])
    return {"ok": True, "deleted": True}

class ReorderProductsRequest(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=500)

@app.put("/api/admin/reorder-products")
def admin_reorder_products(payload: ReorderProductsRequest, _: str = Depends(require_admin)):
    if len(payload.product_ids) != len(set(payload.product_ids)):
        raise HTTPException(400, "Duplicate product IDs are not allowed.")
    with closing(db()) as conn:
        existing = {r[0] for r in conn.execute("SELECT id FROM products")}
        if set(payload.product_ids) != existing:
            raise HTTPException(400, "The product list changed. Refresh and try again.")
        conn.executemany("UPDATE products SET sort_order=? WHERE id=?",
                         [(position, product_id) for position, product_id in enumerate(payload.product_ids)])
        conn.commit()
    return {"ok": True}

@app.delete("/api/admin/products/{product_id}/image")
def admin_delete_product_image(product_id: str, _: str = Depends(require_admin)):
    with closing(db()) as conn:
        product = conn.execute("SELECT image_url FROM products WHERE id=?", (product_id,)).fetchone()
        if not product:
            raise HTTPException(404, "Product not found.")
        image_url = product["image_url"]
        if not image_url:
            return {"ok": True, "deleted": False}
        conn.execute("UPDATE products SET image_url=NULL,image_credit=NULL,image_source_url=NULL WHERE id=?", (product_id,))
        conn.commit()
        if image_url.startswith("/uploads/"):
            filename = Path(image_url).name
            image_path = (UPLOAD_DIR / filename).resolve()
            if image_path.parent == UPLOAD_DIR.resolve() and image_path.is_file():
                referenced = conn.execute("SELECT 1 FROM products WHERE image_url=? LIMIT 1", (image_url,)).fetchone()
                if not referenced:
                    try:
                        image_path.unlink()
                        (ORIGINALS_DIR / image_path.name).unlink(missing_ok=True)
                    except OSError:
                        raise HTTPException(500, "Photo reference cleared, but stored file could not be deleted.")
    return {"ok": True, "deleted": True}

class OrderItem(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=20)

class OrderRequest(BaseModel):
    customer_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=254)
    phone: str = Field(min_length=7, max_length=40)
    fulfilment: str = Field(default="delivery", pattern="^(delivery|pickup)$")
    delivery_address: Optional[str] = Field(default=None, max_length=500)
    message: Optional[str] = Field(default=None, max_length=500)
    items: list[OrderItem] = Field(min_length=1, max_length=30)
    payment_method: Optional[str] = Field(default=None, max_length=30)

# ---------- Payment options ----------
# Store policy: a deposit (default 10%) is paid by bank transfer when ordering; the balance is
# paid on delivery/pickup by cash or bank transfer. Stripe card payment stays available in code
# but is off unless the owner enables it and configures keys.
PAYMENT_LABELS = {"deposit_transfer": "Bank transfer deposit, balance on delivery",
                  "card": "Credit / debit card (Stripe)", "enquiry": "To be arranged"}

def set_store_setting(key: str, value: str):
    with closing(db()) as conn:
        conn.execute("INSERT INTO store_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, value))
        conn.commit()

DEFAULT_PICKUP_ADDRESS = "28 Morton Avenue, Forrest Hill, Auckland 0620"

def _int_setting(value, default: int, lo: int, hi: int) -> int:
    try:
        return min(hi, max(lo, int(value)))
    except (TypeError, ValueError):
        return default

def delivery_fee_for(quantity: int) -> tuple[int, int]:
    """Delivery fee: a flat fee per trip, each trip carrying up to `items_per_trip` items."""
    cfg = payment_settings()
    trips = -(-quantity // cfg["items_per_trip"]) if quantity > 0 else 0
    return trips * cfg["delivery_fee_cents"], trips

def payment_settings() -> dict:
    raw = get_store_setting("payment_settings")
    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        data = {}
    try:
        pct = int(data.get("deposit_percent", 10))
    except (TypeError, ValueError):
        pct = 10
    try:
        gst = round(float(data.get("gst_percent", 0)), 2)
    except (TypeError, ValueError):
        gst = 0.0
    return {
        "gst_percent": min(50.0, max(0.0, gst)),
        "deposit_percent": min(100, max(1, pct)),
        "delivery_fee_cents": _int_setting(data.get("delivery_fee_cents"), 5000, 0, 100000),
        "items_per_trip": _int_setting(data.get("items_per_trip"), 10, 1, 500),
        "card_enabled": bool(data.get("card_enabled", False)),
        "bank_name": str(data.get("bank_name", "")),
        "account_name": str(data.get("account_name", "")),
        "account_number": str(data.get("account_number", "")),
        "instructions": str(data.get("instructions", "")),
        "google_maps_key": str(data.get("google_maps_key", "")),
        "pickup_address": str(data.get("pickup_address") or DEFAULT_PICKUP_ADDRESS),
    }

def enabled_payment_methods() -> list[str]:
    cfg = payment_settings()
    methods = []
    if cfg["account_number"].strip():
        methods.append("deposit_transfer")
    if cfg["card_enabled"] and os.getenv("STRIPE_SECRET_KEY"):
        methods.append("card")
    return methods

def gst_for(subtotal_cents: int) -> int:
    """GST added on top of the catalogue prices, rounded to the nearest cent."""
    rate = Decimal(str(payment_settings()["gst_percent"]))
    return int((Decimal(subtotal_cents) * rate / 100).quantize(Decimal("1"), rounding="ROUND_HALF_UP"))

def deposit_for(total_cents: int) -> int:
    pct = payment_settings()["deposit_percent"]
    return (total_cents * pct + 99) // 100  # round up to the cent

def bank_details(order_id: Optional[int] = None) -> dict:
    cfg = payment_settings()
    details = {"bank_name": cfg["bank_name"], "account_name": cfg["account_name"],
               "account_number": cfg["account_number"], "instructions": cfg["instructions"],
               "deposit_percent": cfg["deposit_percent"]}
    if order_id:
        details["reference"] = f"BG{order_id}"
    return details

@app.get("/api/store-config")
def store_config():
    methods = enabled_payment_methods()
    cfg = payment_settings()
    return {"currency": CURRENCY, "deposit_percent": cfg["deposit_percent"], "gst_percent": cfg["gst_percent"],
            "delivery_fee_cents": cfg["delivery_fee_cents"], "items_per_trip": cfg["items_per_trip"],
            # Browser key for Google Places address suggestions (public by design; restrict it
            # to this website in Google Cloud). Empty = free OpenStreetMap suggestions.
            "google_maps_key": cfg["google_maps_key"],
            "pickup_address": cfg["pickup_address"],
            "payment_methods": [{"id": m, "label": PAYMENT_LABELS[m]} for m in methods]}

class PaymentSettingsRequest(BaseModel):
    gst_percent: float = Field(default=0, ge=0, le=50)
    delivery_fee_cents: int = Field(default=5000, ge=0, le=100000)
    items_per_trip: int = Field(default=10, ge=1, le=500)
    deposit_percent: int = Field(default=10, ge=1, le=100)
    card_enabled: bool = False
    bank_name: str = Field(default="", max_length=80)
    account_name: str = Field(default="", max_length=120)
    account_number: str = Field(default="", max_length=40)
    instructions: str = Field(default="", max_length=500)
    google_maps_key: str = Field(default="", max_length=100)
    pickup_address: str = Field(default="", max_length=200)

@app.get("/api/admin/settings/payments")
def get_payment_settings(_: str = Depends(require_admin)):
    return {**payment_settings(), "stripe_configured": bool(os.getenv("STRIPE_SECRET_KEY")),
            "active_methods": enabled_payment_methods()}

@app.put("/api/admin/settings/payments")
def save_payment_settings(payload: PaymentSettingsRequest, _: str = Depends(require_admin)):
    data = payload.model_dump()
    data["gst_percent"] = round(data["gst_percent"], 2)
    for key in ("bank_name", "account_name", "account_number", "instructions", "google_maps_key", "pickup_address"):
        data[key] = data[key].strip()
    if data["google_maps_key"] and not re.fullmatch(r"[A-Za-z0-9_\-]{20,100}", data["google_maps_key"]):
        raise HTTPException(400, "That does not look like a Google Maps API key (it usually starts with AIza).")
    if data["account_number"] and not re.fullmatch(r"[0-9][0-9 \-]{6,38}[0-9]", data["account_number"]):
        raise HTTPException(400, "Enter the bank account number using digits, spaces or hyphens (e.g. 12-3456-7890123-00).")
    if data["account_number"] and not data["account_name"]:
        raise HTTPException(400, "Enter the account name customers should see.")
    set_store_setting("payment_settings", json.dumps(data))
    return get_payment_settings(_)

# ---------- Orders (admin) ----------
ORDER_STATUSES = ("pending", "confirmed", "delivered", "cancelled")
PAYMENT_STATUSES = ("unpaid", "deposit_paid", "paid", "refunded")

@app.get("/api/admin/orders")
def admin_orders(_: str = Depends(require_admin)):
    with closing(db()) as conn:
        rows = conn.execute("""SELECT id,customer_name,email,phone,delivery_address,message,items_json,
            total_cents,deposit_cents,subtotal_cents,gst_cents,gst_percent,fulfilment,delivery_cents,delivery_trips,status,payment_status,payment_method,created_at FROM orders ORDER BY id DESC LIMIT 200""").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["items"] = json.loads(item.pop("items_json") or "[]")
        result.append(item)
    return result

class OrderUpdateRequest(BaseModel):
    status: Optional[str] = None
    payment_status: Optional[str] = None

@app.put("/api/admin/orders/{order_id}")
def admin_update_order(order_id: int, payload: OrderUpdateRequest, _: str = Depends(require_admin)):
    if payload.status is not None and payload.status not in ORDER_STATUSES:
        raise HTTPException(400, "Unknown order status.")
    if payload.payment_status is not None and payload.payment_status not in PAYMENT_STATUSES:
        raise HTTPException(400, "Unknown payment status.")
    with closing(db()) as conn:
        if not conn.execute("SELECT 1 FROM orders WHERE id=?", (order_id,)).fetchone():
            raise HTTPException(404, "Order not found.")
        if payload.status is not None:
            conn.execute("UPDATE orders SET status=? WHERE id=?", (payload.status, order_id))
        if payload.payment_status is not None:
            conn.execute("UPDATE orders SET payment_status=? WHERE id=?", (payload.payment_status, order_id))
        conn.commit()
    return {"ok": True}

# ---------- Photo enhancement for existing uploads ----------
@app.post("/api/admin/photos/enhance-existing")
def enhance_existing_photos(_: str = Depends(require_admin)):
    """Apply the photo finish to uploaded photos that were uploaded before enhancement existed.
    The current file is first kept as the private original, so this runs once per photo."""
    enhanced = skipped = 0
    with closing(db()) as conn:
        urls = {r[0] for r in conn.execute("SELECT image_url FROM products WHERE image_url LIKE '/uploads/%'")}
    for url in sorted(urls):
        path = (UPLOAD_DIR / Path(url).name).resolve()
        if path.parent != UPLOAD_DIR.resolve() or not path.is_file() or (ORIGINALS_DIR / path.name).exists():
            skipped += 1
            continue
        try:
            with Image.open(path) as source:
                image = source.convert("RGB")
            _save_original(image, path.name)
            tmp = path.with_suffix(".tmp.webp")
            enhance_photo(image).save(tmp, "WEBP", quality=86, method=6)
            os.replace(tmp, path)
            enhanced += 1
        except (OSError, UnidentifiedImageError):
            skipped += 1
    return {"ok": True, "enhanced": enhanced, "skipped": skipped}

@app.post("/api/orders")
def create_order(order: OrderRequest):
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", order.email):
        raise HTTPException(422, "Enter a valid email address.")
    methods = enabled_payment_methods()
    payment_method = order.payment_method or (methods[0] if methods else "enquiry")
    if order.payment_method is not None and order.payment_method not in methods:
        raise HTTPException(400, "Please choose an available payment method.")
    address = (order.delivery_address or "").strip()
    if order.fulfilment == "delivery" and len(address) < 8:
        raise HTTPException(422, "Please enter the full delivery address.")
    if order.fulfilment == "pickup":
        address = "Pickup at " + payment_settings()["pickup_address"]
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
        deposit_cents = 0
        for item in order.items:
            product = catalog[item.product_id]
            line_total = product["price_cents"] * item.quantity
            total += line_total
            line_items.append({"product_id": item.product_id, "name": product["name"],
                "quantity": item.quantity, "unit_price_cents": product["price_cents"],
                "line_total_cents": line_total})
        subtotal = total
        quantity = sum(item.quantity for item in order.items)
        delivery_cents, trips = delivery_fee_for(quantity) if order.fulfilment == "delivery" else (0, 0)
        # GST applies to the goods and the delivery charge.
        gst_cents = gst_for(subtotal + delivery_cents)
        gst_percent = payment_settings()["gst_percent"]
        total = subtotal + delivery_cents + gst_cents
        if payment_method == "deposit_transfer":
            deposit_cents = deposit_for(total)
        cur = conn.execute("""INSERT INTO orders
            (customer_name,email,phone,delivery_address,message,items_json,total_cents,payment_method,deposit_cents,
             subtotal_cents,gst_cents,gst_percent,fulfilment,delivery_cents,delivery_trips)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (order.customer_name, order.email, order.phone, address,
             order.message, json.dumps(line_items), total, payment_method, deposit_cents,
             subtotal, gst_cents, gst_percent, order.fulfilment, delivery_cents, trips))
        conn.commit()
        order_id = cur.lastrowid
    notification_sent = send_order_notification(order_id, order.customer_name, order.email,
        order.phone, address, order.message, line_items, total, payment_method,
        delivery_cents=delivery_cents, fulfilment=order.fulfilment)
    return {"order_id": order_id, "status": "pending",
        "payment_status": "unpaid", "payment_method": payment_method,
        "subtotal_cents": subtotal, "gst_cents": gst_cents, "gst_percent": gst_percent,
        "fulfilment": order.fulfilment, "delivery_cents": delivery_cents, "delivery_trips": trips,
        "deposit_cents": deposit_cents, "balance_cents": total - deposit_cents,
        "bank_transfer": bank_details(order_id) if payment_method == "deposit_transfer" else None,
        "checkout_available": payment_method == "card" or (order.payment_method is None and bool(os.getenv("STRIPE_SECRET_KEY"))),
        "notification_sent": notification_sent, "total_cents": total, "currency": CURRENCY}

class CheckoutRequest(BaseModel):
    order_id: int = Field(ge=1)

@app.post("/api/checkout")
def create_checkout_session(payload: CheckoutRequest, request: Request):
    secret_key = os.getenv("STRIPE_SECRET_KEY")
    if not secret_key:
        raise HTTPException(503, "Online card checkout is not configured yet.")
    try:
        import stripe
    except ImportError:
        raise HTTPException(503, "Payment service is unavailable.")
    with closing(db()) as conn:
        order = conn.execute("SELECT id,email,status,payment_status FROM orders WHERE id=?", (payload.order_id,)).fetchone()
        if not order:
            raise HTTPException(404, "Order not found.")
        if order["payment_status"] == "paid" or order["status"] == "cancelled":
            raise HTTPException(409, "This order is no longer payable.")
        row = conn.execute("SELECT items_json,gst_cents,delivery_cents FROM orders WHERE id=?", (payload.order_id,)).fetchone()
        items = json.loads(row[0])
        if row[2]:
            items.append({"name": "Delivery", "unit_price_cents": row[2], "quantity": 1})
        if row[1]:
            items.append({"name": "GST", "unit_price_cents": row[1], "quantity": 1})
    stripe.api_key = secret_key
    origin = str(request.base_url).rstrip("/")
    try:
        session = stripe.checkout.Session.create(
            mode="payment", payment_method_types=["card"],
            line_items=[{"price_data":{"currency":CURRENCY,"product_data":{"name":i["name"]},
                "unit_amount":i["unit_price_cents"]},"quantity":i["quantity"]} for i in items],
            customer_email=order["email"], client_reference_id=str(order["id"]),
            metadata={"order_id":str(order["id"])},
            success_url=origin + "/?payment=success&session_id={CHECKOUT_SESSION_ID}",
            cancel_url=origin + "/?payment=cancelled")
    except Exception:
        raise HTTPException(502, "Unable to start secure checkout. Please contact the store.")
    with closing(db()) as conn:
        conn.execute("UPDATE orders SET stripe_session_id=? WHERE id=?", (session.id, payload.order_id))
        conn.commit()
    return {"checkout_url":session.url,"session_id":session.id}

@app.post("/api/stripe/webhook")
async def stripe_webhook(request: Request):
    webhook_secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not webhook_secret:
        raise HTTPException(503, "Payment webhook is not configured.")
    try:
        import stripe
        event = stripe.Webhook.construct_event(await request.body(),
            request.headers.get("stripe-signature", ""), webhook_secret)
    except ImportError:
        raise HTTPException(503, "Payment service is unavailable.")
    except Exception:
        raise HTTPException(400, "Invalid payment webhook.")
    if event["type"] in ("checkout.session.completed","checkout.session.async_payment_succeeded"):
        session = event["data"]["object"]
        if session.get("payment_status") == "paid":
            oid = (session.get("metadata") or {}).get("order_id") or session.get("client_reference_id")
            if oid and str(oid).isdigit():
                with closing(db()) as conn:
                    conn.execute("""UPDATE orders SET payment_status='paid',status='confirmed',
                        stripe_payment_intent_id=? WHERE id=? AND stripe_session_id=?""",
                        (session.get("payment_intent"),int(oid),session.get("id")))
                    conn.commit()
    return {"received":True}
