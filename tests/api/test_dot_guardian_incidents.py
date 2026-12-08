"""End-to-end coverage for scoped Dot access to Guardian incident episodes.

These tests use the dedicated PostgreSQL integration database, the real Guardian
inspector, and the FastAPI application. They intentionally do not use a mock
store for either detection or API state.
"""
from datetime import datetime, timedelta, timezone
import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.control_api.main import create_app
from services.control.guardian import inspect
from services.control.setup import provision_dot, revoke_dot
from services.control.store import Base, Event, Identity, Record, Store, token_hash


DOT_TOKEN = "dot-guardian-test-token-32-characters-minimum"


@pytest.fixture
def incident_store(monkeypatch):
    monkeypatch.setenv("MCS_OS_ENV", "development")
    url = os.getenv(
        "MCS_TEST_DATABASE_URL",
        "postgresql+psycopg://postgres:integration-local-fixture@127.0.0.1:55439/os_control_test",
    )
    if not url.rsplit("/", 1)[-1].split("?", 1)[0].endswith("_test"):
        raise RuntimeError("Tests require a dedicated _test database")
    store = Store(url)
    Base.metadata.drop_all(store.engine)
    store.migrate()
    with store.transaction() as s:
        for role in ("founder_ceo", "cto", "commercial"):
            s.add(Identity(identity_id="operator:" + role, kind="operator", role=role,
                           token_hash=token_hash("dot-test-" + role), scopes={}))
    provision_dot(store, DOT_TOKEN)
    yield store
    store.engine.dispose()


def _seed_queue_lag(store):
    event_id = "dot-fixture-" + str(uuid.uuid4())
    with store.transaction() as s:
        s.add(Event(producer="tv-insights", event_id=event_id,
                    event_type="commercial.plan.requested.v1", product_slug="tv-insights",
                    content_hash="fixture", envelope={}, status="received",
                    received_at=time.time() - 600))
    return event_id


def _resolve_queue_lag(store, event_id):
    with store.transaction() as s:
        row = s.get(Event, ("tv-insights", event_id))
        row.status = "processed"


def _dot_headers():
    return {"Authorization": "Bearer " + DOT_TOKEN}


def _operator_headers(role="founder_ceo"):
    return {"Authorization": "Bearer dot-test-" + role}


def test_dot_incident_assignment_followup_recovery_and_recurrence(incident_store):
    store = incident_store
    event_id = _seed_queue_lag(store)
    first = inspect(store)
    assert first["checks"]["integration_queue_lag"] is False
    with store.transaction() as s:
        episode = s.get(Record, ("incident", "integration_queue_lag"))
        first_id = "integration_queue_lag:" + episode.body["occurrence_id"]

    with TestClient(create_app(store)) as client:
        listing = client.get("/v1/guardian-incidents", headers=_dot_headers())
        assert listing.status_code == 200
        incident = next(i for i in listing.json()["incidents"] if i["incident_id"] == first_id)
        assert incident["status"] == "open"
        assert incident["check"] == "integration_queue_lag"

        due = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        assigned = client.post(f"/v1/guardian-incidents/{first_id}/assign",
                               json={"owner_role": "cto", "due_at": due}, headers=_dot_headers())
        assert assigned.status_code == 200, assigned.text
        assert assigned.json()["assignment"]["owner_role"] == "cto"
        assert assigned.json()["assignment"]["due_at"]

        follow_up = {"note": "Queue worker restarted; monitoring backlog.",
                     "idempotency_key": "dot-note-" + first_id}
        posted = client.post(f"/v1/guardian-incidents/{first_id}/follow-ups",
                             json=follow_up, headers=_dot_headers())
        assert posted.status_code == 201, posted.text
        assert posted.json()["is_duplicate"] is False
        replay = client.post(f"/v1/guardian-incidents/{first_id}/follow-ups",
                             json=follow_up, headers=_dot_headers())
        assert replay.status_code == 201, replay.text
        assert replay.json()["is_duplicate"] is True

        assignee = client.get("/v1/incidents", headers=_operator_headers("cto")).json()["incidents"]
        found = next(i for i in assignee if i["record_id"] == "integration_queue_lag")
        assert found["assignment"]["owner_role"] == "cto"
        assert found["follow_ups"][0]["note"] == follow_up["note"]
        unrelated = client.get("/v1/incidents", headers=_operator_headers("commercial")).json()["incidents"]
        found = next(i for i in unrelated if i["record_id"] == "integration_queue_lag")
        assert "follow_ups" not in found

        # Dot can use the incident-specific surface but cannot use broader
        # operator or directive routes.
        assert client.post("/v1/directives", json={"target_role": "cto", "title": "Test directive",
                                                   "instructions": "Do not permit this."},
                           headers=_dot_headers()).status_code == 403
        assert client.get("/v1/directives", headers=_dot_headers()).status_code == 403
        assert client.get("/v1/actions", headers=_dot_headers()).status_code == 403
        assert client.get("/v1/guardian-incidents").status_code == 401

        _resolve_queue_lag(store, event_id)
        recovered = inspect(store)
        assert recovered["checks"]["integration_queue_lag"] is True
        prior = next(i for i in client.get("/v1/guardian-incidents", headers=_dot_headers()).json()["incidents"]
                     if i["incident_id"] == first_id)
        assert prior["status"] == "resolved"
        assert prior["resolved_at"]
        assert prior["assignment"]["owner_role"] == "cto"
        assert len(prior["follow_ups"]) == 1

        second_event = _seed_queue_lag(store)
        recurring = inspect(store)
        assert recurring["checks"]["integration_queue_lag"] is False
        with store.transaction() as s:
            current = s.get(Record, ("incident", "integration_queue_lag"))
            second_id = "integration_queue_lag:" + current.body["occurrence_id"]
        assert second_id != first_id
        incidents = client.get("/v1/guardian-incidents", headers=_dot_headers()).json()["incidents"]
        current = next(i for i in incidents if i["incident_id"] == second_id)
        assert current["status"] == "open"
        assert current["assignment"] is None
        assert current["follow_ups"] == []
        _resolve_queue_lag(store, second_event)
        inspect(store)

    revoke_dot(store)
    with TestClient(create_app(store)) as client:
        assert client.get("/v1/guardian-incidents", headers=_dot_headers()).status_code == 401


