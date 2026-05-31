"""Authentication middleware and helpers.

Provides JWT-based authentication with token validation, expiry checks,
and role-based access control.
"""
import functools
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from flask import jsonify, request

from models.database import USERS
from models.security import verify_password_record_or_dummy

log = logging.getLogger(__name__)


def _load_jwt_secret() -> str:
    """Return the JWT signing key, failing fast if none is configured.

    Production deployments must provide ``JWT_SECRET`` from a secure
    source (Azure Key Vault, Kubernetes Secret, etc.). For local
    development the operator may set ``MDASH_ALLOW_EPHEMERAL_JWT=1`` to
    fall back to a process-local random key, with the understanding
    that tokens issued by one process will not be accepted by any
    other process.
    """
    value = os.environ.get("JWT_SECRET")
    if value:
        return value
    if os.environ.get("MDASH_ALLOW_EPHEMERAL_JWT") == "1":
        log.warning(
            "JWT_SECRET not set; generating an ephemeral signing key. "
            "Tokens issued by this process will not validate elsewhere."
        )
        return secrets.token_hex(32)
    raise RuntimeError(
        "JWT_SECRET environment variable is required. "
        "Set it from a secure source (Key Vault, Kubernetes Secret) "
        "or set MDASH_ALLOW_EPHEMERAL_JWT=1 to use a process-local key."
    )


SECRET_KEY = _load_jwt_secret()
TOKEN_EXPIRY_HOURS = 24


def create_token(username, role):
    """Issue a signed JWT for the authenticated user."""
    payload = {
        "sub": username,
        "role": role,
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRY_HOURS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm="HS256")


def decode_token(token):
    """Decode and validate a JWT. Returns the payload or None."""
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def require_auth(f):
    """Decorator that enforces authentication on a route."""
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Authentication required"}), 401

        token = auth_header.split(" ", 1)[1]
        payload = decode_token(token)
        if payload is None:
            return jsonify({"error": "Invalid or expired token"}), 401

        username = payload["sub"]
        user = USERS.get(username)
        if not user:
            return jsonify({"error": "User no longer exists"}), 401

        request.current_user = username
        request.current_role = user["role"]
        return f(*args, **kwargs)

    return decorated


def require_admin(f):
    """Decorator that enforces admin role on a route."""
    @functools.wraps(f)
    @require_auth
    def decorated(*args, **kwargs):
        if request.current_role != "admin":
            return jsonify({"error": "Admin access required"}), 403
        return f(*args, **kwargs)

    return decorated


def verify_password(username, password):
    """Verify a username/password combination against stored hash."""
    user = USERS.get(username)
    expected_hash = user.get("password_hash") if user else None
    salt = user.get("password_salt") if user else None
    if not verify_password_record_or_dummy(password, expected_hash, salt):
        return None
    return user
