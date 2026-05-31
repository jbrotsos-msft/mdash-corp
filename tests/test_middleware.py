"""Tests for cross-cutting middleware: request ID, error handlers, JWT."""
import importlib
import os
import sys


def test_request_id_is_added_when_absent(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    rid = resp.headers.get("X-Request-ID")
    assert rid and len(rid) == 32


def test_request_id_is_echoed_when_supplied(client):
    resp = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
    assert resp.headers.get("X-Request-ID") == "trace-abc-123"


def test_unknown_route_returns_json_error(client):
    resp = client.get("/does-not-exist")
    assert resp.status_code == 404
    assert resp.is_json
    assert resp.get_json() == {"error": "Not found"}


def test_method_not_allowed_returns_json_error(client):
    resp = client.delete("/health")
    assert resp.status_code == 405
    assert resp.is_json


def test_missing_jwt_secret_raises_runtime_error(monkeypatch):
    """The auth module refuses to load without JWT_SECRET unless the
    operator explicitly opts in to an ephemeral key."""
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("MDASH_ALLOW_EPHEMERAL_JWT", raising=False)

    sys.modules.pop("models.auth", None)
    try:
        import pytest
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            importlib.import_module("models.auth")
    finally:
        sys.modules.pop("models.auth", None)
        os.environ["JWT_SECRET"] = "test-secret-do-not-use-in-production"
        importlib.import_module("models.auth")