def test_dot_incident_scope_and_forged_episode_ids_are_denied(incident_store):
    store = incident_store
    _seed_queue_lag(store)
    inspect(store)
    with store.transaction() as s:
        # A non-Guardian incident in another product must not leak through the
        # Dot incident view.
        s.add(Record(namespace="guardian_episode", record_id="foreign-episode", product_slug="other-product",
                     body={"status": "open", "check": "foreign", "occurrence_id": "foreign-episode"}))
        dot = next(i for i in s.scalars(select(Identity)) if i.kind == "service" and i.role == "guardian_dot")
        assert dot.scopes == {"guardian_incidents": True}
    with TestClient(create_app(store)) as client:
        response = client.get("/v1/guardian-incidents", headers=_dot_headers())
        assert response.status_code == 200
        assert all(i["incident_id"] != "foreign-episode" for i in response.json()["incidents"])
        due = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        assert client.post("/v1/guardian-incidents/foreign-episode/assign",
                           json={"owner_role": "cto", "due_at": due}, headers=_dot_headers()).status_code == 404
        assert client.post("/v1/guardian-incidents/foreign-episode/follow-ups",
                           json={"note": "forged", "idempotency_key": "forged-key"},
                           headers=_dot_headers()).status_code == 404
        assert client.post("/v1/guardian-incidents/made-up-episode/assign",
                           json={"owner_role": "cto", "due_at": due},
                           headers=_dot_headers()).status_code == 404


def test_dot_console_cookie_origin_logout_and_token_rotation(incident_store):
    store = incident_store
    _seed_queue_lag(store)
    inspect(store)
    origin = "https://testserver"
    with TestClient(create_app(store), base_url=origin) as client:
        page = client.get("/v1/guardian-incidents/console")
        assert page.status_code == 200
        assert "Content-Security-Policy" in page.headers
        assert page.headers["Cache-Control"] == "no-store, private"
        assert client.get("/v1/guardian-incidents").status_code == 401

        denied = client.post("/v1/guardian-incidents/console/session", json={"token": DOT_TOKEN},
                             headers={"Origin": "https://attacker.example"})
        assert denied.status_code == 403
        login = client.post("/v1/guardian-incidents/console/session", json={"token": DOT_TOKEN},
                            headers={"Origin": origin})
        assert login.status_code == 200, login.text
        cookie = login.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
        assert "path=/v1/guardian-incidents" in cookie
        assert client.get("/v1/guardian-incidents").status_code == 200
        assert client.get("/v1/actions").status_code == 401

        # Unsafe requests require the configured same origin, even with a valid cookie.
        cross_origin = client.post("/v1/guardian-incidents/not-real/follow-ups",
                                   json={"note": "x", "idempotency_key": "cross-origin-key"},
                                   headers={"Origin": "https://attacker.example"})
        assert cross_origin.status_code == 403
        logout = client.delete("/v1/guardian-incidents/console/session", headers={"Origin": origin})
        assert logout.status_code == 200
        assert client.get("/v1/guardian-incidents").status_code == 401

        second_login = client.post("/v1/guardian-incidents/console/session", json={"token": DOT_TOKEN},
                                   headers={"Origin": origin})
        assert second_login.status_code == 200
        assert client.get("/v1/guardian-incidents").status_code == 200
        replacement = "dot-guardian-rotated-token-32-characters-minimum"
        provision_dot(store, replacement)
        assert client.get("/v1/guardian-incidents").status_code == 401
        assert client.post("/v1/guardian-incidents/console/session", json={"token": DOT_TOKEN},
                           headers={"Origin": origin}).status_code == 401
        replacement_login = client.post("/v1/guardian-incidents/console/session",
                                        json={"token": replacement}, headers={"Origin": origin})
        assert replacement_login.status_code == 200
        assert client.get("/v1/guardian-incidents").status_code == 200
