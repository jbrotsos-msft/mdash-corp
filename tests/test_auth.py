"""Authentication and authorization smoke tests."""
import pytest

PROTECTED_ROUTES = [
    ("GET", "/api/orders"),
    ("GET", "/api/payments/balance"),
    ("POST", "/api/admin/role"),
    ("POST", "/api/reports/generate"),
    ("POST", "/api/products/webhook"),
]


@pytest.mark.parametrize("method,route", PROTECTED_ROUTES)
def test_protected_routes_require_auth(client, method, route):
    resp = client.open(route, method=method, json={})
    assert resp.status_code == 401


def test_login_with_valid_credentials_returns_token(client):
    import os
    resp = client.post(
        "/api/auth/login",
        json={"username": "alice.chen", "password": os.environ["SEED_PASSWORD_ALICE"]},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert "token" in body and isinstance(body["token"], str)


def test_login_with_invalid_credentials_rejected(client):
    resp = client.post(
        "/api/auth/login",
        json={"username": "alice.chen", "password": "wrong"},
    )
    assert resp.status_code in {401, 403}


def test_admin_can_request_and_approve_role_change(client, admin_token, user_token):
    """The four-eyes workflow: a user (or admin) creates a role-change
    request and a *different* admin approves and applies it."""
    user_headers = {"Authorization": f"Bearer {user_token}"}
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    req = client.post(
        "/api/admin/role-request",
        headers=user_headers,
        json={"username": "alice.chen", "new_role": "admin"},
    )
    assert req.status_code == 201

    approve = client.post(
        "/api/admin/role-request/alice.chen/approve",
        headers=admin_headers,
    )
    assert approve.status_code == 200

    apply_resp = client.post(
        "/api/admin/role",
        headers=admin_headers,
        json={"username": "alice.chen", "new_role": "admin"},
    )
    assert apply_resp.status_code == 200
