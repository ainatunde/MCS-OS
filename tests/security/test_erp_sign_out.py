"""Console sign-out ends the ERPNext session with POST (required by Frappe v16)."""
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

import apps.control_api.security as security

ORIGIN = "https://command.mcsolutions.stream"


def app_with_erp(monkeypatch, handler):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(record)
        return real_client(*args, **kwargs)

    monkeypatch.setenv("ERPNEXT_URL", "https://erp.example.test")
    monkeypatch.setenv("MCS_CORS_ORIGINS", ORIGIN)
    monkeypatch.setattr(security.httpx, "AsyncClient", fake_client)
    app = FastAPI()
    security.register_sessions(app)
    return TestClient(app), seen


def frappe_v16(request):
    # Frappe v16 whitelists logout for POST only and refuses other methods.
    if request.url.path == "/api/method/logout":
        return httpx.Response(200 if request.method == "POST" else 403)
    return httpx.Response(404)


def test_sign_out_posts_to_erp_logout(monkeypatch):
    client, seen = app_with_erp(monkeypatch, frappe_v16)
    client.cookies.set(security.COOKIE, "fixture-sid")
    response = client.delete("/v1/session", headers={"Origin": ORIGIN})
    assert response.status_code == 200
    assert [(r.method, r.url.path) for r in seen] == [("POST", "/api/method/logout")]
    assert "sid=fixture-sid" in seen[0].headers.get("cookie", "")


def test_sign_out_reports_unconfirmed_erp_logout(monkeypatch):
    client, _ = app_with_erp(monkeypatch, lambda request: httpx.Response(500))
    client.cookies.set(security.COOKIE, "fixture-sid")
    assert client.delete("/v1/session", headers={"Origin": ORIGIN}).status_code == 503
