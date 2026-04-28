from __future__ import annotations

"""Model catalog resolution for owner and employer access."""

import json
from dataclasses import asdict, dataclass

from src.auth import AuthUser
from src.config import get_settings
from src.mammouth import MammouthClient
from src.roles import EMPLOYER_ROLE, HEATLOAD_ROLE, OWNER_ROLE

HEATLOAD_MODEL_PREFERENCES = (
    "gemini-3.1-pro-preview",
    "claude-opus-4-6",
    "gpt-5.2",
    "gpt-5.4",
    "gpt-5.5",
    "gpt-4o",
)


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    mode: str
    description: str
    family: str = "balanced"
    sort_order: int = 50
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
            family="flagship",
            sort_order=10,
            owner_access=True,
            employer_access=False,
        ),
        ModelSpec(
            id=settings.rag_chat_model,
            label=f"{settings.rag_chat_model} (RAG)",
            mode="rag",
            description="RAG-gestuetztes Modell fuer Bewerbungsunterlagen.",
            family="rag",
            sort_order=5,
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
                family=item.get("family", "balanced").strip(),
                sort_order=int(item.get("sort_order", 50)),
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


def _infer_family(item: dict, mode: str, model_id: str, rag_model: str) -> tuple[str, int]:
    lowered = model_id.lower()
    modalities = item.get("modalities") or item.get("capabilities") or item.get("types") or []
    if isinstance(modalities, str):
        modalities = [modalities]
    modal_tokens = {str(value).strip().lower() for value in modalities}

    if model_id == rag_model or mode == "rag":
        return "rag", 5
    if mode == "image":
        return "image", 90
    if {"vision", "multimodal"} & modal_tokens or any(token in lowered for token in ["vision", "omni", "vl"]):
        return "vision", 40
    if any(token in lowered for token in ["opus", "ultra", "pro", "max", "large", "sonnet", "gpt-4", "4.1"]):
        return "flagship", 10
    if any(token in lowered for token in ["mini", "flash", "medium", "turbo"]):
        return "balanced", 20
    if any(token in lowered for token in ["nano", "small", "tiny", "lite", "haiku"]):
        return "efficient", 30
    return "balanced", 25


def _dynamic_catalog() -> list[ModelSpec]:
    settings = get_settings()
    try:
        items = MammouthClient().list_public_models()
    except Exception:
        # Fallback gracefully when the remote catalog is unavailable.
        return []

    specs: list[ModelSpec] = []
    for item in items:
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        mode = _infer_mode(item)
        family, sort_order = _infer_family(item, mode, model_id, settings.rag_chat_model)
        label = str(item.get("label") or item.get("name") or model_id).strip()
        description = str(item.get("description") or item.get("owned_by") or "Dynamisch von Mammouth geladen.").strip()
        employer_access = model_id == settings.rag_chat_model and mode == "chat"
        specs.append(
            ModelSpec(
                id=model_id,
                label=label,
                mode="rag" if employer_access else mode,
                description=description,
                family="rag" if employer_access else family,
                sort_order=5 if employer_access else sort_order,
                owner_access=True,
                employer_access=employer_access,
            )
        )
    return specs


def get_model_catalog() -> list[ModelSpec]:
    seen: dict[tuple[str, str], ModelSpec] = {}
    for spec in _default_catalog() + _dynamic_catalog() + _custom_catalog():
        seen[(spec.id, spec.mode)] = spec
    return sorted(
        seen.values(),
        key=lambda item: (item.sort_order, item.label.lower(), item.id.lower()),
    )


def _dedupe_query_models(specs: list[ModelSpec]) -> list[ModelSpec]:
    settings = get_settings()
    seen: dict[str, ModelSpec] = {}
    for spec in specs:
        if spec.mode == "image":
            continue
        seen.setdefault(spec.id, spec)

    fallback_id = settings.mammouth_vision_model or settings.mammouth_model
    if fallback_id and fallback_id not in seen:
        seen[fallback_id] = ModelSpec(
            id=fallback_id,
            label=f"{fallback_id} (Vision Default)",
            mode="chat",
            description="Fallback-Modell fuer die Bauplananalyse.",
            family="vision",
            sort_order=15,
            owner_access=True,
            employer_access=False,
        )

    return sorted(
        seen.values(),
        key=lambda item: (item.sort_order, item.label.lower(), item.id.lower()),
    )


def preferred_heatload_model_id(specs: list[ModelSpec] | None = None) -> str:
    settings = get_settings()
    query_models = _dedupe_query_models(specs or get_model_catalog())
    available_ids = {spec.id for spec in query_models}
    for model_id in HEATLOAD_MODEL_PREFERENCES:
        if model_id in available_ids:
            return model_id

    fallback_id = settings.mammouth_vision_model or settings.mammouth_model
    if fallback_id in available_ids:
        return fallback_id
    return query_models[0].id if query_models else fallback_id


def list_models_for_user(user: AuthUser) -> list[dict]:
    role = user.role.lower()
    if role == HEATLOAD_ROLE:
        return [asdict(spec) for spec in _dedupe_query_models(get_model_catalog())]

    result = []
    for spec in get_model_catalog():
        allowed = spec.owner_access if role == OWNER_ROLE else spec.employer_access
        if allowed:
            result.append(asdict(spec))
    return result


def resolve_model_for_user(user: AuthUser, requested_model: str | None, requested_mode: str | None) -> ModelSpec:
    settings = get_settings()
    role = user.role.lower()
    catalog = get_model_catalog()

    if role == HEATLOAD_ROLE:
        selected_id = preferred_heatload_model_id(catalog)
        return ModelSpec(
            id=selected_id,
            label=selected_id,
            mode="chat",
            description="Ausgewaehltes Modell fuer die Bauplananalyse.",
            family="vision",
            sort_order=15,
            owner_access=False,
            employer_access=False,
        )

    if role == EMPLOYER_ROLE:
        # Employers are intentionally fixed to the curated RAG model.
        return ModelSpec(
            id=settings.rag_chat_model,
            label=f"{settings.rag_chat_model} (RAG)",
            mode="rag",
            description="Eingeschraenkter Arbeitgeberzugang mit RAG.",
            family="rag",
            sort_order=5,
            owner_access=False,
            employer_access=True,
        )

    requested_model = (requested_model or settings.owner_default_model).strip()
    requested_mode = (requested_mode or settings.owner_default_mode).strip().lower()

    for spec in catalog:
        if spec.id == requested_model and spec.mode == requested_mode and spec.owner_access:
            return spec

    for spec in catalog:
        if spec.owner_access and spec.mode == requested_mode:
            return spec

    return next(spec for spec in catalog if spec.owner_access)
