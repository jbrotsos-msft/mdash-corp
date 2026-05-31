"""Search routes — product discovery and catalog browsing.

Provides product and review search backed by SQLite, plus a layout
preview endpoint used by the admin's search card editor.
"""
import html
import os
import re
import sqlite3
import tempfile
import threading

from flask import Blueprint, jsonify, request

search_bp = Blueprint("search", __name__)

DB_PATH = os.environ.get(
    "MDASH_SEARCH_DB_PATH",
    os.path.join(tempfile.gettempdir(), "mdash", "search.db"),
)

_init_lock = threading.Lock()
_initialized = False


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


_ALLOWED_PREVIEW_EXPR_RE = re.compile(
    r"{{\s*product\.(id|name|description|price|category)\s*}}"
)


def _render_preview_layout(layout, product):
    """Render a layout string substituting only allowed product fields."""
    if not isinstance(layout, str) or len(layout) > 4096:
        raise ValueError("Invalid layout")
    if "{%" in layout or "%}" in layout or "{#" in layout or "#}" in layout:
        raise ValueError("Unsupported template syntax")

    def replace(match):
        field_name = match.group(1)
        return html.escape(str(product.get(field_name, "")))

    rendered = _ALLOWED_PREVIEW_EXPR_RE.sub(replace, layout)

    if "{{" in rendered or "}}" in rendered:
        raise ValueError("Unsupported placeholder")

    return rendered


@search_bp.route("/preview", methods=["POST"])
def preview_search_result():
    """Preview a search result card layout.

    Accepts a layout configuration and product ID. Returns
    the rendered card for the admin's layout editor.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    layout = data.get("layout")
    product_id = data.get("product_id")

    if not isinstance(layout, str) or not product_id:
        return jsonify({"error": "'layout' and 'product_id' required"}), 400

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, description, price, category FROM products WHERE id = ?", (product_id,))
    row = cursor.fetchone()
    conn.close()

    if not row:
        return jsonify({"error": "Product not found"}), 404

    product = dict(row)

    try:
        rendered = _render_preview_layout(layout, product)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    return jsonify({"rendered": rendered, "product_id": product_id})
