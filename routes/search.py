"""Search routes — product discovery and catalog browsing.

Provides product and review search backed by SQLite, plus a layout
preview endpoint used by the admin's search card editor.
"""
import html
import os
import sqlite3
import tempfile
import threading

from flask import Blueprint, jsonify, request

from models.auth import require_auth

search_bp = Blueprint("search", __name__)

DB_PATH = os.environ.get(
    "MDASH_SEARCH_DB_PATH",
    os.path.join(tempfile.gettempdir(), "mdash", "search.db"),
)

_init_lock = threading.Lock()
_initialized = False

# Server-side allowlist of card layouts. Callers select a layout by its
# identifier instead of submitting a raw template string, which
# eliminates the server-side template injection class entirely.
_CARD_LAYOUTS = {
    "compact": (
        "<div class=\"card compact\">"
        "<strong>{name}</strong> — ${price:.2f}"
        "</div>"
    ),
    "detailed": (
        "<div class=\"card detailed\">"
        "<h3>{name}</h3>"
        "<p>{description}</p>"
        "<p>Category: {category}</p>"
        "<p>Price: ${price:.2f}</p>"
        "</div>"
    ),
    "minimal": "<span class=\"card minimal\">{name}</span>",
}


def _ensure_initialized():
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        _init_schema()
        _initialized = True


def get_db():
    """Get a connection to the search database."""
    _ensure_initialized()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_schema():
    """Initialize the search database with product and review data."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            price REAL,
            category TEXT,
            sku_notes TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id TEXT,
            reviewer TEXT,
            rating INTEGER,
            comment TEXT,
            review_status TEXT
        )
    """)

    # Seed data
    cursor.execute("SELECT COUNT(*) FROM products")
    if cursor.fetchone()[0] == 0:
        cursor.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", [
            ("PROD-001", "Azure Security Book", "Comprehensive guide to Azure security", 49.99, "books", "in stock"),
            ("PROD-002", "YubiKey 5 NFC", "Hardware security key with NFC", 45.00, "security", "bulk discount available"),
            ("PROD-003", "Wireless Mouse", "Bluetooth ergonomic mouse with USB-C charging", 39.99, "accessories", "in stock"),
        ])
        cursor.executemany("INSERT INTO reviews (product_id, reviewer, rating, comment, review_status) VALUES (?, ?, ?, ?, ?)", [
            ("PROD-001", "alice.chen", 5, "Excellent coverage of cloud security topics", "verified_purchase"),
            ("PROD-002", "bob.martinez", 4, "Works great with Azure AD", "verified_purchase"),
            ("PROD-003", "carol.admin", 5, "Comfortable for long work sessions", "verified_purchase"),
        ])
    conn.commit()
    conn.close()


@search_bp.route("")
def search_products():
    """Search products by name or description.

    Accepts a query string parameter 'q' and searches the product catalog.
    Results include product details and average ratings.
    """
    q = request.args.get("q", "")
    category = request.args.get("category", "")

    if not q:
        return jsonify({"error": "Search query 'q' is required"}), 400

    conn = get_db()
    cursor = conn.cursor()

    if category:
        cursor.execute(
            "SELECT id, name, description, price, category FROM products "
            "WHERE (name LIKE ? OR description LIKE ?) AND category = ?",
            (f"%{q}%", f"%{q}%", category),
        )
    else:
        cursor.execute(
            "SELECT id, name, description, price, category FROM products "
            "WHERE name LIKE ? OR description LIKE ?",
            (f"%{q}%", f"%{q}%"),
        )

    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify({"query": q, "results": results, "count": len(results)})


@search_bp.route("/reviews")
def search_reviews():
    """Search product reviews by keyword.

    Accepts a query parameter 'q' to search review comments.
    """
    q = request.args.get("q", "")
    if not q:
        return jsonify({"error": "Search query 'q' is required"}), 400

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT r.id, r.product_id, r.reviewer, r.rating, r.comment "
        "FROM reviews r WHERE r.comment LIKE ?",
        (f"%{q}%",),
    )

    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return jsonify({"query": q, "results": results, "count": len(results)})


@search_bp.route("/preview", methods=["POST"])
@require_auth
def preview_search_result():
    """Preview a search result card layout.

    Accepts an allowlisted ``layout_id`` (compact, detailed, minimal)
    and a product ID. Product values are HTML-escaped before being
    substituted, and only the pre-defined layouts are rendered, so
    callers cannot inject template syntax or markup.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    layout_id = data.get("layout_id") or data.get("layout")
    product_id = data.get("product_id")

    if not layout_id or not product_id:
        return jsonify({"error": "'layout_id' and 'product_id' required"}), 400

    layout = _CARD_LAYOUTS.get(layout_id)
    if layout is None:
        return jsonify({
            "error": "Unknown layout_id",
            "allowed": sorted(_CARD_LAYOUTS),
        }), 400

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name, description, price, category FROM products WHERE id = ?",
        (product_id,),
    )
    row = cursor.fetchone()
    conn.close()

    if not row:
        return jsonify({"error": "Product not found"}), 404

    product = dict(row)
    safe_product = {
        "name": html.escape(str(product.get("name", ""))),
        "description": html.escape(str(product.get("description", ""))),
        "category": html.escape(str(product.get("category", ""))),
        "price": float(product.get("price") or 0.0),
    }

    try:
        rendered = layout.format(**safe_product)
    except (KeyError, ValueError) as e:
        return jsonify({"error": f"Template rendering failed: {str(e)}"}), 400

    return jsonify({"rendered": rendered, "product_id": product_id})
