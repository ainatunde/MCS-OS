<#
.SYNOPSIS
  Orchestrates the deployment of MCS-OS and MCS-ERP to the Contabo VPS running Coolify.
.DESCRIPTION
  - Validates secrets in mcs-deploy.secrets.env
  - Generates secure random credentials if left empty and persists them back
  - Establishes SSH connection to the server
  - Uploads provision-mcs.sh and environment payload
  - Runs idempotent server-side provisioning (Cloudflare ingress, Coolify projects, Frappe site creation)
.EXAMPLE
  .\deploy\deploy-mcs.ps1 -SecretsFile .\deploy\mcs-deploy.secrets.env
#>
[CmdletBinding()]
param(
  [string] $SecretsFile,
  [string] $SshKey = "$env:USERPROFILE\.ssh\tvinsights_vps",
  [string] $Python = "python",
  [string] $GithubRepoOS = "ainatunde/MCS-OS",
  [string] $GithubRepoERP = "ainatunde/MCS-ERP",
  [string] $GitBranch = "main"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $here) { $here = (Get-Location).Path }
$utf8 = New-Object System.Text.UTF8Encoding($false)

if (-not $SecretsFile) {
  $candidate = Join-Path $here "mcs-deploy.secrets.env"
  if (Test-Path $candidate) {
    $SecretsFile = $candidate
  } else {
    $SecretsFile = ".\mcs-deploy.secrets.env"
  }
}

if (-not (Test-Path $SecretsFile)) {
  throw "Secrets file not found: $SecretsFile. Copy mcs-deploy.secrets.env.example to $SecretsFile and fill in credentials."
}

function Read-EnvFile([string]$path) {
  $map = [ordered]@{}
  foreach ($line in [IO.File]::ReadAllLines($path)) {
    if ($line -match '^\s*([A-Z0-9_]+)\s*=(.*)$') { $map[$Matches[1]] = $Matches[2].Trim() }
  }
  $map
}

function New-Secret([int]$bytes = 24) {
  $b = New-Object byte[] $bytes
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  ($b | ForEach-Object { $_.ToString("x2") }) -join ""
}

function New-FernetKey {
  # Fernet key: 32 random bytes, URL-safe base64 with padding (what Fernet.generate_key() returns).
  $b = New-Object byte[] 32
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  [Convert]::ToBase64String($b).Replace('+', '-').Replace('/', '_')
}

function Set-EnvValue([string]$path, [string]$key, [string]$value) {
  $text = [IO.File]::ReadAllText($path)
  if ($text -match "(?m)^$key=.*$") {
    $text = [regex]::Replace($text, "(?m)^$key=.*$", "$key=$value")
  } else {
    $text += "`n$key=$value`n"
  }
  [IO.File]::WriteAllText($path, $text, $utf8)
}

$cfg = Read-EnvFile $SecretsFile

# Validate required variables
$requiredKeys = @(
  "VPS_IP", "CF_API_TOKEN", "CF_ACCOUNT_ID", "CF_ZONE_DOMAIN",
  "OS_HOSTNAME", "ERP_HOSTNAME", "GITHUB_TOKEN"
)
foreach ($k in $requiredKeys) {
  if (-not $cfg[$k]) { throw "Missing mandatory key '$k' in $SecretsFile" }
}

