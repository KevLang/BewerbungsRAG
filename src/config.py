import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

load_dotenv()


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_list(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def _get_str(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip()
    return value if value else default


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    frontend_dist: Path
    database_url: str
    vector_collection_name: str
    secret_key: str
    session_cookie_secure: bool
    mammouth_api_base: str
    mammouth_public_models_url: str
    mammouth_api_key: str
    mammouth_model: str
    mammouth_vision_model: str
    mammouth_embedding_model: str
    embedding_api_base: str
    embedding_api_key: str
    embedding_model: str
    mammouth_timeout_seconds: int
    auth_username: str
    auth_password: str | None
    auth_password_hash: str | None
    employer_username: str | None
    employer_password: str | None
    employer_password_hash: str | None
    auth_users_json: str | None
    profile_name: str
    profile_tagline: str
    profile_system_context: str
    rag_chat_model: str
    owner_default_model: str
    owner_default_mode: str
    model_catalog_json: str | None
    chunk_size: int
    chunk_overlap: int
    max_context_chunks: int
    max_history_messages: int
    auto_reindex_on_startup: bool
    cors_origins: list[str]
    allowed_extensions: tuple[str, ...]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    project_root = Path(__file__).resolve().parent.parent
    data_dir = Path(os.getenv("DATA_DIR", project_root / "data")).resolve()
    frontend_dist = Path(os.getenv("FRONTEND_DIST", project_root / "frontend" / "dist")).resolve()
    db_url = _get_str("DATABASE_URL", "postgresql+psycopg://gleit_user:change-me-db-password@localhost:5432/gleit_db")
    mammouth_api_base = _get_str("MAMMOUTH_API_BASE", "https://api.mammouth.ai/v1").rstrip("/")
    mammouth_api_key = _get_str("MAMMOUTH_API_KEY", "")
    mammouth_embedding_model = _get_str("MAMMOUTH_EMBEDDING_MODEL", "")

    data_dir.mkdir(parents=True, exist_ok=True)

    embedding_api_base = _get_str("EMBEDDING_API_BASE", mammouth_api_base).rstrip("/")
    embedding_api_key = _get_str("EMBEDDING_API_KEY", mammouth_api_key)
    embedding_model = _get_str("EMBEDDING_MODEL", mammouth_embedding_model)

    return Settings(
        project_root=project_root,
        data_dir=data_dir,
        frontend_dist=frontend_dist,
        database_url=db_url,
        vector_collection_name=_get_str("VECTOR_COLLECTION_NAME", "gleit_rag"),
        secret_key=os.getenv("SECRET_KEY", "change-this-in-production"),
        session_cookie_secure=_get_bool("SESSION_COOKIE_SECURE", False),
        mammouth_api_base=mammouth_api_base,
        mammouth_public_models_url=_get_str("MAMMOUTH_PUBLIC_MODELS_URL", "https://api.mammouth.ai/public/models"),
        mammouth_api_key=mammouth_api_key,
        mammouth_model=_get_str("MAMMOUTH_MODEL", "gpt-4.1-mini"),
        mammouth_vision_model=_get_str("MAMMOUTH_VISION_MODEL", _get_str("MAMMOUTH_MODEL", "gpt-4.1-mini")),
        mammouth_embedding_model=mammouth_embedding_model,
        embedding_api_base=embedding_api_base,
        embedding_api_key=embedding_api_key,
        embedding_model=embedding_model,
        mammouth_timeout_seconds=int(os.getenv("MAMMOUTH_TIMEOUT_SECONDS", "60")),
        auth_username=_get_str("AUTH_USERNAME", "owner"),
        auth_password=_get_str("AUTH_PASSWORD", "change-this-password"),
        auth_password_hash=_get_str("AUTH_PASSWORD_HASH", "") or None,
        employer_username=_get_str("EMPLOYER_USERNAME", "") or None,
        employer_password=_get_str("EMPLOYER_PASSWORD", "") or None,
        employer_password_hash=_get_str("EMPLOYER_PASSWORD_HASH", "") or None,
        auth_users_json=_get_str("AUTH_USERS_JSON", "") or None,
        profile_name=_get_str("PROFILE_NAME", "Max Mustermann"),
        profile_tagline=_get_str("PROFILE_TAGLINE", "AI Engineer"),
        profile_system_context=_get_str(
            "PROFILE_SYSTEM_CONTEXT",
            "Beantworte Fragen nur auf Basis der hinterlegten Bewerbungsunterlagen.",
        ),
        rag_chat_model=_get_str("RAG_CHAT_MODEL", _get_str("MAMMOUTH_MODEL", "gpt-4.1-mini")),
        owner_default_model=_get_str("OWNER_DEFAULT_MODEL", _get_str("MAMMOUTH_MODEL", "gpt-4.1-mini")),
        owner_default_mode=_get_str("OWNER_DEFAULT_MODE", "chat"),
        model_catalog_json=_get_str("MODEL_CATALOG_JSON", "") or None,
        chunk_size=int(os.getenv("CHUNK_SIZE", "1200")),
        chunk_overlap=int(os.getenv("CHUNK_OVERLAP", "180")),
        max_context_chunks=int(os.getenv("MAX_CONTEXT_CHUNKS", "5")),
        max_history_messages=int(os.getenv("MAX_HISTORY_MESSAGES", "6")),
        auto_reindex_on_startup=_get_bool("AUTO_REINDEX_ON_STARTUP", False),
        cors_origins=_get_list("CORS_ORIGINS"),
        allowed_extensions=tuple(
            ext.strip().lower()
            for ext in os.getenv("ALLOWED_EXTENSIONS", "pdf,txt,md,docx,csv,xlsx,png,jpg,jpeg,webp").split(",")
            if ext.strip()
        ),
    )


def _is_openai_base_url(base_url: str | None) -> bool:
    if not base_url:
        return True
    return "api.openai.com" in base_url.lower()


def get_llm(model_name: str | None = None) -> ChatOpenAI:
    settings = get_settings()
    return ChatOpenAI(
        base_url=settings.mammouth_api_base,
        api_key=settings.mammouth_api_key,
        model=model_name or settings.mammouth_model,
        temperature=0,
    )


def get_embeddings() -> OpenAIEmbeddings:
    settings = get_settings()
    if not settings.embedding_model:
        raise RuntimeError(
            "No embedding model configured. Set EMBEDDING_MODEL or MAMMOUTH_EMBEDDING_MODEL."
        )

    is_openai_endpoint = _is_openai_base_url(settings.embedding_api_base)
    return OpenAIEmbeddings(
        base_url=settings.embedding_api_base,
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        tiktoken_enabled=is_openai_endpoint,
        check_embedding_ctx_length=is_openai_endpoint,
    )
