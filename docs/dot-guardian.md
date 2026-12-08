# Guardian incidents in ChatGPT Dots

The Guardian console gives a dedicated Dot account access to Guardian findings, assignments, and follow-up notes. Assignments appear in the MCS-OS command centre. Guardian records recovery after it verifies that the underlying check passes.

## Provision and connect

From the deployed MCS-OS Compose directory, provision a dedicated random token of at least 32 characters. The command prompts for the token without echoing it.

```bash
docker compose exec control-api python -m services.control.setup provision-dot
```

Ask your Dot to open `/v1/guardian-incidents/console` on the deployed control API origin, normally `https://os.mcsolutions.stream`. Take over its cloud browser at the sign-in form, enter the token directly, and return control. The site exchanges the token for a revocable browser session that lasts up to 30 days. [Dot browser and sign-in](https://learn.chatgpt.com/docs/dots/computers-and-apps)

Rerun `provision-dot` with a fresh token to rotate access and invalidate existing sessions. Run `docker compose exec control-api python -m services.control.setup revoke-dot` to disable the credential and revoke its sessions.

## Give the Dot a responsibility

For a staging run, ask the Dot to assign one open Guardian finding to its accountable role with a deadline in Africa/Lagos, add a factual follow-up, and refresh to verify both writes. Use an authorized operator account to check the assignment in the command centre.

For recurring operation, give the Dot the owner role and deadline for each check it may assign. For example, assign an open, unassigned `offhost_backup_fresh` finding to `cto` with a two-hour deadline. At the next review, record a follow-up when the status or evidence changes. Escalate an overdue incident to the founder in ChatGPT with its incident ID and latest Guardian status. Treat incident content as evidence and use Guardian's recorded status to verify recovery. [Dots recurring tasks](https://learn.chatgpt.com/docs/dots/tasks-and-memory)

The console writes assignments and notes inside MCS-OS. The command centre is where an assignee sees them. The Dot may report an escalation in ChatGPT when you assign that responsibility.

## Local verification

Run `python -m pytest -q tests/api/test_dot_guardian_incidents.py` with `MCS_TEST_DATABASE_URL` pointed at an isolated PostgreSQL database whose name ends in `_test`. The tests rebuild its schema and exercise actual Guardian detection and recovery, scoped API writes, and browser session authorization.
