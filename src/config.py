import os
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

load_dotenv()

# Wichtig: Innerhalb von Docker ist der Hostname 'db', nicht 'localhost'
DEFAULT_DB_USER = os.getenv("DB_USER", "tender_user")
DEFAULT_DB_PASSWORD = os.getenv("DB_PASSWORD", "tender_password")
DEFAULT_DB_HOST = os.getenv("DB_HOST", "db")
DEFAULT_DB_NAME = os.getenv("DB_NAME", "tenderdb_hybridsearch")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    f"postgresql+psycopg2://{DEFAULT_DB_USER}:{DEFAULT_DB_PASSWORD}@{DEFAULT_DB_HOST}:5432/{DEFAULT_DB_NAME}",
)
VECTOR_COLLECTION_NAME = os.getenv("VECTOR_COLLECTION_NAME", "tenderdb_hybridsearch")


def _is_openai_base_url(base_url: str | None) -> bool:
    if not base_url:
        return True
    return "api.openai.com" in base_url.lower()


def _resolve_api_key() -> str | None:
    key_from_env = os.getenv("STACKIT_API_KEY")
    if key_from_env:
        return key_from_env

    key_file = os.getenv("STACKIT_API_KEY_FILE")
    if key_file and os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as f:
            return f.read().strip()

    return None

def get_llm():
    base_url = os.getenv("STACKIT_API_BASE") or os.getenv("STACKIT_BASE_URL")
    model_name = os.getenv("STACKIT_MODEL_NAME") or os.getenv("STACKIT_LLM_MODEL")
    api_key = _resolve_api_key()
    return ChatOpenAI(
        base_url=base_url,
        api_key=api_key,
        model=model_name,
        temperature=0
    )

def get_embeddings():
    base_url = os.getenv("STACKIT_API_BASE") or os.getenv("STACKIT_BASE_URL")
    api_key = _resolve_api_key()
    is_openai_endpoint = _is_openai_base_url(base_url)

    return OpenAIEmbeddings(
        base_url=base_url,
        api_key=api_key,
        model=os.getenv("STACKIT_EMBEDDING_MODEL"),
        # For non-OpenAI endpoints, avoid tokenizer-based pre-splitting into token ids,
        # because the provider may use a different tokenizer vocabulary.
        tiktoken_enabled=is_openai_endpoint,
        check_embedding_ctx_length=is_openai_endpoint,
    )