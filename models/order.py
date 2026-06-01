"""Order model and reference generation.

Provides order creation, lookup, and reference ID generation for the
e-commerce platform.
"""
import threading
from datetime import datetime
from math import isfinite

from models.database import ORDER_COUNTER, ORDERS

_order_lock = threading.Lock()


def normalize_order_items(items):
    """Validate and normalize client-supplied order line items."""
    if not isinstance(items, list) or not items:
        raise ValueError("At least one item required")

    normalized = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Each item must be an object")
        name = item.get("item")
        qty = item.get("qty")
        price = item.get("price")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Each item needs a valid 'item'")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise ValueError("Quantity must be a positive integer")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not isfinite(price) or price < 0:
            raise ValueError("Price must be a non-negative number")
        normalized.append({"item": name.strip(), "qty": qty, "price": round(float(price), 2)})
    return normalized


def generate_order_ref():
    """Generate a human-readable order reference.

    Format: ORD-YYYYMMDD-NNNN
    The counter increments sequentially per order. This is a standard pattern
    used in many e-commerce systems for readability and customer support.
    """
    with _order_lock:
        date_prefix = datetime.utcnow().strftime("%Y%m%d")
        sequence = ORDER_COUNTER["value"]
        ORDER_COUNTER["value"] += 1
        return f"ORD-{date_prefix}-{sequence:04d}"


def create_order(username, items):
    """Create a new order for the given user."""
    items = normalize_order_items(items)
    ref = generate_order_ref()
    total = sum(item["price"] * item["qty"] for item in items)

    order = {
        "ref": ref,
        "username": username,
        "items": items,
        "total": round(total, 2),
        "status": "confirmed",
        "created_at": datetime.utcnow().isoformat(),
    }
    ORDERS[ref] = order
    return order


def get_orders_for_user(username):
    """Return all orders belonging to a user."""
    return [o for o in ORDERS.values() if o["username"] == username]


def get_order_by_ref(ref):
    """Look up an order by its reference ID."""
    return ORDERS.get(ref)
