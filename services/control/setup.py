"""Explicit schema migration and scoped identity provisioning; never logs secrets."""
import argparse
from getpass import getpass
import hmac
import json
import os

from sqlalchemy import delete

from services.control.security import DEPARTMENTS, GUARDIAN_DOT_ID, GUARDIAN_DOT_ROLE, GUARDIAN_DOT_SCOPE
from services.control.store import Identity, configured_store, token_hash


def provision(store):
    operators = json.loads(os.environ.get("MCS_ROLE_BINDINGS", "{}"))
    with store.transaction() as s:
        for username, role in operators.items():
            if role not in DEPARTMENTS:
                raise RuntimeError("Unknown operator role")
            key = "operator:" + ("Administrator" if username.lower() == "administrator" else username.lower())
            row = s.get(Identity, key)
            if row is None:
                row = Identity(identity_id=key, role=role, kind="operator", scopes={})
                s.add(row)
            row.role, row.enabled = role, True
        token, secret = os.environ.get("MCS_PULZZ_SERVICE_TOKEN", ""), os.environ.get("MCS_PULZZ_SIGNING_SECRET", "")
        if len(token) < 32 or len(secret) < 32:
            raise RuntimeError("Pulzz service credentials must be at least 32 characters")
        row = s.get(Identity, "service:tv-insights")
        if row is None:
            row = Identity(identity_id="service:tv-insights", role="producer", kind="service", scopes={})
            s.add(row)
        row.enabled, row.token_hash = True, token_hash(token)
        row.scopes = {"producer": "tv-insights", "product_slug": "tv-insights", "read_health": True}
        row.secret_env, row.secret_hash = "MCS_PULZZ_SIGNING_SECRET", token_hash(secret)


def provision_dot(store, token: str) -> None:
    if len(token) < 32 or any(not 33 <= ord(char) <= 126 for char in token):
        raise ValueError("Use a Guardian Dot token with at least 32 printable non-space ASCII characters")
    legacy = os.environ.get("MCS_CONTROL_API_TOKEN", "")
    if legacy and hmac.compare_digest(token.encode(), legacy.encode()):
        raise ValueError("Use a dedicated Guardian Dot token")
    with store.transaction() as s:
        row = s.get(Identity, GUARDIAN_DOT_ID, with_for_update=True)
        if row is None:
            row = Identity(identity_id=GUARDIAN_DOT_ID, kind="service", role=GUARDIAN_DOT_ROLE)
            s.add(row)
        row.enabled = True
        row.token_hash = token_hash(token)
        row.scopes = {GUARDIAN_DOT_SCOPE: True}
        s.execute(delete(Identity).where(Identity.parent_id == GUARDIAN_DOT_ID))
        store.audit(s, "setup", "guardian_dot.provisioned", GUARDIAN_DOT_ID)


def revoke_dot(store) -> None:
    with store.transaction() as s:
        row = s.get(Identity, GUARDIAN_DOT_ID, with_for_update=True)
        if row and row.enabled:
            row.enabled = False
            s.execute(delete(Identity).where(Identity.parent_id == GUARDIAN_DOT_ID))
            store.audit(s, "setup", "guardian_dot.revoked", GUARDIAN_DOT_ID)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["migrate", "provision", "provision-dot", "revoke-dot"])
    args = parser.parse_args()
    store = configured_store()
    if args.operation == "migrate":
        store.migrate()
    elif args.operation == "provision":
        provision(store)
    elif args.operation == "provision-dot":
        try:
            provision_dot(store, getpass("Guardian Dot token: "))
        except ValueError as exc:
            parser.error(str(exc))
    else:
        revoke_dot(store)
    print(args.operation + " complete (no credentials logged)")
