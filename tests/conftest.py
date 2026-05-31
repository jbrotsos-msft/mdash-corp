"""Shared pytest fixtures for the MDash test suite."""
import os

import pytest

os.environ.setdefault("JWT_SECRET", "test-secret-do-not-use-in-production")
os.environ.setdefault("CORS_ALLOWED_ORIGINS", "https://app.test.local")
os.environ.setdefault("SEED_PASSWORD_ALICE", "AlicePass!23")
os.environ.setdefault("SEED_PASSWORD_BOB", "BobPass!23")
os.environ.setdefault("SEED_PASSWORD_CAROL", "CarolPass!23")


@pytest.fixture(scope="session")
def app():
    from app import app as flask_app
    from models import database
    from models.database import seed_data

    database.USERS.clear()
    database.ORDERS.clear()
    seed_data()

    flask_app.config.update(TESTING=True)
    return flask_app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def admin_token(client):
    resp = client.post(
        "/api/auth/login",
        json={"username": "carol.admin", "password": os.environ["SEED_PASSWORD_CAROL"]},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["token"]


@pytest.fixture()
def user_token(client):
    resp = client.post(
        "/api/auth/login",
        json={"username": "alice.chen", "password": os.environ["SEED_PASSWORD_ALICE"]},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["token"]
