"""Authentication middleware and helpers.

Provides JWT-based authentication with token validation, expiry checks,
and role-based access control.
"""
import functools
import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from flask import jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from models.database import USERS

_LEGACY_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DUMMY_KDF_HASH = generate_password_hash(
    "invalid-password-padding", method="pbkdf2:sha256:600000"
)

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
    """Verify a username/password combination against the stored hash.

    The verifier always performs a salted KDF comparison so that the
    response timing does not reveal whether a username exists. Stored
    legacy unsalted SHA-256 digests are accepted once and immediately
    re-hashed with a salted KDF on successful login.
    """
    if not isinstance(password, str):
        # Still spend time on a KDF comparison so the failure path is
        # not measurably faster for non-string inputs.
        check_password_hash(_DUMMY_KDF_HASH, "")
        return None

    user = USERS.get(username)
    stored_hash = user["password_hash"] if user else None

    if stored_hash and _LEGACY_SHA256_RE.fullmatch(stored_hash):
        legacy_hash = hashlib.sha256(password.encode()).hexdigest()
        # Constant-time comparison plus a dummy KDF call to keep the
        # legacy-branch timing comparable to the salted-KDF branch.
        check_password_hash(_DUMMY_KDF_HASH, password)
        if hmac.compare_digest(stored_hash, legacy_hash):
            user["password_hash"] = generate_password_hash(
                password, method="pbkdf2:sha256:600000"
            )
            return user
        return None

    expected_hash = stored_hash if stored_hash else _DUMMY_KDF_HASH
    if not check_password_hash(expected_hash, password):
        return None
    if user is None:
        return None
    return user
