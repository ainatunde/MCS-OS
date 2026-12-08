"""Persistent control-plane failure detection and bounded pre-dispatch repair."""
import json
import logging
import os
import time
import uuid
import httpx
from sqlalchemy import select
from services.control.store import Action, Event, Record, Store, configured_store
from services.control.security import signed_headers


def observe_dependencies(store, client=None):
    """Bounded authenticated observations, including when the work queue is idle."""
    owned = client is None
    client = client or httpx.Client(timeout=5, follow_redirects=False)
    try:
        for name in ("erp", "pulzz"):
            good = False
            reachable = False
            try:
                if name == "erp":
                    url = os.environ["MCS_ERP_GATEWAY_URL"].rstrip("/") + "/ready"
                    headers = {"Authorization": "Bearer " + os.environ["MCS_ERP_GATEWAY_TOKEN"]}
                else:
                    url = os.environ["PULZZ_URL"].rstrip("/") + "/api/integrations/mcs-os/health"
                    headers = signed_headers(os.environ["MCS_PULZZ_RECEIPT_TOKEN"], os.environ["MCS_PULZZ_SIGNING_SECRET"], {})
                response = client.get(url, headers=headers)
                status = response.json().get("status")
                reachable = response.status_code in {200, 503} and status in {"healthy", "degraded"}
                good = response.status_code == 200 and status == "healthy"
            except (KeyError, RuntimeError, ValueError, httpx.HTTPError):
                pass
            with store.transaction() as s:
                store.put(s, "dependency", name, {"healthy": good, "reachable": reachable, "observed_at": time.time()})
        # ERPNext's own operations (scheduler, background jobs, outgoing email), through the gateway.
        ops = {"healthy": False, "reachable": False}
        try:
            response = client.get(os.environ["MCS_ERP_GATEWAY_URL"].rstrip("/") + "/v1/erp-health",
                                  headers={"Authorization": "Bearer " + os.environ["MCS_ERP_GATEWAY_TOKEN"]})
            body = response.json()
            if response.status_code == 200 and isinstance(body, dict):
                ops = {k: body.get(k) for k in ("scheduler_last_run_minutes", "jobs_failed_24h", "email_errors_24h",
                                                "email_stuck", "errors_24h")}
                ops.update(reachable=True, healthy=body.get("status") == "healthy")
        except (KeyError, ValueError, httpx.HTTPError):
            pass
        with store.transaction() as s:
            store.put(s, "dependency", "erp_ops", {**ops, "observed_at": time.time()})
    finally:
        if owned:
            client.close()


BACKUP_MAX_AGE = 26 * 3600


def backup_fresh(path, now):
    """True when the host backup job (deploy/backup) last shipped an off-host copy within BACKUP_MAX_AGE."""
    try:
        with open(path, encoding="utf-8") as handle:
            status = json.load(handle)
        return now - float(status["last_success_at"]) < BACKUP_MAX_AGE
    except (OSError, ValueError, KeyError, TypeError):
        return False


