"""The deploy tooling and docker-compose.yml must agree, or Coolify refuses to start the stack."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_TEXT = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load(COMPOSE_TEXT)
PROVISION = (ROOT / "deploy" / "server" / "provision-mcs.sh").read_text(encoding="utf-8")
DEPLOY_PS1 = (ROOT / "deploy" / "deploy-mcs.ps1").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
SECRETS_EXAMPLE = (ROOT / "deploy" / "mcs-deploy.secrets.env.example").read_text(encoding="utf-8")


def required_compose_variables():
    return set(re.findall(r"\$\{([A-Z0-9_]+):\?", COMPOSE_TEXT))


def coolify_env_keys():
    block = PROVISION.split("ENV_OS_JSON=$(jq -nc", 1)[1].split("} | to_entries", 1)[0]
    return set(re.findall(r"^\s+([A-Z0-9_]+):", block, flags=re.M))


def test_every_required_compose_variable_is_set_by_the_deploy():
    missing = required_compose_variables() - coolify_env_keys()
    assert not missing, f"provision-mcs.sh never sets: {sorted(missing)}"


def test_every_required_compose_variable_is_documented():
    documented = set(re.findall(r"^([A-Z0-9_]+)=", ENV_EXAMPLE, flags=re.M))
    missing = required_compose_variables() - documented
    assert not missing, f".env.example lacks: {sorted(missing)}"


def test_deploy_runner_exports_every_owner_and_generated_value():
    exported = set(re.findall(r'"([A-Z0-9_]+)"', DEPLOY_PS1.split("$keysToExport = @(", 1)[1].split(")", 1)[0]))
    secrets_file = set(re.findall(r"^([A-Z0-9_]+)=", SECRETS_EXAMPLE, flags=re.M))
    needed = coolify_env_keys() - {
        # derived on the server from other values or fixed there
        "MCS_OS_ENV", "MCS_OS_AUTH_REQUIRED", "MCS_CORS_ORIGINS", "DATABASE_URL", "POSTGRES_USER", "POSTGRES_DB",
        "ERPNEXT_URL", "HTTP_BIND", "HTTP_PORT", "FRONTEND_PORT", "NEXT_PUBLIC_API_URL", "PULZZ_URL",
        "MCS_ERP_GATEWAY_IMAGE", "MCS_ERP_SOURCE_COMMIT",
    }
    assert not needed - exported, f"deploy-mcs.ps1 does not send: {sorted(needed - exported)}"
    assert not needed - secrets_file, f"secrets example lacks: {sorted(needed - secrets_file)}"


def test_pulzz_service_token_reaches_the_identity_step():
    control_env = COMPOSE["x-control-env"]
    assert "MCS_PULZZ_SERVICE_TOKEN" in control_env
    assert COMPOSE["services"]["migrate"]["environment"] == control_env


def test_api_starts_only_after_migration_and_identity_provisioning():
    migrate = COMPOSE["services"]["migrate"]
    assert "setup migrate" in " ".join(migrate["command"]) and "setup provision" in " ".join(migrate["command"])
    assert COMPOSE["services"]["control-api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"


def test_gateway_uses_runtime_login_after_its_journal_is_installed():
    services = COMPOSE["services"]
    gateway, migrate = services["erp-gateway"], services["erp-gateway-migrate"]
    assert "erp_gateway_runtime:" in gateway["environment"]["MCS_ERP_DATABASE_URL"]
    assert "erp_gateway_migrator:" in migrate["environment"]["MCS_ERP_DATABASE_URL"]
    assert gateway["depends_on"]["erp-gateway-migrate"]["condition"] == "service_completed_successfully"
    assert migrate["depends_on"]["erp-gateway-db"]["condition"] == "service_completed_successfully"
    assert gateway["image"] == migrate["image"]
    sql = services["erp-gateway-db"]["command"][0]
    assert "GRANT SELECT, INSERT, UPDATE" in sql and "DELETE" not in sql
    assert "PASSWORD %L" in sql and "\\getenv" in sql  # passwords never appear on a command line


def test_deploy_role_check_matches_the_roles_provisioning_accepts():
    from services.control.security import DEPARTMENTS
    shell_roles = set(re.findall(r'"([a-z_]+)"', PROVISION.split('all(.[]; IN(', 1)[1].split("))", 1)[0]))
    ps_roles = set(re.findall(r'"([a-z_]+)"', DEPLOY_PS1.split("$knownRoles = @(", 1)[1].split(")", 1)[0]))
    assert shell_roles == ps_roles == set(DEPARTMENTS)