# Auto-generate any blank passwords/tokens and persist back to the secrets file
if (-not $cfg.POSTGRES_PASSWORD) {
  $cfg.POSTGRES_PASSWORD = New-Secret 20
  Set-EnvValue $SecretsFile "POSTGRES_PASSWORD" $cfg.POSTGRES_PASSWORD
}
if (-not $cfg.DB_ROOT_PASSWORD) {
  $cfg.DB_ROOT_PASSWORD = New-Secret 20
  Set-EnvValue $SecretsFile "DB_ROOT_PASSWORD" $cfg.DB_ROOT_PASSWORD
}
if (-not $cfg.ADMIN_PASSWORD) {
  $cfg.ADMIN_PASSWORD = "Adm-" + (New-Secret 12) + "-X9!"
  Set-EnvValue $SecretsFile "ADMIN_PASSWORD" $cfg.ADMIN_PASSWORD
}
if (-not $cfg.MCS_CONTROL_API_TOKEN) {
  $cfg.MCS_CONTROL_API_TOKEN = New-Secret 32
  Set-EnvValue $SecretsFile "MCS_CONTROL_API_TOKEN" $cfg.MCS_CONTROL_API_TOKEN
}
if (-not $cfg.MCS_WEBHOOK_SECRET) {
  $cfg.MCS_WEBHOOK_SECRET = New-Secret 32
  Set-EnvValue $SecretsFile "MCS_WEBHOOK_SECRET" $cfg.MCS_WEBHOOK_SECRET
}
if (-not $cfg.MCS_SESSION_ENCRYPTION_KEY) {
  $cfg.MCS_SESSION_ENCRYPTION_KEY = New-FernetKey
  Set-EnvValue $SecretsFile "MCS_SESSION_ENCRYPTION_KEY" $cfg.MCS_SESSION_ENCRYPTION_KEY
}
# Service credentials: 64 hex characters each. The three MCS_PULZZ_* values are the shared Pulzz <-> OS link.
foreach ($k in @("MCS_PULZZ_SERVICE_TOKEN", "MCS_PULZZ_RECEIPT_TOKEN", "MCS_PULZZ_SIGNING_SECRET",
                 "MCS_ERP_GATEWAY_TOKEN", "MCS_ERP_SIGNING_SECRET")) {
  if (-not $cfg[$k]) {
    $cfg[$k] = New-Secret 32
    Set-EnvValue $SecretsFile $k $cfg[$k]
  }
}
# ERP gateway journal logins: hex only, because they are placed inside a database URL.
foreach ($k in @("MCS_ERP_GATEWAY_DB_PASSWORD", "MCS_ERP_GATEWAY_MIGRATION_PASSWORD")) {
  if (-not $cfg[$k]) {
    $cfg[$k] = New-Secret 20
    Set-EnvValue $SecretsFile $k $cfg[$k]
  }
}
if (-not $cfg.ERP_COMPANY) { $cfg.ERP_COMPANY = "Multimedia Cloud Solutions Ltd." }
if (-not $cfg.MCS_SMTP_PORT) { $cfg.MCS_SMTP_PORT = "587" }
if (-not $cfg.MCS_SMTP_FROM) { $cfg.MCS_SMTP_FROM = "MCS Operations <erp@mcsolutions.ng>" }
if (-not $cfg.MCS_INVOICE_AUTO_POST_LIMIT_NGN) { $cfg.MCS_INVOICE_AUTO_POST_LIMIT_NGN = "0" }

# Values only the owner can supply. MCS-OS will not start without them, so stop before touching the server.
$ownerKeys = @("MCS_ROLE_BINDINGS", "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET",
               "MCS_SMTP_HOST", "MCS_SMTP_USER", "MCS_SMTP_PASSWORD", "MCS_BRIEFING_TO")
$missing = @($ownerKeys | Where-Object { -not $cfg[$_] })
if ($missing.Count -gt 0) {
  throw "Fill in these values in $SecretsFile before deploying: $($missing -join ', ')"
}
try {
  $bindings = $cfg.MCS_ROLE_BINDINGS | ConvertFrom-Json
  if (-not $bindings -or @($bindings.PSObject.Properties).Count -eq 0) { throw "empty" }
} catch {
  throw "MCS_ROLE_BINDINGS must be a JSON object such as {""owner@example.com"":""founder_ceo""} (no surrounding quotes)."
}
# Same list as DEPARTMENTS in services/control/security.py: an unknown role stops the migrate step on the server.
$knownRoles = @("founder_ceo", "coo", "cto", "cfo", "commercial", "support")
$badRoles = @($bindings.PSObject.Properties | Where-Object { $knownRoles -notcontains $_.Value } | ForEach-Object { $_.Name })
if ($badRoles.Count -gt 0) {
  throw "MCS_ROLE_BINDINGS gives an unknown role to: $($badRoles -join ', '). Use one of: $($knownRoles -join ', ')."
}

$user = if ($cfg.VPS_SSH_USER) { $cfg.VPS_SSH_USER } else { "root" }
$port = if ($cfg.VPS_SSH_PORT) { $cfg.VPS_SSH_PORT } else { "22" }
$target = "$user@$($cfg.VPS_IP)"
$knownHosts = "$env:USERPROFILE\.ssh\tvinsights_known_hosts"
$sshOpts = @("-i", $SshKey, "-p", $port, "-o", "StrictHostKeyChecking=accept-new",
             "-o", "UserKnownHostsFile=$knownHosts", "-o", "BatchMode=yes",
             "-o", "ServerAliveInterval=30", "-o", "ConnectTimeout=20")

Write-Host "==> Verifying SSH connectivity to $target..." -ForegroundColor Cyan
$ErrorActionPreference = "Continue"
& ssh @sshOpts $target "true" 2>$null
if ($LASTEXITCODE -ne 0) {
  Write-Host "Key login failed. Attempting SSH key bootstrap with root password..." -ForegroundColor Yellow
  if (-not $cfg.VPS_ROOT_PASSWORD) { throw "Key login failed and VPS_ROOT_PASSWORD is empty." }
  $env:VPS_IP = $cfg.VPS_IP; $env:VPS_SSH_PORT = $port; $env:VPS_SSH_USER = $user; $env:VPS_ROOT_PASSWORD = $cfg.VPS_ROOT_PASSWORD
  try {
    & $Python "$here\bootstrap_ssh_key.py" "$SshKey.pub"
    if ($LASTEXITCODE -ne 0) { throw "key bootstrap failed" }
  } finally {
    Remove-Item Env:VPS_ROOT_PASSWORD -ErrorAction SilentlyContinue
  }
  & ssh @sshOpts $target "true"
  if ($LASTEXITCODE -ne 0) { throw "Key login still failing after bootstrap" }
}
$ErrorActionPreference = "Stop"
Write-Host "SSH connection OK." -ForegroundColor Green