def inspect(store, now=None, *, repair=True):
    now = time.time() if now is None else now
    checks = {}
    with store.transaction() as s:
        beat = s.get(Record, ("heartbeat", "integration-worker"))
        checks["integration_worker_heartbeat"] = bool(beat and now - beat.updated_at < 120)
        guardian = s.get(Record, ("heartbeat", "integration-guardian"))
        checks["integration_guardian_heartbeat"] = repair or bool(guardian and now - guardian.updated_at < 120)
        checks["integration_queue_lag"] = not bool(s.scalar(select(Event.event_id).where(Event.status == "received", Event.received_at < now - 300).limit(1)))
        checks["integration_unknown_outcomes"] = not bool(s.scalar(select(Action.action_id).where(Action.reconcile_only.is_(True), Action.unknown_since < now - 300).limit(1)))
        checks["pulzz_erp_receipt_delivery"] = not bool(s.scalar(select(Action.action_id).where(Action.callback_state.in_(["pending", "sending"]), Action.created_at < now - 600).limit(1)))
        checks["integration_quarantine"] = not bool(s.scalar(select(Event.event_id).where(Event.status.in_(["quarantined", "blocked"])).limit(1)))
        checks["integration_action_failures"] = not bool(s.scalar(select(Action.action_id).where(Action.status.in_(["blocked", "rejected", "failed"])).limit(1)))
        checks["integration_action_lag"] = not bool(s.scalar(select(Action.action_id).where(Action.status == "ready", Action.created_at < now - 300).limit(1)))
        for name, prefix in (("integration_reconciliation_integrity", "reconciliation:"),
                             ("integration_source_withdrawals", "financial-source-withdrawn:")):
            checks[name] = not any(row.body.get("status") == "open" for row in s.scalars(
                select(Record).where(Record.namespace == "incident", Record.record_id.startswith(prefix))))
        if os.getenv("MCS_OS_ENV", "development") != "development":
            for name in ("erp", "pulzz"):
                row = s.get(Record, ("dependency", name))
                checks[name + "_authenticated_connectivity"] = bool(row and row.body.get("reachable") and now - row.updated_at < 120)
                checks[name + "_workflow_consistency"] = bool(row and row.body.get("healthy") and now - row.updated_at < 120)
            checks["offhost_backup_fresh"] = backup_fresh(os.getenv("MCS_BACKUP_STATUS_FILE", "/var/lib/mcs-backup/status.json"), now)
            from services.control.briefing import briefing_current
            checks["morning_briefing_sent"] = briefing_current(store, now)
            ops = s.get(Record, ("dependency", "erp_ops"))
            checks["erp_operations"] = bool(ops and ops.body.get("healthy") and now - ops.updated_at < 120)
        if not repair:
            return {"status": "healthy" if all(checks.values()) else "degraded", "checks": checks, "observed_at": now}
        # Only unsent work is safely reclaimable without a provider lookup.
        for row in s.scalars(select(Action).where(Action.status == "leased", Action.lease_until < now).with_for_update(skip_locked=True)):
            row.status, row.lease_owner = ("outcome_unknown" if row.reconcile_only else "ready"), None
            store.audit(s, "guardian", "repair.unsent_lease_reclaimed", row.action_id)
        for name, good in checks.items():
            # Serialize Guardian inspections per check. Updates to an existing
            # episode also take the lock used by assignment and follow-up writes.
            row = s.get(Record, ("incident", name), with_for_update=True)
            if not good:
                # A Guardian episode is immutable in identity: recovery ends it, and a
                # later failure starts a new occurrence with its own assignment audit.
                occurrence = row.body.get("occurrence_id") if row and row.body.get("status") == "open" else None
                if not occurrence:
                    occurrence = str(uuid.uuid4())
                body = {"check": name, "occurrence_id": occurrence, "status": "open", "severity": "high",
                        "detected_at": row.body.get("detected_at", now) if row and row.body.get("status") == "open" else now,
                        "last_checked_at": now,
                        "remediation": "Verify configuration, resume worker or reconcile provider outcome; never blindly replay ambiguous effects"}
                store.put(s, "incident", name, body)
                episode_key = name + ":" + occurrence
                s.get(Record, ("guardian_episode", episode_key), with_for_update=True)
                store.put(s, "guardian_episode", episode_key, body)
            elif row and row.body.get("status") == "open":
                row.body = {**row.body, "status": "resolved", "resolved_at": now, "rechecked": True}
                row.updated_at = now
                occurrence = row.body.get("occurrence_id")
                if occurrence:
                    episode_key = name + ":" + occurrence
                    s.get(Record, ("guardian_episode", episode_key), with_for_update=True)
                    store.put(s, "guardian_episode", episode_key, row.body)
        store.put(s, "heartbeat", "integration-guardian", {"at": now, "checks": checks})
    return {"status": "healthy" if all(checks.values()) else "degraded", "checks": checks, "observed_at": now}


def main():
    store = configured_store()
    while True:
        try:
            observe_dependencies(store)
            inspect(store)
        except Exception:
            logging.exception("Guardian inspection failed")
        time.sleep(30)


if __name__ == "__main__":
    main()
