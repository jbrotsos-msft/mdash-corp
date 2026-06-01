"""Authentication routes — login and token management."""
from collections import defaultdict, deque
from threading import Lock
from time import time

from flask import Blueprint, jsonify, request

from models.auth import create_token, verify_password

auth_bp = Blueprint("auth", __name__)

MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 300

_login_failures = defaultdict(deque)
_login_failures_lock = Lock()


def _login_key(username):
    return (request.remote_addr or "", str(username))


def _prune(attempts, now):
    while attempts and now - attempts[0] > LOGIN_WINDOW_SECONDS:
        attempts.popleft()


def _too_many_attempts(username):
    now = time()
    key = _login_key(username)
    with _login_failures_lock:
        attempts = _login_failures[key]
        _prune(attempts, now)
        return len(attempts) >= MAX_LOGIN_ATTEMPTS


def _record_failed_attempt(username):
    now = time()
    key = _login_key(username)
    with _login_failures_lock:
        attempts = _login_failures[key]
        _prune(attempts, now)
        attempts.append(now)


def _clear_failed_attempts(username):
    key = _login_key(username)
    with _login_failures_lock:
        _login_failures.pop(key, None)


@auth_bp.route("/login", methods=["POST"])
def login():
    """Authenticate a user and return a JWT."""
    data = request.get_json()
    if not data or "username" not in data or "password" not in data:
        return jsonify({"error": "Username and password required"}), 400

    username = data["username"]
    password = data["password"]

    if _too_many_attempts(username):
        return jsonify({"error": "Too many login attempts"}), 429

    user = verify_password(username, password)
    if not user:
        _record_failed_attempt(username)
        return jsonify({"error": "Invalid credentials"}), 401

    _clear_failed_attempts(username)
    token = create_token(user["username"], user["role"])
    return jsonify({"token": token, "username": user["username"], "role": user["role"]})
