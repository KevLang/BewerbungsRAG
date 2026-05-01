from __future__ import annotations

"""Model catalog resolution for owner and employer access."""

import json
from dataclasses import asdict, dataclass

from src.auth import AuthUser
from src.config import get_settings
from src.mammouth import MammouthClient
from src.roles import EMPLOYER_ROLE, HEATLOAD_ROLE, OWNER_ROLE

HEATLOAD_MODEL_PREFERENCES = (
    "gpt-4o",
    "gemini-3.1-pro-preview",
    "claude-opus-4-6",
    "gpt-5.2",
    "gpt-5.4",
    "gpt-5.5",
)
VISION_TIER_ORDER = {"flagship": 10, "standard": 20, "eco": 30}
KNOWN_VISION_MODEL_TIERS = {
    "gpt-4o": "standard",
    "gpt-4o-mini": "eco",
    "gpt-4.1": "standard",
    "gpt-4.1-mini": "eco",
    "gpt-5.2": "standard",
    "gpt-5.4": "flagship",
    "gpt-5.5": "flagship",
    "gemini-3.1-pro-preview": "flagship",
    "gemini-2.5-pro": "flagship",
    "gemini-2.5-flash": "eco",
    "claude-opus-4-6": "flagship",
    "claude-sonnet-4-5": "standard",
}
VISION_CAPABILITY_TOKENS = {
    "vision",
    "multimodal",
    "image_input",
    "image_inputs",
    "input_image",
    "input_images",
    "image_url",
    "image_urls",
    "image",
    "images",
    "vision_input",
}
IMAGE_GENERATION_TOKENS = {
    "image_generation",
    "image_generation_model",
    "text_to_image",
    "txt2img",
    "generate_images",
    "image_output",
    "output_image",
    "output_images",
}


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
    supports_vision: bool = False
    vision_tier: str = ""


def _metadata_tokens(*values) -> set[str]:
    tokens: set[str] = set()

    def collect(value) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for key, nested in value.items():
                collect(key)
                collect(nested)
            return
        if isinstance(value, (list, tuple, set)):
            for nested in value:
                collect(nested)
            return

        normalized = str(value).strip().lower().replace("-", "_")
        if not normalized:
            return
        tokens.add(normalized)
        for separator in ("/", ",", ";", "|", " "):
            normalized = normalized.replace(separator, " ")
        tokens.update(part for part in normalized.split() if part)

    for value in values:
        collect(value)
    return tokens


def _model_metadata_tokens(item: dict) -> set[str]:
    return _metadata_tokens(
        item.get("modalities"),
        item.get("capabilities"),
        item.get("types"),
        item.get("input_modalities"),
        item.get("output_modalities"),
        item.get("inputs"),
        item.get("outputs"),
        item.get("features"),
        item.get("supported_features"),
        item.get("supported_generation_methods"),
    )


def _normalize_vision_tier(value: str | None) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_")
    aliases = {
        "flagship": "flagship",
        "flagschiff": "flagship",
        "flaggschiff": "flagship",
        "premium": "flagship",
        "standard": "standard",
        "balanced": "standard",
        "vision": "standard",
        "eco": "eco",
        "efficient": "eco",
        "sparsam": "eco",
    }
    return aliases.get(normalized, "")


def _known_vision_tier(model_id: str) -> str:
    lowered = model_id.lower()
    if lowered in KNOWN_VISION_MODEL_TIERS:
        return KNOWN_VISION_MODEL_TIERS[lowered]

    vision_family_prefixes = ("gpt-4o", "gpt-4.1", "gemini-", "claude-3", "claude-4", "claude-opus", "claude-sonnet")
    vision_family_markers = ("vision", "omni", "-vl", "_vl")
    if not lowered.startswith(vision_family_prefixes) and not any(marker in lowered for marker in vision_family_markers):
        return ""

    if any(token in lowered for token in ("mini", "flash", "haiku", "nano", "small", "lite")):
        return "eco"
    if any(token in lowered for token in ("opus", "ultra", "pro", "max")):
        return "flagship"
    return "standard"


def _supports_vision(item: dict, model_id: str, mode: str, configured_vision_model: str) -> bool:
    if mode == "image":
        return False
    explicit = item.get("supports_vision")
    if explicit is not None:
        return str(explicit).strip().lower() in {"1", "true", "yes", "ja"}
    if model_id == configured_vision_model or _known_vision_tier(model_id):
        return True
    return bool(_model_metadata_tokens(item) & VISION_CAPABILITY_TOKENS)


def _infer_vision_tier(item: dict, model_id: str, family: str) -> str:
    explicit = _normalize_vision_tier(item.get("vision_tier") or item.get("tier") or item.get("category"))
    if explicit:
        return explicit

    known_tier = _known_vision_tier(model_id)
    if known_tier:
        return known_tier
    if family == "flagship":
        return "flagship"
    if family == "efficient":
        return "eco"
    return "standard"


