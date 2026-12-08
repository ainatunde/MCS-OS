"""Guardian incident assignment and private operations follow-up API."""
from datetime import datetime, timezone
import hashlib
import time

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from services.control.security import (
    DEPARTMENTS, GUARDIAN_DOT_ROLE, GUARDIAN_DOT_SCOPE, Principal, authenticate, operator,
)
from services.control.store import Record, Store, digest


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_role: str = Field(min_length=2, max_length=32)
    due_at: str = Field(min_length=10, max_length=64)


class FollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=2048)
    idempotency_key: str = Field(min_length=8, max_length=128)
    evidence: str | None = Field(default=None, max_length=2048)


def _authorize(principal: Principal, *, write=False):
    if principal.kind == "service":
        if principal.role != GUARDIAN_DOT_ROLE or principal.scopes.get(GUARDIAN_DOT_SCOPE) is not True:
            raise HTTPException(403, "Guardian incidents scope required")
        return
    operator(principal)
    if write and principal.role != "founder_ceo":
        raise HTTPException(403, "Only Guardian or the founder may update incidents")


def _aware(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise HTTPException(422, "Timezone-aware due_at required") from None


def _episode(session, incident_id, principal=None, *, lock=False):
    row = session.get(Record, ("guardian_episode", incident_id), with_for_update=lock)
    if not row:
        raise HTTPException(404, "Guardian incident not found")
    if principal and principal.kind == "service":
        product = principal.scopes.get("product_slug", "corporate")
        if row.product_slug != product:
            raise HTTPException(404, "Guardian incident not found")
    return row


def guardian_incident_state(session, incident_id, body, *, now=None):
    now = time.time() if now is None else now
    assignment_row = session.get(Record, ("guardian_assignment", incident_id))
    followups = session.scalars(select(Record).where(
        Record.namespace == "guardian_follow_up",
        Record.record_id.startswith(incident_id + ":", autoescape=True)
    ).order_by(Record.updated_at.desc()).limit(100)).all()
    notes = [r.body["follow_up"] for r in reversed(followups)]
    assignment = assignment_row.body if assignment_row else None
    if assignment:
        assignment = {**assignment, "overdue": body.get("status") == "open" and _aware(assignment["due_at"]).timestamp() < now}
    return {**body, "incident_id": incident_id,
            "assignment": assignment,
            "follow_ups": notes}


def register_guardian_incidents(app):
    @app.get("/v1/guardian-incidents")
    def list_guardian_incidents(request: Request, response: Response, principal: Principal = Depends(authenticate)):
        _authorize(principal)
        response.headers["Cache-Control"] = "no-store, private"
        with request.app.state.store.transaction() as s:
            query = select(Record).where(Record.namespace == "guardian_episode")
            if principal.kind == "service":
                query = query.where(Record.product_slug == principal.scopes.get("product_slug", "corporate"))
            rows = s.scalars(query.order_by(Record.updated_at.desc()).limit(200)).all()
            results = []
            for r in rows:
                assignment = s.get(Record, ("guardian_assignment", r.record_id))
                if principal.kind == "service" or principal.role == "founder_ceo" or (assignment and assignment.body.get("owner_role") == principal.role):
                    results.append(guardian_incident_state(s, r.record_id, r.body))
            return {"incidents": results}

    @app.post("/v1/guardian-incidents/{incident_id}/assign")
    def assign(incident_id: str, req: Assignment, request: Request, principal: Principal = Depends(authenticate)):
        _authorize(principal, write=True)
        if req.owner_role not in DEPARTMENTS:
            raise HTTPException(422, "Unknown owner role")
        due_at = _aware(req.due_at)
        st = request.app.state.store
        with st.transaction() as s:
            episode = _episode(s, incident_id, principal, lock=True)
            prior = s.get(Record, ("guardian_assignment", incident_id), with_for_update=True)
            if prior:
                if prior.body.get("owner_role") == req.owner_role and prior.body.get("due_at") == due_at.isoformat():
                    return {"incident_id": incident_id, "assignment": guardian_incident_state(s, incident_id, episode.body)["assignment"]}
                raise HTTPException(409, "Guardian incident already assigned")
            if episode.body.get("status") != "open":
                raise HTTPException(409, "Only open Guardian incidents can be assigned")
            if due_at.timestamp() <= time.time():
                raise HTTPException(422, "due_at must be in the future")
            desired = {"owner_role": req.owner_role, "due_at": due_at.isoformat(), "assigned_at": time.time(),
                       "assigned_by": principal.identity_id, "assigned_by_role": principal.role}
            Store.put(s, "guardian_assignment", incident_id, desired)
            Store.audit(s, principal.identity_id, "guardian_incident.assigned", incident_id,
                        {"owner_role": req.owner_role, "due_at": due_at.isoformat()})
            return {"incident_id": incident_id, "assignment": guardian_incident_state(s, incident_id, episode.body)["assignment"]}

    @app.post("/v1/guardian-incidents/{incident_id}/follow-ups", status_code=201)
    def follow_up(incident_id: str, req: FollowUp, request: Request, principal: Principal = Depends(authenticate)):
        _authorize(principal, write=True)
        st = request.app.state.store
        key = incident_id + ":" + hashlib.sha256(req.idempotency_key.encode()).hexdigest()
        note = {"note": req.note, "evidence": req.evidence, "idempotency_key": req.idempotency_key, "created_at": time.time()}
        with st.transaction() as s:
            episode = _episode(s, incident_id, principal, lock=True)
            assignment = s.get(Record, ("guardian_assignment", incident_id), with_for_update=True)
            if not assignment:
                raise HTTPException(409, "Assign the Guardian incident before adding follow-ups")
            row = s.get(Record, ("guardian_follow_up", key), with_for_update=True)
            if row:
                if digest(row.body.get("follow_up")) != digest(note | {"created_at": row.body.get("follow_up", {}).get("created_at")}):
                    raise HTTPException(409, "Idempotency key reused with different content")
                return {"incident_id": incident_id, "follow_up": row.body["follow_up"], "is_duplicate": True}
            Store.put(s, "guardian_follow_up", key, {"incident_id": incident_id, "follow_up": note})
            Store.audit(s, principal.identity_id, "guardian_incident.follow_up", incident_id,
                        {"idempotency_key": req.idempotency_key, "episode_status": episode.body.get("status")})
            return {"incident_id": incident_id, "follow_up": note, "is_duplicate": False}
