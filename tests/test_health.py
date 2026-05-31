"""Smoke tests covering the public surface area."""


def test_health_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body.get("status") in {"ok", "healthy"}


def test_products_listing_is_public(client):
    resp = client.get("/api/products")
    assert resp.status_code == 200
    assert isinstance(resp.get_json(), (list, dict))


def test_search_endpoint_responds(client):
    resp = client.get("/api/search?q=Azure")
    assert resp.status_code == 200


def test_unknown_route_returns_404(client):
    resp = client.get("/does-not-exist")
    assert resp.status_code == 404
