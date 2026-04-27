"""Shared role constants and normalization helpers."""

OWNER_ROLE = "owner"
EMPLOYER_ROLE = "employer"
HEATLOAD_ROLE = "heizlast"

VALID_ROLES = {OWNER_ROLE, EMPLOYER_ROLE, HEATLOAD_ROLE}

ROLE_LABELS = {
    OWNER_ROLE: "Owner",
    EMPLOYER_ROLE: "Arbeitgeber",
    HEATLOAD_ROLE: "Heizlastberechnung",
}

ROLE_ALIASES = {
    "owner": OWNER_ROLE,
    "arbeitgeber": EMPLOYER_ROLE,
    "employer": EMPLOYER_ROLE,
    "heizlast": HEATLOAD_ROLE,
    "heizlastberechnung": HEATLOAD_ROLE,
    "heizlast_berechnung": HEATLOAD_ROLE,
    "heatload": HEATLOAD_ROLE,
}


def normalize_role(value: str | None, default: str = EMPLOYER_ROLE) -> str:
    """Map display names and legacy role values to internal role constants."""
    role = str(value or "").strip().lower()
    return ROLE_ALIASES.get(role, default)


def role_label(role: str | None) -> str:
    return ROLE_LABELS.get(normalize_role(role), ROLE_LABELS[EMPLOYER_ROLE])
