"""CORS header behavior."""


def test_allowed_origin_is_reflected(client):
    resp = client.get("/health", headers={"Origin": "https://app.test.local"})
    assert resp.status_code == 200
    assert resp.headers.get("Access-Control-Allow-Origin") == "https://app.test.local"
    assert "Origin" in resp.headers.get("Vary", "")


def test_unknown_origin_is_not_reflected(client):
    resp = client.get("/health", headers={"Origin": "https://attacker.example"})
    assert resp.status_code == 200
    assert resp.headers.get("Access-Control-Allow-Origin") != "https://attacker.example"
