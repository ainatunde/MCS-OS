# MCS-OS & MCS-ERP Deployment Guide

End-to-end automated deployment of **MCS-OS** (Corporate Control Plane) and **MCS-ERP** (ERPNext v15 Stack) to your Contabo VPS alongside **Pulzz** and **Coolify**, utilizing your existing Cloudflare Tunnel (`tvinsights-coolify`) and the domain `mcsolutions.stream`.

---

## 1. Architecture & Safeguards

```
                         Cloudflare Tunnel (cloudflared)
                                     │
           ┌─────────────────────────┼─────────────────────────┐
           ▼                         ▼                         ▼
      Pulzz (Active)            MCS-OS (New)              MCS-ERP (New)
    pulzz.stream              os.mcsolutions.stream     erp.mcsolutions.stream
    Port: 8000                Port: 8090 (Host)         Port: 8080 (Host)
    (Docker: web)             (Docker: control-api)     (Docker: frontend)
                                     │                         │
                                     └──────── (API Sync) ─────┘
                                        (over coolify network)
```

* **RAM Protection**: Automatically allocates a 4 GB swapfile if missing, preventing the Contabo VPS OOM killer from firing.
* **Service Isolation**: Reuses Cloudflare Tunnel ingress rules to route `os.mcsolutions.stream` and `erp.mcsolutions.stream` directly to Traefik on port 80 without disrupting Pulzz.
* **Zero Port Collisions**: Binds MCS-OS to internal host port `8090` and ERPNext to `8080`, completely avoiding port `8000` (used by Coolify).
* **Automated Daily Backups**: Installs a daily cron job at `/opt/mcs/backup.sh` backing up both ERPNext (`bench backup --with-files`) and PostgreSQL (`pg_dump`) to `/opt/mcs/backups/`.

---

## 2. Prerequisites

1. Ensure `mcsolutions.stream` is active in your Cloudflare account.
2. In Cloudflare, create an API Token with permissions:
   * **Zone > DNS > Edit**
   * **Account > Cloudflare Tunnel > Edit**
3. Ensure your local machine has SSH access to the Contabo VPS.

---

## 3. Quickstart Deployment

### Step 1: Create your Secrets File
Copy the example secrets file:

```powershell
Copy-Item .\deploy\mcs-deploy.secrets.env.example .\deploy\mcs-deploy.secrets.env
```

Open `.\deploy\mcs-deploy.secrets.env` and fill in:
* `VPS_IP` — Your Contabo server IP
* `CF_API_TOKEN` — Cloudflare API token
* `CF_ACCOUNT_ID` — Cloudflare Account ID
* `GITHUB_TOKEN` — GitHub Personal Access Token (for adding read deploy keys)

*(Note: Passwords and tokens left blank will be **automatically generated and saved** into this file for your records).*

You also have to fill in these values yourself. The runner stops before it touches the server if any is missing:
* `MCS_ROLE_BINDINGS` — who may sign in to the OS and with which role, as one line of JSON, for example `{"owner@example.com":"founder_ceo"}`. Use each person's ERPNext User ID (usually their email); roles are founder_ceo, coo, cto, cfo, commercial and support
* `ERPNEXT_API_KEY` and `ERPNEXT_API_SECRET` — the API key of a restricted ERPNext integration user (see section 4)
* `ERP_COMPANY` — the company name exactly as it is written in ERPNext; Pulzz receives the same value
* `MCS_SMTP_HOST`, `MCS_SMTP_USER`, `MCS_SMTP_PASSWORD` and `MCS_BRIEFING_TO` — the mailbox the morning briefing is sent from and the address it goes to

These are generated for you when left blank and must never be changed by hand on only one side:
* `MCS_PULZZ_SERVICE_TOKEN`, `MCS_PULZZ_RECEIPT_TOKEN`, `MCS_PULZZ_SIGNING_SECRET` — the three values Pulzz and the OS share. Pulzz receives them as `MCS_OS_SERVICE_TOKEN`, `MCS_OS_RECEIPT_TOKEN` and `MCS_OS_SIGNING_SECRET`
* `MCS_ERP_GATEWAY_TOKEN`, `MCS_ERP_SIGNING_SECRET` — how the OS worker authenticates to the ERP gateway
* `MCS_ERP_GATEWAY_DB_PASSWORD`, `MCS_ERP_GATEWAY_MIGRATION_PASSWORD` — the gateway journal's two database logins
* `MCS_SESSION_ENCRYPTION_KEY` — encrypts operator sessions

