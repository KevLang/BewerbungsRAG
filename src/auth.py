from __future__ import annotations

"""Authentication helpers and managed user persistence."""

import json
from dataclasses import dataclass

from werkzeug.security import check_password_hash, generate_password_hash

from src.config import get_settings
from src.database import get_state, set_state
from src.roles import EMPLOYER_ROLE, HEATLOAD_ROLE, OWNER_ROLE, VALID_ROLES, normalize_role


@dataclass(frozen=True)
class AuthUser:
    username: str
    display_name: str
    password_hash: str
    role: str
    managed: bool = False


def _hash_password(raw_password: str | None, raw_hash: str | None) -> str:
    if raw_hash:
        return raw_hash
    if raw_password:
        return generate_password_hash(raw_password)
    raise ValueError("No password configured for authentication.")


def load_users() -> dict[str, AuthUser]:
    settings = get_settings()

    if settings.auth_users_json:
        # Optional fully declarative user bootstrap via environment variable.
        parsed = json.loads(settings.auth_users_json)
        users: dict[str, AuthUser] = {}
        for item in parsed:
            username = item["username"].strip()
            users[username] = AuthUser(
                username=username,
                display_name=item.get("display_name", username).strip(),
                password_hash=_hash_password(item.get("password"), item.get("password_hash")),
                role=normalize_role(item.get("role"), default=OWNER_ROLE),
                managed=False,
            )
        if users:
            return users

    users: dict[str, AuthUser] = {
        settings.auth_username: AuthUser(
            username=settings.auth_username,
            display_name=settings.auth_username,
            password_hash=_hash_password(settings.auth_password, settings.auth_password_hash),
            role=OWNER_ROLE,
            managed=False,
        )
    }

    if settings.employer_username:
        users[settings.employer_username] = AuthUser(
            username=settings.employer_username,
            display_name=settings.employer_username,
            password_hash=_hash_password(settings.employer_password, settings.employer_password_hash),
            role=EMPLOYER_ROLE,
            managed=False,
        )

    if settings.heatload_username:
        users[settings.heatload_username] = AuthUser(
            username=settings.heatload_username,
            display_name=settings.heatload_username,
            password_hash=_hash_password(settings.heatload_password, settings.heatload_password_hash),
            role=HEATLOAD_ROLE,
            managed=False,
        )

    managed_state = get_state("managed_auth_users") or {"users": []}
    for item in managed_state.get("users", []):
        # Managed users are persisted in app_state so small deployments do not
        # need a dedicated user-management table yet.
        username = str(item.get("username") or "").strip()
        password_hash = str(item.get("password_hash") or "").strip()
        if not username or not password_hash:
            continue
        users[username] = AuthUser(
            username=username,
            display_name=str(item.get("display_name") or username).strip(),
            password_hash=password_hash,
            role=normalize_role(item.get("role"), default=EMPLOYER_ROLE),
            managed=True,
        )

    return users


def authenticate(username: str, password: str) -> AuthUser | None:
    users = load_users()
    user = users.get(username.strip())
    if not user:
        return None
    if not check_password_hash(user.password_hash, password):
        return None
    return user


def get_user(username: str | None) -> AuthUser | None:
    if not username:
        return None
    return load_users().get(username)


def serialize_user(user: AuthUser) -> dict:
    return {
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "managed": user.managed,
    }


def list_managed_users() -> list[dict]:
    users = load_users()
    result = []
    for user in sorted(users.values(), key=lambda item: (item.role, item.username.lower())):
        result.append(serialize_user(user))
    return result


def create_managed_user(username: str, password: str, role: str = "employer", display_name: str | None = None) -> dict:
    normalized_username = username.strip()
    normalized_role = normalize_role(role, default=EMPLOYER_ROLE)
    normalized_display_name = (display_name or normalized_username).strip()

    if not normalized_username:
        raise ValueError("Benutzername darf nicht leer sein.")
    if len(password or "") < 8:
        raise ValueError("Passwort muss mindestens 8 Zeichen lang sein.")
    if normalized_role not in VALID_ROLES:
        raise ValueError("Rolle muss owner, employer oder heizlast sein.")

    users = load_users()
    if normalized_username in users:
        raise ValueError("Benutzername existiert bereits.")

    managed_state = get_state("managed_auth_users") or {"users": []}
    managed_users = list(managed_state.get("users", []))
    managed_users.append(
        {
            "username": normalized_username,
            "display_name": normalized_display_name,
            "password_hash": generate_password_hash(password),
            "role": normalized_role,
        }
    )
    set_state("managed_auth_users", {"users": managed_users})
    return {
        "username": normalized_username,
        "display_name": normalized_display_name,
        "role": normalized_role,
        "managed": True,
    }
