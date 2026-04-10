import json

from langchain.tools import tool
from sqlalchemy import text
from src.database import engine
from src.config import DATABASE_URL, VECTOR_COLLECTION_NAME, get_embeddings
from langchain_postgres import PGVector


def _format_rag_results(docs) -> str:
    if not docs:
        return ""
    lines = []
    for d in docs:
        source = d.metadata.get("source", "unbekannt")
        lines.append(f"Quelle ({source}): {d.page_content}")
    return "\n\n".join(lines)

@tool
def query_tabular_data(sql_query: str) -> str:
    """
    Führt eine SQL-Abfrage auf der Tabelle 'document_rows' aus.
    Wichtig: Die Tabelle hat die Spalten 'id', 'dataset_id' (Dateipfad) und 'row_data' (JSONB).
    Beispiel: SELECT AVG((row_data->>'revenue')::numeric) FROM document_rows WHERE dataset_id = 'data/file.csv';
    """
    try:
        with engine.connect() as conn:
            result = conn.execute(text(sql_query))
            rows = result.fetchall()
            return str(rows)
    except Exception as e:
        return f"Fehler bei der SQL-Ausführung: {str(e)}"

@tool
def list_available_documents() -> str:
    """Ruft alle verfügbaren Dokumente und deren Schemata (für CSV/Excel) aus 'document_metadata' ab."""
    try:
        with engine.connect() as conn:
            result = conn.execute(
                text(
                    "SELECT id, title, doc_type, schema_info "
                    "FROM document_metadata "
                    "ORDER BY title ASC;"
                )
            )
            rows = result.fetchall()
            docs = [
                {
                    "id": row[0],
                    "title": row[1],
                    "doc_type": row[2],
                    "schema_info": row[3],
                }
                for row in rows
            ]
            return json.dumps(docs, ensure_ascii=False)
    except Exception as e:
        return f"Fehler: {str(e)}"

@tool
def search_knowledge_base(query: str) -> str:
    """Nutze semantische Suche (RAG) auf allen indizierten Text-Chunks."""
    vectorstore = PGVector(
        embeddings=get_embeddings(),
        collection_name=VECTOR_COLLECTION_NAME,
        connection=DATABASE_URL,
    )
    docs = vectorstore.similarity_search(query, k=4)
    if not docs:
        return "Keine relevanten Dokumente gefunden."

    return _format_rag_results(docs)


@tool
def hybrid_search(query: str) -> str:
    """
    Führt eine hybride Suche aus:
    1) Semantische Suche im Vektorindex (RAG)
    2) Direkte SQL-Textsuche in strukturierten Zeilen (document_rows)
    """
    rag_part = ""
    sql_part = ""

    try:
        vectorstore = PGVector(
            embeddings=get_embeddings(),
            collection_name=VECTOR_COLLECTION_NAME,
            connection=DATABASE_URL,
        )
        rag_docs = vectorstore.similarity_search(query, k=4)
        rag_part = _format_rag_results(rag_docs)
    except Exception as e:
        rag_part = f"RAG-Fehler: {str(e)}"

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
            formatted_rows = []
            for dataset_id, row_data in rows:
                formatted_rows.append(f"Datensatz ({dataset_id}): {row_data}")
            sql_part = "\n\n".join(formatted_rows)
        else:
            sql_part = "Keine direkten SQL-Treffer in strukturierten Daten."
    except Exception as e:
        sql_part = f"SQL-Fehler: {str(e)}"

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
    Gibt den gesamten indizierten Text für eine Datei zurück.
    file_id entspricht dem Dateipfad in den Metadaten.
    """
    sql = text(
        "SELECT string_agg(e.document, ' ') AS document_text "
        "FROM langchain_pg_embedding e "
        "JOIN langchain_pg_collection c ON c.uuid = e.collection_id "
        "WHERE c.name = :collection_name "
        "AND (e.cmetadata->>'file_id' = :file_id OR e.cmetadata->>'source' = :file_id);"
    )

    try:
        with engine.connect() as conn:
            result = conn.execute(sql, {"collection_name": VECTOR_COLLECTION_NAME, "file_id": file_id})
            row = result.fetchone()
            if not row or not row[0]:
                return "Kein Dokumentinhalt für diese file_id gefunden."
            return row[0]
    except Exception as e:
        return f"Fehler beim Laden des Dokumentinhalts: {str(e)}"