### Step 2: Execute Deployment

Run the PowerShell runner from your local machine:

```powershell
cd c:\Users\aina_\.gemini\antigravity\scratch\mcs-os
.\deploy\deploy-mcs.ps1
```

The script will:
1. Verify SSH connectivity to your Contabo VPS.
2. Ensure swap is active on the host.
3. Fetch your existing `tvinsights-coolify` Cloudflare Tunnel and append ingress rules for `os.mcsolutions.stream` and `erp.mcsolutions.stream`.
4. Upsert DNS CNAME records in `mcsolutions.stream`.
5. Build the ERP gateway image from a pinned MCS-ERP commit (`deploy/server/build-erp-gateway.sh`).
6. Connect to Coolify API, create the **MCS** project, set every value the OS compose file requires, and deploy `mcs-os` and `mcs-erp`.
7. Copy the three shared Pulzz values into the Pulzz app (`PULZZ_APP_UUID`). Pulzz is not redeployed: redeploy it yourself so it picks them up.
8. Run the Day-1 ERPNext site initialization (`bench new-site erp.mcsolutions.stream`).
9. Install automated daily backup crons.
10. Validate public HTTPS health checks.

On every deploy of `mcs-os`, these one-shot services run before the long-running ones start:
* `migrate` — applies the OS schema, then provisions operator roles and the Pulzz service identity (`services.control.setup migrate` and `provision`). `control-api` waits for it to succeed.
* `erp-gateway-db` — creates the `erp_gateway` database and its two logins in the OS Postgres. It is safe to run again and never prints the passwords.
* `erp-gateway-migrate` — installs the gateway journal tables with the migration login. `erp-gateway` then runs with a login that can read, add and update rows but cannot delete them or change tables.

The nightly backup also dumps the `erp_gateway` database.

---

## 4. Post-Deployment: ERP Setup & Bootstrap

Once the deployment completes:

1. **Access ERPNext**: Open `https://erp.mcsolutions.stream` in your browser.
2. **Log In**: Use username `Administrator` and the `ADMIN_PASSWORD` stored in your `mcs-deploy.secrets.env`.
3. **Setup Wizard**: Complete the 1-minute wizard:
   * Country: **Nigeria**
   * Currency: **NGN**
   * Company: **Multimedia Cloud Solutions Ltd** (Abbr: **MCS**)
4. **Generate API Key for MCS-OS**:
   * Navigate to: **Settings > My Settings > API Access**.
   * Click **Generate Keys**.
   * Copy the `API Key` and `API Secret`.
5. **Run the Financial/Cost-Center Bootstrap**:
   From `MCS-ERP-review`:
   ```bash
   export ERPNEXT_URL=https://erp.mcsolutions.stream
   export ERPNEXT_API_KEY="<your-key>"
   export ERPNEXT_API_SECRET="<your-secret>"
   python bootstrap/bootstrap.py
   ```
6. **Save Keys to MCS-OS**:
   Put `ERPNEXT_API_KEY` and `ERPNEXT_API_SECRET` in `mcs-deploy.secrets.env`, set `ERP_COMPANY` to the company name exactly as typed in the wizard, and run `deploy-mcs.ps1` again. Editing them only in Coolify is overwritten by the next run.

   On a brand-new server ERPNext does not exist yet, so these keys can't be filled in before the first run. Deploy ERPNext first (it is the `mcs-erp` app), finish steps 1 to 5, then run the full deploy.

## 5. Continuous Deployment

The OS application in Coolify (`ddurgt39q2ypwz6761bdypib`) deploys `main` at `HEAD`. A merge to `main` deploys by itself:

- GitHub repository webhook (push events) to `https://coolify.pulzz.stream/webhooks/source/github/events/manual`. Its secret is the application's `manual_webhook_secret_github` in Coolify; change both together.
- Without that webhook Coolify never hears about a push, even with auto-deploy switched on. Deploy by hand with `POST /api/v1/deploy?uuid=ddurgt39q2ypwz6761bdypib`.
- "Include source commit in build" is on, so `/healthz` reports the deployed commit. Check it after a deploy.
- The ERP gateway is not built by Coolify: it runs the pinned image `MCS_ERP_GATEWAY_IMAGE`, built on the host from an MCS-ERP commit. Change `MCS_ERP_GATEWAY_IMAGE` and `MCS_ERP_SOURCE_COMMIT` together, then deploy.
