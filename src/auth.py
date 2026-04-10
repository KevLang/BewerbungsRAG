from __future__ import annotations

import json
from dataclasses import dataclass

from werkzeug.security import check_password_hash, generate_password_hash

from src.config import get_settings


@dataclass(frozen=True)
class AuthUser:
    username: str
    display_name: str
    password_hash: str
    role: str


def _hash_password(raw_password: str | None, raw_hash: str | None) -> str:
    if raw_hash:
        return raw_hash
    if raw_password:
        return generate_password_hash(raw_password)
    raise ValueError("No password configured for authentication.")


def load_users() -> dict[str, AuthUser]:
    settings = get_settings()

    if settings.auth_users_json:
        parsed = json.loads(settings.auth_users_json)
        users: dict[str, AuthUser] = {}
        for item in parsed:
            username = item["username"].strip()
            users[username] = AuthUser(
                username=username,
                display_name=item.get("display_name", username).strip(),
                password_hash=_hash_password(item.get("password"), item.get("password_hash")),
                role=item.get("role", "owner").strip().lower(),
            )
        if users:
            return users

    users: dict[str, AuthUser] = {
        settings.auth_username: AuthUser(
            username=settings.auth_username,
            display_name=settings.auth_username,
            password_hash=_hash_password(settings.auth_password, settings.auth_password_hash),
            role="owner",
        )
    }

    if settings.employer_username:
        users[settings.employer_username] = AuthUser(
            username=settings.employer_username,
            display_name=settings.employer_username,
            password_hash=_hash_password(settings.employer_password, settings.employer_password_hash),
            role="employer",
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
    }
