"""Which company a message belongs to, by its fixed ID rather than its name.

The company's ID is its ERPNext abbreviation (``ERP_COMPANY_ABBR``, "MCS"). The full name is for people to read, and
its spelling may differ between systems ("Ltd", "Ltd." or "Limited"). A message is for this company when it carries
the ID, or a name that differs from the configured one only in case, punctuation or the "Ltd"/"Limited" spelling.
"""
from __future__ import annotations

import os
import re

DEFAULT_ABBR = "MCS"
# The name MCS-OS has always sent to MCS-ERP and Pulzz. Their deployed versions compare it exactly, so it stays the
# default until all three match on the ID; changing it changes nothing anyone sees (MCS-ERP files documents under
# the Company record found by the ID).
LEGACY_NAME = "Multimedia Cloud Solutions Ltd."


def company_id() -> str:
    return os.environ.get("ERP_COMPANY_ABBR", DEFAULT_ABBR).strip() or DEFAULT_ABBR


def company_name() -> str:
    return os.environ.get("ERP_COMPANY", LEGACY_NAME)


def normalise(name) -> str:
    words = re.sub(r"[^\w]+", " ", str(name or "").casefold()).split()
    return " ".join("limited" if word == "ltd" else word for word in words)


def same_company(value, abbr: str, *names) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if abbr and value.strip().casefold() == abbr.strip().casefold():
        return True
    wanted = normalise(value)
    return bool(wanted) and any(wanted == normalise(name) for name in names if name)
