from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from src.auth import AuthUser
from src.config import get_settings
from src.mammouth import MammouthClient


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    mode: str
    description: str
    owner_access: bool = True
    employer_access: bool = False


def _default_catalog() -> list[ModelSpec]:
    settings = get_settings()
    return [
        ModelSpec(
            id=settings.owner_default_model,
            label=f"{settings.owner_default_model} (Owner Default)",
            mode="chat",
            description="Freier Mammouth-Chat fuer den Owner.",
            owner_access=True,
            employer_access=False,
        ),
        ModelSpec(
            id=settings.rag_chat_model,
            label=f"{settings.rag_chat_model} (RAG)",
            mode="rag",
            description="RAG-gestuetztes Modell fuer Bewerbungsunterlagen.",
            owner_access=True,
            employer_access=True,
        ),
    ]


def _custom_catalog() -> list[ModelSpec]:
    settings = get_settings()
    if not settings.model_catalog_json:
        return []
    parsed = json.loads(settings.model_catalog_json)
    specs: list[ModelSpec] = []
    for item in parsed:
        specs.append(
            ModelSpec(
                id=item["id"].strip(),
                label=item.get("label", item["id"]).strip(),
                mode=item.get("mode", "chat").strip(),
                description=item.get("description", "").strip(),
                owner_access=bool(item.get("owner_access", True)),
                employer_access=bool(item.get("employer_access", False)),
            )
        )
    return specs


def _infer_mode(item: dict) -> str:
    explicit = str(item.get("mode") or "").strip().lower()
    if explicit in {"chat", "rag", "image"}:
        return explicit

    modalities = item.get("modalities") or item.get("capabilities") or item.get("types") or []
    if isinstance(modalities, str):
        modalities = [modalities]
    normalized_modalities = {str(value).strip().lower() for value in modalities}
    if {"image", "images", "image_generation", "text-to-image"} & normalized_modalities:
        return "image"

    model_id = str(item.get("id") or "").lower()
    if any(token in model_id for token in ["image", "img", "nano", "banana", "flux", "sdxl", "diffusion"]):
        return "image"
    return "chat"


def _dynamic_catalog() -> list[ModelSpec]:
    settings = get_settings()
    try:
        items = MammouthClient().list_public_models()
    except Exception:
        return []

    specs: list[ModelSpec] = []
    for item in items:
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        mode = _infer_mode(item)
        label = str(item.get("label") or item.get("name") or model_id).strip()
        description = str(item.get("description") or item.get("owned_by") or "Dynamisch von Mammouth geladen.").strip()
        employer_access = model_id == settings.rag_chat_model and mode == "chat"
        specs.append(
            ModelSpec(
                id=model_id,
                label=label,
                mode="rag" if employer_access else mode,
                description=description,
                owner_access=True,
                employer_access=employer_access,
            )
        )
    return specs


def get_model_catalog() -> list[ModelSpec]:
    seen: dict[tuple[str, str], ModelSpec] = {}
    for spec in _default_catalog() + _dynamic_catalog() + _custom_catalog():
        seen[(spec.id, spec.mode)] = spec
    return list(seen.values())


def list_models_for_user(user: AuthUser) -> list[dict]:
    role = user.role.lower()
    result = []
    for spec in get_model_catalog():
        allowed = spec.owner_access if role == "owner" else spec.employer_access
        if allowed:
            result.append(asdict(spec))
    return result


def resolve_model_for_user(user: AuthUser, requested_model: str | None, requested_mode: str | None) -> ModelSpec:
    settings = get_settings()
    role = user.role.lower()
    catalog = get_model_catalog()

    if role == "employer":
        return ModelSpec(
            id=settings.rag_chat_model,
            label=f"{settings.rag_chat_model} (RAG)",
            mode="rag",
            description="Eingeschraenkter Arbeitgeberzugang mit RAG.",
            owner_access=False,
            employer_access=True,
        )

    requested_model = (requested_model or settings.owner_default_model).strip()
    requested_mode = (requested_mode or settings.owner_default_mode).strip().lower()

    for spec in catalog:
        if spec.id == requested_model and spec.mode == requested_mode and spec.owner_access:
            return spec

    if requested_mode not in {"chat", "image", "rag"}:
        requested_mode = "chat"

    return ModelSpec(
        id=requested_model,
        label=requested_model,
        mode=requested_mode,
        description="Manuell eingegebenes Mammouth-Modell.",
        owner_access=True,
        employer_access=False,
    )
