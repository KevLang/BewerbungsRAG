from __future__ import annotations

import json
import re

from langchain.tools import tool
from langchain_postgres import PGVector
from sqlalchemy import text

from src.config import get_embeddings, get_settings
from src.database import engine


_ALLOWED_SQL_PREFIXES = ("select", "with")
_BLOCKED_SQL_PATTERNS = (
    r"\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|copy|call|execute|merge)\b",
    r"\b(pg_catalog|information_schema)\b",
    r"--",
    r"/\*",
    r";\s*\S",
)


def _validate_read_only_sql(sql_query: str) -> str | None:
    normalized = (sql_query or "").strip()
    if not normalized:
        return "Leere SQL-Abfragen sind nicht erlaubt."

    lowered = normalized.lower()
    if not lowered.startswith(_ALLOWED_SQL_PREFIXES):
        return "Es sind nur lesende SELECT- oder WITH-Abfragen erlaubt."

    for pattern in _BLOCKED_SQL_PATTERNS:
        if re.search(pattern, lowered, flags=re.IGNORECASE):
            return "Die SQL-Abfrage enthaelt nicht erlaubte Anweisungen oder Systemtabellen."

    allowed_tables = ("document_rows", "document_metadata")
    if not any(table in lowered for table in allowed_tables):
        return "Die SQL-Abfrage darf nur auf document_rows oder document_metadata zugreifen."

    return None


def _format_rag_results(docs) -> str:
    if not docs:
        return ""
    lines = []
    for doc in docs:
        source = doc.metadata.get("source", "unbekannt")
        title = doc.metadata.get("file_title", source)
        lines.append(f"Quelle ({title} | {source}): {doc.page_content}")
    return "\n\n".join(lines)


def _get_vectorstore() -> PGVector:
    settings = get_settings()
    return PGVector(
        embeddings=get_embeddings(),
        collection_name=settings.vector_collection_name,
        connection=settings.database_url,
    )


@tool
def query_tabular_data(sql_query: str) -> str:
    """
    Fuehrt eine SQL-Abfrage auf der Tabelle 'document_rows' aus.
    Die Tabelle hat die Spalten 'id', 'dataset_id' und 'row_data' (JSONB).
    """
    validation_error = _validate_read_only_sql(sql_query)
    if validation_error:
        return validation_error

    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = 5000"))
            rows = conn.execute(text(sql_query)).fetchall()
            return str(rows)
    except Exception as exc:
        return f"Fehler bei der SQL-Ausfuehrung: {exc}"


@tool
def list_available_documents() -> str:
    """Ruft alle verfuegbaren Dokumente und deren Typen aus 'document_metadata' ab."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, title, doc_type, schema_info, updated_at "
                    "FROM document_metadata "
                    "ORDER BY title ASC;"
                )
            ).fetchall()

        documents = [
            {
                "id": row[0],
                "title": row[1],
                "doc_type": row[2],
                "schema_info": row[3],
                "updated_at": row[4].isoformat() if row[4] else None,
            }
            for row in rows
        ]
        return json.dumps(documents, ensure_ascii=False)
    except Exception as exc:
        return f"Fehler: {exc}"


@tool
def search_knowledge_base(query: str) -> str:
    """Nutze semantische Suche (RAG) auf allen indizierten Text-Chunks."""
    try:
        docs = _get_vectorstore().similarity_search(query, k=4)
    except Exception as exc:
        return f"RAG-Fehler: {exc}"

    if not docs:
        return "Keine relevanten Dokumente gefunden."
    return _format_rag_results(docs)


@tool
def hybrid_search(query: str) -> str:
    """
    Fuehrt eine hybride Suche aus:
    1) Semantische Suche im Vektorindex
    2) Direkte SQL-Textsuche in strukturierten Zeilen
    """
    rag_part = ""
    sql_part = ""

    try:
        rag_docs = _get_vectorstore().similarity_search(query, k=4)
        rag_part = _format_rag_results(rag_docs)
    except Exception as exc:
        rag_part = f"RAG-Fehler: {exc}"

    try:
        like_pattern = f"%{query}%"
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT dataset_id, row_data "
                    "FROM document_rows "
                    "WHERE row_data::text ILIKE :pattern "
                    "LIMIT 6;"
                ),
                {"pattern": like_pattern},
            ).fetchall()

        if rows:
            sql_part = "\n\n".join(f"Datensatz ({dataset_id}): {row_data}" for dataset_id, row_data in rows)
        else:
            sql_part = "Keine direkten SQL-Treffer in strukturierten Daten."
    except Exception as exc:
        sql_part = f"SQL-Fehler: {exc}"

    if not rag_part and not sql_part:
        return "Keine relevanten Ergebnisse in RAG oder SQL gefunden."

    return (
        "[HYBRID: RAG]\n"
        f"{rag_part if rag_part else 'Keine RAG-Treffer.'}\n\n"
        "[HYBRID: SQL]\n"
        f"{sql_part if sql_part else 'Keine SQL-Treffer.'}"
    )


@tool
def get_file_contents(file_id: str) -> str:
    """
    Gibt den gesamten indizierten Text fuer eine Datei zurueck.
    file_id entspricht dem relativen Dateipfad in den Metadaten.
    """
    settings = get_settings()
    sql = text(
        "SELECT string_agg(e.document, ' ') AS document_text "
        "FROM langchain_pg_embedding e "
        "JOIN langchain_pg_collection c ON c.uuid = e.collection_id "
        "WHERE c.name = :collection_name "
        "AND (e.cmetadata->>'file_id' = :file_id OR e.cmetadata->>'source' = :file_id);"
    )

    try:
        with engine.connect() as conn:
            row = conn.execute(
                sql,
                {"collection_name": settings.vector_collection_name, "file_id": file_id},
            ).fetchone()

        if not row or not row[0]:
            return "Kein Dokumentinhalt fuer diese file_id gefunden."
        return row[0]
    except Exception as exc:
        return f"Fehler beim Laden des Dokumentinhalts: {exc}"