Write-Host "==> Preparing provisioning bundle..." -ForegroundColor Cyan
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("mcs-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null

try {
  $provisionScript = [IO.File]::ReadAllText("$here\server\provision-mcs.sh") -replace "`r`n", "`n"
  [IO.File]::WriteAllText("$tmp\provision-mcs.sh", $provisionScript, $utf8)
  $gatewayScript = [IO.File]::ReadAllText("$here\server\build-erp-gateway.sh") -replace "`r`n", "`n"
  [IO.File]::WriteAllText("$tmp\build-erp-gateway.sh", $gatewayScript, $utf8)

  $keysToExport = @(
    "CF_API_TOKEN", "CF_ACCOUNT_ID", "CF_ZONE_DOMAIN", "TUNNEL_NAME",
    "OS_HOSTNAME", "ERP_HOSTNAME", "COOLIFY_HOSTNAME", "COOLIFY_ADMIN_EMAIL",
    "COOLIFY_ADMIN_PASSWORD", "GITHUB_TOKEN", "POSTGRES_PASSWORD", "DB_ROOT_PASSWORD",
    "ADMIN_PASSWORD", "MCS_CONTROL_API_TOKEN", "MCS_WEBHOOK_SECRET",
    "FRAPPE_WORKERS", "DB_BUFFER_POOL",
    "MCS_ROLE_BINDINGS", "MCS_SESSION_ENCRYPTION_KEY",
    "MCS_PULZZ_SERVICE_TOKEN", "MCS_PULZZ_RECEIPT_TOKEN", "MCS_PULZZ_SIGNING_SECRET", "PULZZ_HOSTNAME", "PULZZ_APP_UUID",
    "MCS_ERP_GATEWAY_TOKEN", "MCS_ERP_SIGNING_SECRET", "MCS_ERP_GATEWAY_DB_PASSWORD",
    "MCS_ERP_GATEWAY_MIGRATION_PASSWORD", "MCS_ERP_GATEWAY_COMMIT",
    "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET", "ERP_COMPANY",
    "MCS_SMTP_HOST", "MCS_SMTP_PORT", "MCS_SMTP_USER", "MCS_SMTP_PASSWORD", "MCS_SMTP_FROM", "MCS_BRIEFING_TO",
    "MCS_INVOICE_AUTO_POST_LIMIT_NGN", "MCS_ERP_POSTING_POLICY_JSON"
  )

  $lines = foreach ($k in $keysToExport) {
    "$k='" + ([string]$cfg[$k]).Replace("'", "'\''") + "'"
  }
  $lines += "GITHUB_REPO_OS='$GithubRepoOS'"
  $lines += "GITHUB_REPO_ERP='$GithubRepoERP'"
  $lines += "GIT_BRANCH='$GitBranch'"
  $lines += "VPS_SSH_PORT='$port'"

  [IO.File]::WriteAllText("$tmp\mcs-deploy.env", (($lines -join "`n") + "`n"), $utf8)

  Write-Host "==> Uploading files to server..." -ForegroundColor Cyan
  & scp -i $sshOpts[1] -P $port -o "UserKnownHostsFile=$knownHosts" -o BatchMode=yes `
    "$tmp\provision-mcs.sh" "$tmp\build-erp-gateway.sh" "$tmp\mcs-deploy.env" "${target}:/root/"
  if ($LASTEXITCODE -ne 0) { throw "SCP upload failed." }
}
finally {
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

Write-Host "==> Executing provisioning on $target..." -ForegroundColor Cyan
$sudo = if ($user -eq "root") { "" } else { "sudo -n " }

& ssh @sshOpts $target "chmod 700 /root/provision-mcs.sh /root/build-erp-gateway.sh; chmod 600 /root/mcs-deploy.env; ${sudo}/bin/bash /root/provision-mcs.sh /root/mcs-deploy.env; rc=`$?; shred -u /root/mcs-deploy.env 2>/dev/null || rm -f /root/mcs-deploy.env; exit `$rc"

$rc = $LASTEXITCODE
if ($rc -ne 0) {
  throw "Provisioning failed with exit code $rc. Inspect remote logs above."
}

Write-Host "`n========================================================" -ForegroundColor Green
Write-Host "  MCS DEPLOYMENT COMPLETE" -ForegroundColor Green
Write-Host "  MCS-OS:  https://$($cfg.OS_HOSTNAME)" -ForegroundColor Green
Write-Host "  MCS-ERP: https://$($cfg.ERP_HOSTNAME) (Administrator)" -ForegroundColor Green
Write-Host "========================================================" -ForegroundColor Green