def _default_catalog() -> list[ModelSpec]:
    settings = get_settings()
    return [
        ModelSpec(
            id=settings.owner_default_model,
            label=f"{settings.owner_default_model} (Owner Default)",
            mode="chat",
            description="Freier Mammouth-Chat für den Owner.",
            family="flagship",
            sort_order=10,
            owner_access=True,
            employer_access=False,
            supports_vision=_supports_vision({}, settings.owner_default_model, "chat", settings.mammouth_vision_model),
            vision_tier=_infer_vision_tier({}, settings.owner_default_model, "flagship"),
        ),
        ModelSpec(
            id=settings.rag_chat_model,
            label=f"{settings.rag_chat_model} (RAG)",
            mode="rag",
            description="RAG-gestütztes Modell für Bewerbungsunterlagen.",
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
        model_id = item["id"].strip()
        mode = item.get("mode", "chat").strip()
        family = item.get("family", "balanced").strip()
        supports_vision = _supports_vision(item, model_id, mode, settings.mammouth_vision_model)
        specs.append(
            ModelSpec(
                id=model_id,
                label=item.get("label", item["id"]).strip(),
                mode=mode,
                description=item.get("description", "").strip(),
                family=family,
                sort_order=int(item.get("sort_order", 50)),
                owner_access=bool(item.get("owner_access", True)),
                employer_access=bool(item.get("employer_access", False)),
                supports_vision=supports_vision,
                vision_tier=_infer_vision_tier(item, model_id, family) if supports_vision else "",
            )
        )
    return specs


def _infer_mode(item: dict) -> str:
    explicit = str(item.get("mode") or "").strip().lower()
    if explicit in {"chat", "rag", "image"}:
        return explicit

    metadata_tokens = _model_metadata_tokens(item)
    if metadata_tokens & IMAGE_GENERATION_TOKENS:
        return "image"

    model_id = str(item.get("id") or "").lower()
    if any(token in model_id for token in ["image", "img", "banana", "flux", "sdxl", "diffusion", "dall-e"]):
        return "image"
    return "chat"


def _infer_family(item: dict, mode: str, model_id: str, rag_model: str) -> tuple[str, int]:
    lowered = model_id.lower()
    modal_tokens = _model_metadata_tokens(item)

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
        supports_vision = _supports_vision(item, model_id, mode, settings.mammouth_vision_model)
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
                supports_vision=supports_vision,
                vision_tier=_infer_vision_tier(item, model_id, family) if supports_vision else "",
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


def _heatload_model_sort_key(spec: ModelSpec) -> tuple[int, int, int, str, str]:
    preference_order = {model_id: index for index, model_id in enumerate(HEATLOAD_MODEL_PREFERENCES)}
    return (
        VISION_TIER_ORDER.get(spec.vision_tier, VISION_TIER_ORDER["standard"]),
        preference_order.get(spec.id, 999),
        spec.sort_order,
        spec.label.lower(),
        spec.id.lower(),
    )


def _dedupe_vision_query_models(specs: list[ModelSpec]) -> list[ModelSpec]:
    settings = get_settings()
    seen: dict[str, ModelSpec] = {}
    for spec in specs:
        if spec.mode == "image" or not spec.supports_vision:
            continue
        seen.setdefault(spec.id, spec)

    fallback_id = settings.mammouth_vision_model or settings.mammouth_model
    if fallback_id and fallback_id not in seen:
        vision_tier = _infer_vision_tier({}, fallback_id, "vision")
        seen[fallback_id] = ModelSpec(
            id=fallback_id,
            label=f"{fallback_id} (Vision Default)",
            mode="chat",
            description="Fallback-Modell für die Bauplananalyse.",
            family="vision",
            sort_order=VISION_TIER_ORDER.get(vision_tier, VISION_TIER_ORDER["standard"]),
            owner_access=True,
            employer_access=False,
            supports_vision=True,
            vision_tier=vision_tier,
        )

    return sorted(seen.values(), key=_heatload_model_sort_key)


def preferred_heatload_model_id(specs: list[ModelSpec] | None = None) -> str:
    settings = get_settings()
    query_models = _dedupe_vision_query_models(specs or get_model_catalog())
    available_ids = {spec.id for spec in query_models}
    for model_id in HEATLOAD_MODEL_PREFERENCES:
        if model_id in available_ids:
            return model_id

    fallback_id = settings.mammouth_vision_model or settings.mammouth_model
    if fallback_id in available_ids:
        return fallback_id
    return query_models[0].id if query_models else fallback_id


def resolve_heatload_model_id(requested_model: str | None, specs: list[ModelSpec] | None = None) -> str:
    query_models = _dedupe_vision_query_models(specs or get_model_catalog())
    requested_model = str(requested_model or "").strip()
    if requested_model and any(spec.id == requested_model for spec in query_models):
        return requested_model
    return preferred_heatload_model_id(query_models)


def list_models_for_user(user: AuthUser) -> list[dict]:
    role = user.role.lower()
    if role == HEATLOAD_ROLE:
        return [asdict(spec) for spec in _dedupe_vision_query_models(get_model_catalog())]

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
            description="Ausgewähltes Modell für die Bauplananalyse.",
            family="vision",
            sort_order=15,
            owner_access=False,
            employer_access=False,
            supports_vision=True,
            vision_tier=_infer_vision_tier({}, selected_id, "vision"),
        )

    if role == EMPLOYER_ROLE:
        # Employers are intentionally fixed to the curated RAG model.
        return ModelSpec(
            id=settings.rag_chat_model,
            label=f"{settings.rag_chat_model} (RAG)",
            mode="rag",
            description="Eingeschränkter Arbeitgeberzugang mit RAG.",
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
