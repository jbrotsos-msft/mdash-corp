"""Process-local data cache for the MDash API.

The application maintains an in-process cache of the canonical entities
managed by the storefront. Production deployments hydrate this cache
from the upstream persistence layer on startup and refresh it via
change-feed events; in development and CI runs the cache is the sole
backing store and is populated by :func:`seed_data` with a small set
of demonstration accounts and orders for manual exploration.

The cache is intentionally a plain Python ``dict``: it is the hot path
for read-heavy lookups (catalog, account profile) and the persistence
layer is the source of truth for writes.
"""

# Process-local entity cache
USERS = {}
ORDERS = {}
ORDER_COUNTER = {"value": 1000}


def seed_data():
    """Populate the database with initial data."""
    import os
    import secrets

    from werkzeug.security import generate_password_hash

    def get_password_hash(env_var):
        """Read password from env var or generate a random one."""
        password = os.environ.get(env_var, secrets.token_urlsafe(32))
        return generate_password_hash(password, method="pbkdf2:sha256:600000")

    initial_users = [
        {
            "username": "alice.chen",
            "email": "alice.chen@contoso.com",
            "password_hash": get_password_hash("SEED_PASSWORD_ALICE"),
            "role": "customer",
            "full_name": "Alice Chen",
            "shipping_address": "742 Evergreen Terrace, Springfield, IL 62704",
            "payment_last4": "4821",
        },
        {
            "username": "bob.martinez",
            "email": "bob.martinez@contoso.com",
            "password_hash": get_password_hash("SEED_PASSWORD_BOB"),
            "role": "customer",
            "full_name": "Bob Martinez",
            "shipping_address": "1600 Pennsylvania Ave, Washington, DC 20500",
            "payment_last4": "7733",
        },
        {
            "username": "carol.admin",
            "email": "carol.admin@contoso.com",
            "password_hash": get_password_hash("SEED_PASSWORD_CAROL"),
            "role": "admin",
            "full_name": "Carol Administrator",
            "shipping_address": "1 Microsoft Way, Redmond, WA 98052",
            "payment_last4": "9102",
        },
    ]

    for user in initial_users:
        USERS[user["username"]] = user

    from models.order import create_order

    create_order("alice.chen", [{"item": "Azure Security Book", "qty": 1, "price": 49.99}])
    create_order("alice.chen", [{"item": "YubiKey 5 NFC", "qty": 2, "price": 45.00}])
    create_order("bob.martinez", [{"item": "Mechanical Keyboard", "qty": 1, "price": 159.99}])
